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
from evidence_expiry_triage import DAY,Desk,Refused,build,stamp

BASE=stamp('2026-12-23T00:00:00Z')
BOUNDARY=stamp('2026-12-24T00:00:00Z')
NEW=stamp('2026-12-27T00:00:00Z')
SCOPED={'QA-7':(801,802),'DOCS-8':(803,804)}
INITIAL={'QA-7':('QA-BASE',BOUNDARY),'DOCS-8':('DOCS-BASE',NEW)}


class Clock:
    def __init__(self,value):self.value=value
    def __call__(self):return self.value


class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        call=url.rsplit('/',1)[-1]
        if call=='getMe':result={'id':10,'is_bot':True,'first_name':'Brief','username':'evidence_expiry_example_bot'}
        elif call=='sendMessage':
            params=request_data.parameters;user,text=int(params['chat_id']),params['text'];self.out.append((user,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':user,'type':'private'},'text':text}
        else:raise AssertionError(call)
        return 200,json.dumps({'ok':True,'result':result},ensure_ascii=False).encode()


class Trial:
    async def start(self,root):
        self.n=0;self.api=API();self.clock=Clock(BASE);self.desk=Desk(root/'expiry.sqlite',SCOPED,self.clock,INITIAL)
        self.app=build(self.desk,{805},self.api,API());await self.app.initialize();return self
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


class ExpiryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.h=await Trial().start(Path(t.name));self.s=self.h.send
        self.addAsyncCleanup(self.h.app.shutdown)

    async def test_exclusive_expiry_and_pending_does_not_clear_it(self):
        self.assertIn('due soon',await self.s(801,'/evidence QA-7'))
        self.h.clock.value=BOUNDARY;self.assertIn('expired',await self.s(801,'/evidence QA-7'))
        self.assertIn('current evidence is unchanged',await self.s(801,'/refresh QA-7 1 QA-NEW 2026-12-27T00:00:00Z'))
        self.assertIn('Expired: 1',await self.s(805,'/totals'));self.assertIn('Pending refreshes: 1',await self.s(805,'/totals'))
        self.assertIn('Stale',await self.s(802,'/approve QA-7 1'))
        self.assertIn('r3 · fresh',await self.s(802,'/approve QA-7 2'))
        self.assertIn('QA-NEW',await self.s(802,'/evidence QA-7'))

    async def test_expired_proposal_cannot_be_approved(self):
        await self.s(801,'/refresh QA-7 1 QA-SHORT 2026-12-23T03:00:00Z')
        self.h.clock.value=stamp('2026-12-23T03:00:00Z')
        self.assertIn('already expired',await self.s(802,'/approve QA-7 2'))
        self.assertIn('QA-SHORT (expired)',await self.s(801,'/evidence QA-7'))
        self.assertIn('QA-BASE',await self.s(801,'/evidence QA-7'))

    async def test_current_owner_reviewer_observer_have_distinct_views(self):
        for who,txt in [(803,'/evidence QA-7'),(801,'/approve QA-7 1'),(802,'/refresh QA-7 1 QA-TMP 2026-12-27T00:00:00Z')]:
            self.assertIn('No access',await self.s(who,txt))
        for who,txt,private in [(805,'/evidence QA-7',True),(805,'/totals',False),(801,'/totals',True),(899,'/evidence QA-7',True)]:
            self.assertIsNone(await self.s(who,txt,private))
        summary=await self.s(805,'/totals');self.assertIn('Fresh: 1',summary)
        for txt in ('QA-7','QA-BASE','DOCS-BASE','801'):self.assertNotIn(txt,summary)

    async def test_reuse_validation_and_idempotent_same_pending(self):
        self.assertIn('new evidence code',await self.s(801,'/refresh QA-7 1 QA-BASE 2026-12-27T00:00:00Z'))
        self.assertIn('30 days',await self.s(801,'/refresh QA-7 1 QA-FAR 2027-03-01T00:00:00Z'))
        self.assertIn('valid UTC',await self.s(801,'/refresh QA-7 1 QA-TMP 2026-02-30T00:00:00Z'))
        await self.s(801,'/refresh QA-7 1 QA-NEW 2026-12-27T00:00:00Z')
        self.assertIn('Proposal unchanged · r2',await self.s(801,'/refresh QA-7 2 QA-NEW 2026-12-27T00:00:00Z'))
        self.assertIn('new evidence code',await self.s(801,'/refresh QA-7 2 QA-NEW 2026-12-28T00:00:00Z'))

    async def test_refresh_race_never_promotes_wrong_candidate(self):
        b=self.h.desk;b.propose('QA-7',801,1,'QA-NEW',NEW)
        outcome=await asyncio.to_thread(race,b,[lambda:b.approve('QA-7',802,2),lambda:b.propose('QA-7',801,2,'QA-NEXT',NEW)])
        self.assertEqual(sum(x=='Stale evidence revision.' for x in outcome),1)
        final=b.item('QA-7',801)
        self.assertTrue(('Evidence: QA-NEW' in final and 'Pending' not in final) or ('Evidence: QA-BASE' in final and 'Pending: QA-NEXT' in final))

    async def test_restart_preserves_current_and_used(self):
        b=self.h.desk;b.propose('QA-7',801,1,'QA-NEW',NEW);b.approve('QA-7',802,2)
        same=Desk(b.path,SCOPED,self.h.clock,INITIAL)
        self.assertIn('Evidence: QA-NEW',same.item('QA-7',801))
        with self.assertRaisesRegex(Refused,'new evidence code'):same.propose('QA-7',801,3,'QA-BASE',NEW)


async def demo(folder):
    roles={801:'Evidence owner',802:'Reviewer',803:'Different item owner',805:'Observer'}
    views={
        'expiry':('A pending refresh does not clear expiry',[(BASE,801,'/evidence QA-7'),(BOUNDARY,801,'/evidence QA-7'),(BOUNDARY,801,'/refresh QA-7 1 QA-NEW 2026-12-27T00:00:00Z'),(BOUNDARY,805,'/totals')]),
        'refresh':('Only the current revision can be renewed',[(BOUNDARY,803,'/evidence QA-7'),(BOUNDARY,802,'/approve QA-7 1'),(BOUNDARY,802,'/approve QA-7 2'),(BOUNDARY,805,'/totals')]),}
    folder.mkdir(parents=True,exist_ok=True);log={}
    with TemporaryDirectory() as tmp:
        h=await Trial().start(Path(tmp))
        try:
            for tag,(title,steps) in views.items():
                data=[]
                for time,u,text in steps:
                    h.clock.value=time;data.append((roles[u],text,await h.send(u,text)))
                log[tag]=data
                cards=''.join('<article><b>'+escape(role)+'</b> <code>'+escape(cmd)+'</code><p>'+escape(reply)+'</p></article>' for role,cmd,reply in data)
                (folder/f'{tag}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>
*{{box-sizing:border-box}}body{{width:1100px;margin:0;padding:32px 40px;background:#151b27;color:#eff5ff;font:16px system-ui}}small{{color:#9ee9da;font-weight:700;letter-spacing:2px}}h1{{font-size:37px;margin:7px 0}}header p{{color:#c5d2e6;margin:0 0 18px}}article{{padding:9px 14px;margin:8px 0;background:#243448;border:1px solid #4f6a82;border-radius:9px}}b{{color:#b3e9df}}code{{color:#ffe0a8}}article p{{white-space:pre-wrap;margin:4px 0}}</style><header><small>EVIDENCE EXPIRY / ACTUAL OFFLINE BOT TRIAL</small><h1>{title}</h1><p>Synthetic times and IDs; actual command handlers against a local Bot API.</p></header>{cards}</html>''',encoding='utf8')
        finally:await h.app.shutdown()
    (folder/'transcript.json').write_text(json.dumps(log,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    if sys.argv[1:2]==['--demo']:asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
