# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
from concurrent.futures import ThreadPoolExecutor
from html import escape
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from telegram import Update
from telegram.request import BaseRequest
from review_quorum_desk import Desk,Refused,build

CONFIG={'BUILD-7':(601,{'QA':(2,{602,603,604}),'DOCS':(1,{605})}),'BUILD-8':(606,{'QA':(1,{607})})}
INITIAL={'BUILD-7':'BUILD-BASE','BUILD-8':'BUILD-OTHER'}
class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        call=url.rsplit('/',1)[-1]
        if call=='getMe':result={'id':10,'is_bot':True,'first_name':'Brief','username':'review_quorum_example_bot'}
        elif call=='sendMessage':
            params=request_data.parameters;user,text=int(params['chat_id']),params['text'];self.out.append((user,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':user,'type':'private'},'text':text}
        else:raise AssertionError(call)
        return 200,json.dumps({'ok':True,'result':result},ensure_ascii=False).encode()


class Trial:
    async def start(self,root):
        self.n=0;self.api=API();self.desk=Desk(root/'quorum.sqlite',CONFIG,INITIAL)
        self.app=build(self.desk,{608},self.api,API());await self.app.initialize();return self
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


class QuorumTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.h=await Trial().start(self.root);self.s=self.h.send;self.addAsyncCleanup(self.h.app.shutdown)
    async def test_thresholds_and_absence_do_not_change_required_quorum(self):
        await self.s(602,'/vote BUILD-7 1 approve');await self.s(603,'/vote BUILD-7 1 absent');await self.s(605,'/vote BUILD-7 1 approve');self.assertIn('QA: 1/2 approvals · 1 absent',await self.s(601,'/quorum BUILD-7'));self.assertIn('quorum met',await self.s(604,'/vote BUILD-7 1 approve'))
    async def test_absence_can_withdraw_vote_duplicate_does_not_count(self):
        for u in [602,602,603,605]:await self.s(u,'/vote BUILD-7 1 approve')
        self.assertIn('quorum met',await self.s(601,'/quorum BUILD-7'));self.assertIn('waiting',await self.s(602,'/vote BUILD-7 1 absent'))
    async def test_revision_clears_effective_votes_and_denies_old_commands(self):
        for u in [602,604,605]:await self.s(u,'/vote BUILD-7 1 approve')
        self.assertIn('do not carry',await self.s(601,'/revise BUILD-7 1 BUILD-NEXT'));self.assertIn('Stale',await self.s(602,'/vote BUILD-7 1 approve'));self.assertIn('QA: 0/2',await self.s(601,'/quorum BUILD-7'));self.assertIn('new code',await self.s(601,'/revise BUILD-7 2 BUILD-BASE'))
    async def test_scope_private_and_totals_redaction(self):
        for user,cmd in [(607,'/quorum BUILD-7'),(601,'/vote BUILD-7 1 approve'),(602,'/revise BUILD-7 1 BUILD-NEXT')]:self.assertIn('No access',await self.s(user,cmd))
        self.assertIsNone(await self.s(608,'/quorum BUILD-7'));self.assertIsNone(await self.s(608,'/quorumtotals',False));self.assertIsNone(await self.s(602,'/quorumtotals'))
        reply=await self.s(608,'/quorumtotals');self.assertEqual(reply,'Review totals\nQuorum met: 0\nWaiting: 2')
    async def test_restart_keeps_decisions_and_revision(self):
        await self.s(601,'/revise BUILD-7 1 BUILD-NEXT');await self.s(602,'/vote BUILD-7 2 approve');d=Desk(self.root/'quorum.sqlite',CONFIG,INITIAL);self.assertIn('QA: 1/2',d.view('BUILD-7',601));self.assertIn('BUILD-NEXT',d.view('BUILD-7',601))
    async def test_race_never_carries_old_vote_into_next_revision(self):
        d=self.h.desk;out=await asyncio.to_thread(race,d,[lambda:d.revise('BUILD-7',601,1,'BUILD-NEXT'),lambda:d.decide('BUILD-7',602,1,'approve')]);self.assertTrue(any('New revision' in x for x in out));self.assertIn('QA: 0/2',d.view('BUILD-7',601))


async def trial(out):
    out.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        t=await Trial().start(Path(tmp));stages=[('Review by category',[(602,'/vote BUILD-7 1 approve'),(603,'/vote BUILD-7 1 absent'),(605,'/vote BUILD-7 1 approve'),(601,'/quorum BUILD-7'),(604,'/vote BUILD-7 1 approve'),(608,'/quorumtotals')]),('An edit starts a fresh quorum',[(601,'/revise BUILD-7 1 BUILD-NEXT'),(602,'/vote BUILD-7 1 approve'),(601,'/quorum BUILD-7'),(608,'/quorumtotals')])];report=[]
        for i,(name,events) in enumerate(stages,1):
            actual=[]
            for user,cmd in events:actual.append({'user':user,'cmd':cmd,'reply':await t.send(user,cmd)})
            report.append(actual); rows=''.join(f'<article><b>{escape(x["cmd"])}</b><pre>{escape(x["reply"])}</pre></article>' for x in actual)
            (out/f'stage-{i}.html').write_text('<!doctype html><meta charset="utf-8"><title>Review Quorum Desk</title><style>body{background:#142338;color:#f0f6ff;margin:28px 54px;font:16px system-ui}small,b{color:#aee5f6}h1{margin:6px 0 4px;font-size:36px}h2{font-size:23px;margin:3px 0 15px}article{display:grid;grid-template-columns:1fr 1.7fr;padding:9px 13px;margin:6px 0;background:#293e59;border-radius:8px;border:1px solid #435b80}pre{margin:0;font:16px system-ui;white-space:pre-wrap}footer{margin-top:13px;color:#c4d9ec}</style><small>ACTUAL OFFLINE TELEGRAM HANDLER TRIAL</small><h1>Review Quorum Desk</h1><h2>'+name+'</h2>'+rows+'<footer>Synthetic updates and fake Bot API only. Quorum is not release authorization.</footer>')
        assert 'QA: 1/2 approvals · 1 absent' in report[0][3]['reply'] and 'Quorum met: 1' in report[0][5]['reply'];assert 'Stale' in report[1][1]['reply'] and 'QA: 0/2' in report[1][2]['reply'] and 'Quorum met: 0' in report[1][3]['reply']
        (out/'transcript.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));await t.app.shutdown()


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(trial(Path(sys.argv[2])))
    else:unittest.main()
