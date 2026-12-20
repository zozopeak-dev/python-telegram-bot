# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline handler integration tests and a synthetic, reproducible demo transcript."""
import argparse
from html import escape
import json
from pathlib import Path
import tempfile
import unittest
from telegram import Update
from telegram.request import BaseRequest
from triage_desk import Desk, build_application

STAFF, REPORTER, SECOND, STRANGER = 401,402,403,404
TOKEN = '123:OFFLINE_FIXTURE_NOT_A_TELEGRAM_TOKEN'

class FakeTelegram(BaseRequest):
    read_timeout = None
    def __init__(self):
        self.calls = []
    async def initialize(self):
        pass
    async def shutdown(self):
        pass
    async def do_request(self, url, method, request_data=None, **kwargs):
        endpoint = url.rsplit('/',1)[-1]
        params = request_data.parameters if request_data else {}
        if endpoint == 'getMe':
            out = {'id':9,'is_bot':True,'first_name':'Triage Desk','username':'desk_fixture_bot'}
        elif endpoint in {'sendMessage','sendDocument'}:
            chat = int(params['chat_id'])
            doc = None
            if endpoint == 'sendDocument':
                files = list(request_data.multipart_data.values())
                if len(files)!=1 or files[0][0]!='triage-summary.json':
                    raise AssertionError('Expected exactly one summary JSON attachment')
                doc = json.loads(files[0][1])
            self.calls.append((endpoint, chat, params.get('text',params.get('caption')), doc))
            out = {'message_id':100+len(self.calls),'date':1700000000,'chat':{'id':chat,'type':'private'},
                **({'text':params['text']} if 'text' in params else {'document':{'file_id':'mock','file_unique_id':'mock'}})}
        else:
            raise AssertionError('Unexpected API request in offline test: '+endpoint)
        return 200,json.dumps({'ok':True,'result':out}).encode()

class DeskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / 'test.sqlite'
        self.desk = Desk(self.file)
        self.fake = FakeTelegram()
        self.app = build_application(TOKEN,self.desk,{REPORTER,SECOND},{STAFF},request=self.fake,updates_request=FakeTelegram())
        await self.app.initialize()
        self.addAsyncCleanup(self.app.shutdown)
        self.update_count=0

    async def command(self, who, text, chat='private'):
        self.update_count+=1; n=self.update_count; before=len(self.fake.calls)
        raw={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':who,'first_name':'Synthetic','is_bot':False},
             'chat':{'id':who if chat=='private' else -101,'type':chat},'text':text,
             'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}}
        await self.app.process_update(Update.de_json(raw,self.app.bot))
        return self.fake.calls[before:]

    async def test_reporter_intake_lookup_and_persistence(self):
        out=await self.command(REPORTER,'/new website urgent Checkout page reports an error')
        self.assertIn('Opened #1',out[0][2]); self.assertEqual(Desk(self.file).get(1,REPORTER)['priority'],'urgent')
        self.assertIn('Checkout page', (await self.command(REPORTER,'/status 1'))[0][2]); self.assertIn('#1', (await self.command(REPORTER,'/mine'))[0][2])

    async def test_scope_and_roles(self):
        self.assertEqual(await self.command(STRANGER,'/new data normal Ignore this unauthorized ticket'),[])
        self.assertEqual(await self.command(STAFF,'/queue',chat='group'),[])
        await self.command(REPORTER,'/new data normal Product export is incomplete')
        self.assertEqual((await self.command(SECOND,'/status 1'))[0][2],'Ticket not found.')
        self.assertIn('staff only', (await self.command(REPORTER,'/export'))[0][2])
        self.assertIn('staff only', (await self.command(REPORTER,'/move 1 closed'))[0][2])

    async def test_prioritized_queue_and_transition_history(self):
        await self.command(REPORTER,'/new content low Update the footer wording')
        await self.command(SECOND,'/new website urgent Checkout shows an error')
        queue=(await self.command(STAFF,'/queue'))[0][2];self.assertLess(queue.index('#2'),queue.index('#1'))
        self.assertIn('new → working', (await self.command(STAFF,'/move 2 working'))[0][2])
        self.assertIn('working → closed', (await self.command(STAFF,'/move 2 closed'))[0][2])
        self.assertIn('Cannot move', (await self.command(STAFF,'/move 2 new'))[0][2])
        self.assertIn('working → closed', (await self.command(STAFF,'/history 2'))[0][2])
        self.assertNotIn('#2', (await self.command(STAFF,'/queue'))[0][2])

    async def test_export_does_not_include_reporter_and_description(self):
        await self.command(REPORTER,'/new content normal This original text is private')
        call=(await self.command(STAFF,'/export'))[0]
        self.assertEqual(call[0:2],('sendDocument',STAFF))
        self.assertEqual(set(call[3][0]),{'id','category','priority','status','created'})
        self.assertNotIn('private',json.dumps(call[3]))

    async def test_validation_and_open_limit(self):
        self.assertIn('Use /new',(await self.command(REPORTER,'/new invalid high test'))[0][2])
        self.assertIn('positive numeric',(await self.command(REPORTER,'/status nope'))[0][2])
        self.assertIn('5 to 500',(await self.command(REPORTER,'/new website low hi'))[0][2])
        for _ in range(20): await self.command(REPORTER,'/new other low A ticket about the example site')
        self.assertIn('20 open tickets',(await self.command(REPORTER,'/new other low More work'))[0][2])

async def demo(directory):
    app=DeskTests(); await app.asyncSetUp()
    demo_steps = [
       ('intake',[(REPORTER,'/new website urgent Checkout button shows an error after editing the theme'),
                  (SECOND,'/new content low Refresh the sale banner copy'), (REPORTER,'/mine')]),
       ('work',[(STAFF,'/queue'),(STAFF,'/move 1 working'),(REPORTER,'/status 1'),(STAFF,'/move 1 closed'),(STAFF,'/history 1')]),
       ('privacy',[(SECOND,'/status 1'),(REPORTER,'/export'),(STAFF,'/export')]),
    ]
    labels={REPORTER:'Reporter A',SECOND:'Reporter B',STAFF:'Staff operator'}
    directory.mkdir(parents=True,exist_ok=True)
    try:
        for section, scenario in demo_steps:
            entries=[]
            for actor, command in scenario:
                calls=await app.command(actor,command)
                assert len(calls)==1
                name, chat, reply, doc=calls[0]
                assert chat==actor
                entries.append(f'<article><b>{escape(labels[actor])}</b><p class="input">{escape(command)}</p><b>Bot response</b><p>{escape(reply)}</p>')
                if doc is not None:
                    entries.append(f'<pre>{escape(json.dumps(doc,indent=2))}</pre>')
                entries.append('</article>')
            heading={'intake':'Open and track a ticket','work':'Triage and resolve a ticket','privacy':'Access checks and private export'}[section]
            (directory / f'{section}.html').write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{heading}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#101b2a;color:#f0f7fc;font:1rem/1.45 system-ui}}main{{margin:auto;max-width:830px;padding:1.7rem 1rem}}h1{{margin:.25rem 0;font-size:clamp(1.95rem,4vw,2.65rem)}}.label{{color:#8de6d4;letter-spacing:.11em;text-transform:uppercase;font-size:.78rem}}.subtitle{{color:#c3d5e4}}article{{background:#182c41;border:1px solid #385671;border-radius:.75rem;padding:.7rem 1rem;margin:.65rem 0}}b{{font-size:.82rem;color:#a2eadd}}article p{{margin:.22rem 0 .45rem;white-space:pre-wrap;overflow-wrap:anywhere}}.input,pre{{font:1rem/1.4 ui-monospace,monospace;background:#101e2e;padding:.45rem .55rem;border-radius:.35rem}}pre{{font-size:.78rem;white-space:pre-wrap;margin:.6rem 0 .15rem}}
</style></head><body><main><div class="label">Triage Desk · Python Telegram Bot</div><h1>{heading}</h1><p class="subtitle">Actual handler output from a local test using simulated Telegram updates. No live bot or personal data.</p>{''.join(entries)}</main></body></html>''',encoding='utf8')
    finally:
        await app.app.shutdown()
        app.tmp.cleanup()

if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--demo',type=Path); a=parser.parse_args()
    if a.demo:
        import asyncio
        asyncio.run(demo(a.demo))
    else: unittest.main(argv=['triage_desk_test.py'])
