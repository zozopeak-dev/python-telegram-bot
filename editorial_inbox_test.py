# SPDX-License-Identifier: GPL-3.0-or-later
import argparse
import asyncio
from html import escape
import json
from pathlib import Path
import tempfile
import unittest
from telegram import Update
from telegram.request import BaseRequest
from editorial_inbox import Board, build

AUTHOR, OTHER, EDITOR, UNKNOWN = 201,202,203,204
DUMMY='123:OFFLINE_TEST_ONLY'

class Fake(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        endpoint=url.rsplit('/',1)[-1]; params=request_data.parameters if request_data else {}
        if endpoint=='getMe': result={'id':998,'is_bot':True,'first_name':'Editorial Inbox','username':'editorial_test_bot'}
        elif endpoint in {'sendMessage','sendDocument'}:
            doc=None
            if endpoint=='sendDocument':
                upload,=request_data.multipart_data.values()
                assert upload[0]=='editorial-slots.ics';doc=upload[1].decode()
            chat=int(params['chat_id']);reply=params.get('text',params.get('caption'));self.out.append((chat,reply,doc))
            result={'message_id':100+len(self.out),'date':1700000000,'chat':{'id':chat,'type':'private'},
                    **({'text':reply} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError('Unexpected mock Telegram request: '+endpoint)
        return 200,json.dumps({'ok':True,'result':result}).encode()

class Harness:
    async def open(self,folder):
        self.file=folder/'test-db.sqlite';self.board=Board(self.file); self.fake=Fake();self.seq=0
        self.app=build(DUMMY,self.board,{AUTHOR,OTHER},{EDITOR},{'video','desk'},request=self.fake,updates=Fake())
        await self.app.initialize();return self
    async def send(self,who,command,chat='private'):
        self.seq+=1;n=self.seq;before=len(self.fake.out)
        raw={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':who,'first_name':'Synthetic','is_bot':False},
             'chat':{'id':who if chat=='private' else -999,'type':chat},'text':command,
             'entities':[{'type':'bot_command','offset':0,'length':len(command.split()[0])}]}}
        await self.app.process_update(Update.de_json(raw,self.app.bot));records=self.fake.out[before:]
        if not records:return None,None
        assert len(records)==1 and records[0][0]==who
        return records[0][1],records[0][2]
    async def plan(self,tid,day):
        await self.send(EDITOR,f'/decide {tid} approve');await self.send(EDITOR,f'/assign {tid} video')
        return await self.send(EDITOR,f'/slot {tid} {day}')

class InboxTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.h=await Harness().open(Path(tmp.name));self.addAsyncCleanup(self.h.app.shutdown)

    async def test_allowlist_private_groups_and_editor_scope(self):
        self.assertEqual(await self.h.send(UNKNOWN,'/help'),(None,None))
        self.assertEqual(await self.h.send(EDITOR,'/board review',chat='group'),(None,None))
        await self.h.send(AUTHOR,'/idea reel howto Use the old lens for product photos')
        self.assertIn('No ideas',(await self.h.send(OTHER,'/myideas'))[0]);self.assertIn('reserved for approved editors',(await self.h.send(AUTHOR,'/calendar 2027-01-01 2027-01-07'))[0])

    async def test_dedup_is_case_normalized_and_author_scoped(self):
        self.assertIn('#1',(await self.h.send(AUTHOR,'/idea reel test Lens Cleaning Guide'))[0]);self.assertIn('already',(await self.h.send(AUTHOR,'/idea short test LENS  CLEANING GUIDE'))[0])
        self.assertIn('#2',(await self.h.send(OTHER,'/idea reel test lens cleaning guide'))[0]);self.assertEqual(Board(self.h.file).mine(OTHER)[0]['id'],2)

    async def test_review_assignment_slot_conflict_and_recovery(self):
        for title in ['Before and after hydration test','What a clean product shot needs']:
            await self.h.send(AUTHOR,f'/idea reel video {title}')
        self.assertIn('Cannot',(await self.h.send(EDITOR,'/slot 1 2027-01-04'))[0]);await self.h.send(EDITOR,'/decide 1 approve');self.assertIn('Assign',(await self.h.send(EDITOR,'/slot 1 2027-01-04'))[0])
        await self.h.send(EDITOR,'/assign 1 video');self.assertIn('reserved',(await self.h.send(EDITOR,'/slot 1 2027-01-04'))[0]);self.assertIn('already reserved',(await self.h.plan(2,'2027-01-04'))[0]);await self.h.send(EDITOR,'/unslot 1');self.assertIn('reserved',(await self.h.send(EDITOR,'/slot 2 2027-01-04'))[0])

    async def test_calendar_all_day_bounds_private_fields_and_stable_uid(self):
        await self.h.send(AUTHOR,'/idea reel howto Keep this title out of the export')
        await self.h.plan(1,'2027-01-04');_,doc=await self.h.send(EDITOR,'/calendar 2027-01-04 2027-01-04')
        self.assertIn('DTSTART;VALUE=DATE:20270104\r\nDTEND;VALUE=DATE:20270105',doc);self.assertNotIn('Keep this title',doc);self.assertNotIn('desk',doc)
        uid=next(line for line in doc.splitlines() if line.startswith('UID:'));await self.h.send(EDITOR,'/slot 1 2027-01-05');_,new=await self.h.send(EDITOR,'/calendar 2027-01-05 2027-01-05');self.assertIn(uid,new)
        _,empty=await self.h.send(EDITOR,'/calendar 2027-01-04 2027-01-04');self.assertNotIn('VEVENT',empty)

    async def test_decision_explanation_and_invalid_dates(self):
        await self.h.send(AUTHOR,'/idea blog research Unverified claims about a gardening hack')
        self.assertIn('declined',(await self.h.send(EDITOR,'/decide 1 decline Need a source for the main claim'))[0]);self.assertIn('Need a source',(await self.h.send(AUTHOR,'/myideas'))[0])
        self.assertIn('valid editorial date',(await self.h.send(EDITOR,'/slot 1 2027-02-29'))[0]);self.assertIn('ordered date range',(await self.h.send(EDITOR,'/calendar 2027-02-02 2027-02-01'))[0])

async def demo(folder):
    for_title={AUTHOR:'Contributor A',OTHER:'Contributor B',EDITOR:'Editor'}
    folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        h=await Harness().open(Path(tmp))
        try:
            scenarios={
                'intake':('Submit and review ideas',[(AUTHOR,'/idea reel gear Test two clips with the same lighting setup'),(OTHER,'/idea reel gear Compare wind noise with two mic positions'),(EDITOR,'/board review gear'),(EDITOR,'/decide 1 approve')]),
                'planning':('Plan releases without double-booking',[(EDITOR,'/assign 1 video'),(EDITOR,'/slot 1 2027-01-04'),(EDITOR,'/decide 2 approve'),(EDITOR,'/assign 2 video'),(EDITOR,'/slot 2 2027-01-04'),(EDITOR,'/slot 2 2027-01-06')]),
                'calendar':('Export dates without exposing drafts',[(AUTHOR,'/calendar 2027-01-04 2027-01-07'),(EDITOR,'/calendar 2027-01-04 2027-01-07')])}
            for filename,(title,steps) in scenarios.items():
                blocks=[]
                for actor,cmd in steps:
                    output,document=await h.send(actor,cmd);assert output is not None
                    contents=''
                    if document: contents='<pre>'+escape('\n'.join(line for line in document.splitlines() if not line.startswith(('DTSTAMP','UID:'))))+'</pre>'
                    blocks.append(f'<article><b>{for_title[actor]}</b><p class="cmd">{escape(cmd)}</p><b>Bot output</b><p>{escape(output)}</p>{contents}</article>')
                (folder/f'{filename}.html').write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#121b2e;color:#f2f6fc;font:1rem/1.45 system-ui}}main{{margin:auto;max-width:855px;padding:1.7rem 1rem}}h1{{font-size:clamp(2rem,5vw,2.85rem);margin:.28rem 0}}.caption{{color:#ccd4eb}}.badge,b{{color:#add5ff;font-weight:700;font-size:.82rem}}.badge{{letter-spacing:.12em;text-transform:uppercase}}article{{background:#1b2b43;border:1px solid #425a7b;border-radius:.7rem;padding:.68rem .9rem;margin:.6rem 0}}p,pre{{white-space:pre-wrap;overflow-wrap:anywhere}}article p{{margin:.22rem 0 .4rem}}.cmd,pre{{background:#141f33;padding:.4rem .55rem;border-radius:.34rem;font:1rem/1.4 ui-monospace,monospace}}pre{{font-size:.83rem}}</style></head><body><main><div class="badge">Editorial Inbox · Local run</div><h1>{title}</h1><p class="caption">Actual Python Telegram Bot responses with simulated updates. No live bot, posts or real collaborators.</p>{''.join(blocks)}</main></body></html>''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--demo',type=Path);args=p.parse_args()
    if args.demo:asyncio.run(demo(args.demo))
    else:unittest.main(argv=['editorial_inbox_test.py'])
