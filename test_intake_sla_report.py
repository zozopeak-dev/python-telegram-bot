# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
from html import escape
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from telegram import Update
from telegram.request import BaseRequest
from intake_sla_report import build, evaluate, read_snapshot, timestamp

NOW=timestamp('2026-01-04T12:00:00+00:00')
SAMPLE='''ticket,received_at,priority,owner_id,state
WAIT-ALPHA,2026-01-04T10:59:00Z,urgent,801,waiting
WAIT-BETA,2026-01-04T10:07:00-01:00,urgent,,waiting
WAIT-GAMMA,2026-01-04T10:00:00Z,standard,802,waiting
DONE-OMEGA,2026-01-04T07:00:00Z,standard,801,done
'''

class MockAPI(BaseRequest):
    read_timeout=None
    def __init__(self): self.out=[]
    async def initialize(self): pass
    async def shutdown(self): pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        call=url.rsplit('/',1)[-1]
        if call=='getMe':obj={'id':99,'is_bot':True,'first_name':'Intake SLA','username':'intake_sla_demo_bot'}
        elif call=='sendMessage':
            params=request_data.parameters;to=int(params['chat_id']);text=params['text'];self.out.append((to,text))
            obj={'message_id':len(self.out),'date':1767528000,'chat':{'id':to,'type':'private'},'text':text}
        else:raise AssertionError(call)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.path=root/'sample.csv';self.path.write_text(SAMPLE);self.api=MockAPI();self.n=0
        self.app=build('111:OFFLINE_ONLY',self.path,{801,802},{803},lambda:NOW,request=self.api,updates=MockAPI())
        await self.app.initialize();return self
    async def send(self,uid,cmd,private=True):
        self.n+=1; n=self.n; before=len(self.api.out)
        obj={'update_id':n,'message':{'message_id':n,'date':1767528000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if private else -900,'type':'private' if private else 'group'},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd)}]}}
        await self.app.process_update(Update.de_json(obj,self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class IntakeSLA(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.r=await Run().start(Path(t.name));self.addAsyncCleanup(self.r.app.shutdown)
    async def test_fixed_clock_summary_contains_counts_only(self):
        s=await self.r.send(801,'/report');self.assertIn('Waiting: 3 · done: 1',s);self.assertIn('Owned: 2 · unowned: 1',s)
        self.assertIn('Overdue: 1 · due soon: 1 · on track: 1',s);self.assertNotIn('WAIT-',s);self.assertNotIn('801',s)
    async def test_assignee_and_lead_views(self):
        s=await self.r.send(801,'/mine'); self.assertIn('WAIT-ALPHA',s); self.assertNotIn('WAIT-BETA',s);self.assertNotIn('WAIT-GAMMA',s)
        self.assertIn('lead-only',await self.r.send(801,'/unowned'));s=await self.r.send(803,'/unowned');self.assertIn('WAIT-BETA',s);self.assertNotIn('WAIT-ALPHA',s)
    async def test_group_and_outside_users_get_nothing(self):
        self.assertIsNone(await self.r.send(804,'/report'));self.assertIsNone(await self.r.send(803,'/unowned',False));self.assertIsNone(await self.r.send(801,'/mine',False))
    async def test_exact_deadline_and_due_soon_boundary(self):
        tests=[('11:00:00','due soon'),('10:59:59','overdue'),('11:15:00','due soon'),('11:15:01','on track')]
        for when,label in tests:
            out,_=evaluate([('CASE',timestamp(f'2026-01-04T{when}Z'),'urgent',801,'waiting')],NOW)
            self.assertEqual(out[0]['status'],label)
    async def test_bad_inputs_fail_closed_without_private_details(self):
        for corrupt in (SAMPLE.replace('10:59:00Z','13:59:00Z'),SAMPLE.replace('10:59:00Z','10:59:00'),SAMPLE+SAMPLE.splitlines()[1]+'\n','WRONG\n'):
            self.r.path.write_text(corrupt);self.assertEqual(await self.r.send(803,'/report'),'Intake snapshot unavailable. Ask the queue owner to check it.')
        self.r.path.write_text(SAMPLE);self.assertEqual(len(read_snapshot(self.r.path)),4)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as root:
        h=await Run().start(Path(root))
        try:
            (folder/'sample.csv').write_text(SAMPLE)
            scenes={
             'summary':('Fixed-clock SLA summary', [('Staff (private)',801,'/report',True),('Staff (private)',801,'/mine',True)]),
             'routing':('Lead-only triage and private-only replies',[('Staff (private)',801,'/unowned',True),('Lead (private)',803,'/unowned',True),('Lead (group)',803,'/unowned',False),('Unlisted user (private)',804,'/report',True)])}
            for key,(title,cases) in scenes.items():
                cards=[]
                for actor,uid,cmd,private in cases:
                    answer=await h.send(uid,cmd,private)
                    cards.append(f'<article><b>{escape(actor)}</b><code> {escape(cmd)}</code><pre>{escape(answer or "No Bot API reply")}</pre></article>')
                body=''.join(cards)
                (folder/(key+'.html')).write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>body{{background:#101d2c;color:#ecf6ff;font:17px/1.45 system-ui;width:950px;margin:30px auto}}b{{color:#a9f0df}}h1{{font-size:41px;margin:0}}article{{background:#1c344e;border:1px solid #567491;border-radius:10px;margin:12px 0;padding:12px 17px}}pre{{font:16px/1.5 monospace;white-space:pre-wrap;margin:5px 0}}code{{color:#ffe4a6;margin-left:8px}}</style><b>ACTUAL LOCAL TRIAL · TELEGRAM INTAKE SLA</b><h1>{title}</h1><p>Synthetic CSV · January 4, 2026 at 12:00 UTC · real Telegram handlers and simulated Bot API.</p>{body}''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
