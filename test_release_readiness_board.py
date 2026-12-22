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
from release_readiness_board import build, Board

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        name=url.rsplit('/',1)[-1]; params=request_data.parameters if request_data else {}
        if name=='getMe':result={'id':10,'is_bot':True,'first_name':'Readiness','username':'readiness_demo_bot'}
        elif name=='sendMessage':
            uid=int(params['chat_id']);text=params['text'];self.out.append((uid,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':uid,'type':'private'},'text':text}
        else:raise AssertionError(name)
        return 200,json.dumps({'ok':True,'result':result}).encode()

class Trial:
    async def start(self,root):
        self.ledger=Board(root/'readiness.sqlite',{'TEAM-A':802,'TEAM-B':803});self.at=1767528000;self.n=0;self.api=API()
        self.app=build(self.ledger,{801},{804},{805},self.api,API())
        await self.app.initialize();return self
    async def send(self,uid,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        message={'message_id':n,'date':self.at,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'text':text,
            'chat':{'id':uid if private else -800,'type':'private' if private else 'group'},'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json(dict(update_id=n,message=message),self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class ReleaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.h=await Trial().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)

    async def ready(self):
        s=self.h.send
        await s(801,'/define QA TEAM-A');await s(801,'/define DOC TEAM-B QA')
        self.assertIn('blocked',await s(803,'/check DOC 2 pass'))
        self.assertIn('blocked',await s(804,'/signoff 3'))
        await s(802,'/check QA 3 pass')

    async def test_dependency_gate(self):
        await self.ready();s=self.h.send
        self.assertIn('ready: 2',await s(805,'/deps'))
        self.assertIn('r4 signed off',await s(804,'/signoff 4'))

    async def test_revision_reopens_transitive_dependencies(self):
        await self.ready();s=self.h.send
        await s(804,'/signoff 4');await s(802,'/check QA 4 open')
        self.assertIn('Stale',await s(804,'/signoff 4'))
        self.assertIn('blocked (pass check)',await s(803,'/mine'))
        self.assertIn('not signed off',await s(805,'/deps'))

    async def test_cycle_rejected_without_mutation(self):
        await self.ready();s=self.h.send
        self.assertIn('cycle',await s(801,'/define QA TEAM-A DOC'))
        self.assertIn('r4',await s(805,'/deps'))
        self.assertIn('unchanged',await s(801,'/define DOC TEAM-B QA'))

    async def test_permissions_and_redaction(self):
        await self.ready();s=self.h.send
        self.assertIn('No owned check',await s(803,'/check QA 4 pass'))
        self.assertIsNone(await s(805,'/signoff 4'));self.assertIsNone(await s(804,'/signoff 4',False))
        self.assertIsNone(await s(899,'/deps'));self.assertIsNone(await s(805,'/mine'))
        self.assertNotIn('QA',await s(803,'/mine'));self.assertNotIn('DOC',await s(805,'/deps'))

    async def test_concurrent_reopen_invalidates_signoff(self):
        await self.ready();q=self.h.ledger
        gate=Barrier(2)
        def run(op):
            gate.wait(timeout=4)
            if op=='reopen':return q.record(802,'QA',4,'open')
            try:return q.signoff(4)
            except ValueError:return 'stale'
        with ThreadPoolExecutor(2) as pool:list(pool.map(run,['signoff','reopen']))
        self.assertIn('r5 · not signed off',q.deps());self.assertIn('blocked: 1',q.deps())


async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Trial().start(Path(tmp));out={}
        scenes={
            'dependency':('Passing check, blocked dependency',[(801,'/define QA TEAM-A'),(801,'/define DOC TEAM-B QA'),(803,'/check DOC 2 pass'),(804,'/signoff 3'),(805,'/deps')]),
            'signoff':('Sign-off belongs to one revision',[(802,'/check QA 3 pass'),(804,'/signoff 4'),(802,'/check QA 4 open'),(804,'/signoff 4'),(805,'/deps')]),
        }
        try:
            for key,(title,steps) in scenes.items():
                records=[];cards=[]
                for uid,cmd in steps:
                    role={801:'Coordinator',802:'QA owner',803:'Docs owner',804:'Reviewer',805:'Observer'}[uid]
                    reply=await h.send(uid,cmd);records.append(dict(role=role,command=cmd,reply=reply))
                    cards.append(f'<article><b>{role}</b> <code>{escape(cmd)}</code><pre>{escape(reply)}</pre></article>')
                out[key]=records
                (folder/f'{key}.html').write_text(f'''<!doctype html><meta charset=utf-8><title>{title}</title><style>body{{background:#10203a;color:#edf6ff;margin:25px auto;width:970px;font:16px/1.4 system-ui}}h1{{margin:0;font-size:38px}}article{{background:#1e3651;border:1px solid #5e7691;border-radius:10px;padding:8px 13px;margin:9px 0}}b{{color:#aff1df}}pre{{margin:2px 0;white-space:pre-wrap;font:16px/1.38 monospace}}code{{color:#ffe4ac;margin-left:10px}}</style><b>RELEASE READINESS BOARD · ACTUAL LOCAL BOT TRIAL</b><h1>{title}</h1><p>Real command handlers against a simulated Bot API. Nothing is deployed.</p>{''.join(cards)}''',encoding='utf8')
            (folder/'transcript.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
        finally:await h.app.shutdown()


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
