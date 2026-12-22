# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
from concurrent.futures import ThreadPoolExecutor
from html import escape
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from telegram import Update
from telegram.request import BaseRequest
from briefing_handoff_review import Board,Refused,build

DATA={'label':'Release handoff','sources':['QA-12','BUILD-4']}
REVISION={'label':'Release handoff, verified build','sources':['QA-12','BUILD-5']}
ASSIGN={'SHIP-7':(802,803),'DOCS-8':(804,806)}


def stage(rev,payload=DATA):return f'/stage SHIP-7 {rev} '+json.dumps(payload,separators=(',',':'),ensure_ascii=False)


class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        call=url.rsplit('/',1)[-1]
        if call=='getMe':result={'id':10,'is_bot':True,'first_name':'Brief','username':'brief_handoff_example_bot'}
        elif call=='sendMessage':
            params=request_data.parameters;user,text=int(params['chat_id']),params['text'];self.out.append((user,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':user,'type':'private'},'text':text}
        else:raise AssertionError(call)
        return 200,json.dumps({'ok':True,'result':result},ensure_ascii=False).encode()


class Trial:
    async def start(self,root):
        self.n=0;self.api=API();self.board=Board(root/'briefs.sqlite',ASSIGN)
        self.app=build(self.board,{801},{805},self.api,API());await self.app.initialize();return self
    async def send(self,user,text,private=True):
        self.n+=1;initial=len(self.api.out)
        msg={'message_id':self.n,'from':{'id':user,'first_name':'Synthetic','is_bot':False},'date':1767528000,
             'chat':{'id':user if private else -42,'type':'private' if private else 'group'},'text':text,
             'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json({'update_id':self.n,'message':msg},self.app.bot));out=self.api.out[initial:]
        if not out:return None
        assert len(out)==1 and out[0][0]==user
        return out[0][1]


def race(board,actions):
    gate=Barrier(len(actions))
    def send(fn):
        gate.wait(4)
        try:return fn()
        except Refused as e:return str(e)
    with ThreadPoolExecutor(len(actions)) as p:return list(p.map(send,actions))


class BriefTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.h=await Trial().start(Path(t.name));self.s=self.h.send
        self.addAsyncCleanup(self.h.app.shutdown)

    async def test_evidence_and_acceptance_are_distinct(self):
        await self.s(801,stage(0))
        self.assertIn('separate evidence',await self.s(803,'/take SHIP-7 1'))
        self.assertNotIn('BUILD-4',await self.s(803,'/brief SHIP-7'))
        self.assertIn('match every',await self.s(802,'/verify SHIP-7 1 QA-12'))
        self.assertIn('match every',await self.s(802,'/verify SHIP-7 1 QA-12 BUILD-4 QA-12'))
        self.assertIn('recipient can accept',await self.s(802,'/verify SHIP-7 1 QA-12 BUILD-4'))
        self.assertIn('BUILD-4',await self.s(803,'/brief SHIP-7'))
        self.assertIn('assigned handoff',await self.s(802,'/take SHIP-7 1'))
        self.assertIn('sealed',await self.s(803,'/take SHIP-7 1'))
        self.assertIn('Already accepted',await self.s(803,'/take SHIP-7 1'))
        self.assertIn('sealed',await self.s(801,stage(1,REVISION)))

    async def test_return_then_restage(self):
        await self.s(801,stage(0));self.assertIn('returned',await self.s(802,'/return SHIP-7 1 source-stale'))
        self.assertIn('source-stale',await self.s(801,'/brief SHIP-7'))
        self.assertIn('separate evidence',await self.s(803,'/take SHIP-7 1'))
        self.assertIn('r2',await self.s(801,stage(1,REVISION)))
        self.assertIn('Stale',await self.s(803,'/take SHIP-7 1'))
        self.assertIn('r2 · verified',await self.s(802,'/verify SHIP-7 2 QA-12 BUILD-5'))
        self.assertIn('Accepted',await self.s(803,'/take SHIP-7 2'))

    async def test_identical_reorder_and_current_edit_reset(self):
        await self.s(801,stage(0));await self.s(802,'/verify SHIP-7 1 QA-12 BUILD-4')
        self.assertIn('unchanged',await self.s(801,stage(1,DATA|{'sources':['BUILD-4','QA-12']})))
        self.assertIn('verified',await self.s(803,'/brief SHIP-7'))
        await self.s(801,stage(1,REVISION));self.assertIn('Stale',await self.s(803,'/take SHIP-7 1'))
        self.assertNotIn('BUILD-5',await self.s(803,'/brief SHIP-7'))
        self.assertIn('separate evidence',await self.s(803,'/take SHIP-7 2'))

    async def test_aggregate_observer_scope_and_group_ignored(self):
        await self.s(801,stage(0))
        for user,cmd,private in [(805,'/brief SHIP-7',True),(802,'/totals',True),(899,'/brief SHIP-7',True),(805,'/totals',False)]:
            self.assertIsNone(await self.s(user,cmd,private))
        self.assertIn('No access',await self.s(804,'/brief SHIP-7'))
        result=await self.s(805,'/totals');self.assertIn('Awaiting Evidence Review: 1',result)
        for text in ('SHIP','QA-12','Release','802'):self.assertNotIn(text,result)

    async def test_bad_stage_and_assignments(self):
        self.assertIn('no repeated keys',await self.s(801,'/stage SHIP-7 0 {"label":"Test","label":"Other","sources":["QA-12"]}'))
        self.assertIn('distinct',await self.s(801,stage(0,DATA|{'sources':['QA-12','QA-12']})))
        with self.assertRaises(ValueError):Board(self.h.board.path,{'SHIP-7':(802,802)})
        with self.assertRaises(ValueError):build(self.h.board,{802},{805},API(),API())

    async def test_edit_and_accept_cannot_both_win(self):
        await self.s(801,stage(0));await self.s(802,'/verify SHIP-7 1 QA-12 BUILD-4');b=self.h.board
        results=await asyncio.to_thread(race,b,[lambda:b.stage('SHIP-7',1,REVISION),lambda:b.take('SHIP-7',803,1)])
        self.assertEqual(sum(s.startswith(('SHIP-7 · r2','Accepted ·')) for s in results),1)
        with sqlite3.connect(b.path) as d:
            history=d.execute('SELECT rev,event FROM audit ORDER BY id').fetchall()
        self.assertEqual(history[:2],[(1,'staged'),(1,'verified')]);self.assertIn(history[2],[(1,'accepted'),(2,'staged')])
        self.assertEqual(len(history),3)


async def demo(folder):
    roles={801:'Briefing author',802:'Evidence verifier',803:'Handoff recipient',804:'Different verifier',805:'Observer'}
    plan={
       'review':('Evidence comes before acceptance',[(801,stage(0)),(803,'/brief SHIP-7'),(803,'/take SHIP-7 1'),(802,'/verify SHIP-7 1 QA-12'),(802,'/verify SHIP-7 1 QA-12 BUILD-4'),(803,'/brief SHIP-7')]),
       'handoff':('Revisions need fresh verification',[(801,stage(1,REVISION)),(803,'/take SHIP-7 1'),(804,'/brief SHIP-7'),(802,'/verify SHIP-7 2 QA-12 BUILD-5'),(803,'/take SHIP-7 2'),(805,'/totals')]),}
    folder.mkdir(parents=True,exist_ok=True);log={}
    with TemporaryDirectory() as tmp:
        h=await Trial().start(Path(tmp))
        try:
            for tag,(title,steps) in plan.items():
                data=[(roles[u],t,await h.send(u,t)) for u,t in steps];log[tag]=data
                cards=''.join('<article><b>'+escape(role)+'</b> <code>'+escape(cmd)+'</code><p>'+escape(reply)+'</p></article>' for role,cmd,reply in data)
                (folder/f'{tag}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>
*{{box-sizing:border-box}}body{{width:1100px;margin:0;padding:32px 40px;background:#151b27;color:#eff5ff;font:16px system-ui}}small{{color:#9ee9da;font-weight:700;letter-spacing:2px}}h1{{font-size:37px;margin:7px 0}}header p{{color:#c5d2e6;margin:0 0 18px}}article{{padding:9px 14px;margin:8px 0;background:#243448;border:1px solid #4f6a82;border-radius:9px}}b{{color:#b3e9df}}code{{color:#ffe0a8}}article p{{white-space:pre-wrap;margin:4px 0}}</style><header><small>BRIEFING HANDOFF / ACTUAL OFFLINE BOT TRIAL</small><h1>{title}</h1><p>Synthetic IDs and source codes; actual command handlers against a local Bot API.</p></header>{cards}</html>''',encoding='utf8')
        finally:await h.app.shutdown()
    (folder/'transcript.json').write_text(json.dumps(log,indent=2,ensure_ascii=False)+'\n')


if __name__=='__main__':
    if sys.argv[1:2]==['--demo']:asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
