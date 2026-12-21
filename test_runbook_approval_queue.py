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
from runbook_approval_queue import build, Queue

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        name=url.rsplit('/',1)[-1]; params=request_data.parameters if request_data else {}
        if name=='getMe':result={'id':10,'is_bot':True,'first_name':'Shift','username':'shift_demo_bot'}
        elif name=='sendMessage':
            uid=int(params['chat_id']);text=params['text'];self.out.append((uid,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':uid,'type':'private'},'text':text}
        else:raise AssertionError(name)
        return 200,json.dumps({'ok':True,'result':result}).encode()

class Trial:
    async def start(self,root):
        self.ledger=Queue(root/'runbook.sqlite');self.at=1767528000;self.n=0;self.api=API()
        self.app=build('111:OFFLINE_ONLY',self.ledger,{801},{802,803},{804},request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        message={'message_id':n,'date':self.at,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'text':text,
            'chat':{'id':uid if private else -800,'type':'private' if private else 'group'},'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json(dict(update_id=n,message=message),self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class Runbook(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.h=await Trial().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_open_checks_and_distinct_reviewers(self):
        send=self.h.send;await send(801,'/stage BOOK-1 qa:open docs:pass')
        self.assertIn('Open checks',await send(802,'/approve BOOK-1 1'));await send(801,'/stage BOOK-1 qa:pass docs:pass')
        self.assertIn('1/2',await send(802,'/approve BOOK-1 2'));self.assertIn('Already approved',await send(802,'/approve BOOK-1 2'))
        self.assertIn('2/2',await send(803,'/approve BOOK-1 2'));self.assertIn('complete',await send(801,'/review BOOK-1'))
    async def test_replacement_invalidates_approval_and_stale_revision(self):
        send=self.h.send;await send(801,'/stage BOOK-1 qa:pass');await send(802,'/approve BOOK-1 1');await send(801,'/stage BOOK-1 qa:pass docs:pass')
        self.assertIn('0/2',await send(801,'/review BOOK-1'));self.assertIn('Stale revision',await send(803,'/approve BOOK-1 1'))
    async def test_same_content_preserves_approval_and_totals_are_redacted(self):
        send=self.h.send;await send(801,'/stage BOOK-1 qa:pass docs:pass');await send(802,'/approve BOOK-1 1')
        self.assertIn('r1 stays',await send(801,'/stage BOOK-1 docs:pass qa:pass'));self.assertIn('1/2',await send(802,'/review BOOK-1'))
        totals=await send(804,'/totals');self.assertIn('awaiting approvals: 1',totals);self.assertNotIn('BOOK',totals);self.assertNotIn('qa',totals)
    async def test_group_outsider_and_owner_vote(self):
        send=self.h.send;await send(801,'/stage BOOK-1 qa:pass')
        self.assertIsNone(await send(802,'/review BOOK-1',False));self.assertIsNone(await send(809,'/review BOOK-1'))
        self.assertIn('separate reviewer',await send(801,'/approve BOOK-1 1'))
    async def test_competing_revision_and_vote_clear_old_decision(self):
        q=self.h.ledger;q.submit('BOOK-1',801,['qa:pass']);gate=Barrier(2)
        def run(action):
            gate.wait(timeout=3)
            if action=='replace':q.submit('BOOK-1',801,['qa:pass','docs:pass'])
            else:
                try:q.decide('BOOK-1',802,1,{802,803})
                except ValueError:pass
        with ThreadPoolExecutor(2) as p:list(p.map(run,('replace','vote')))
        self.assertIn('r2 · ready for review · 0/2',q.review('BOOK-1',801,set()))

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as t:
        h=await Trial().start(Path(t))
        try:
            scenes={'supersede':('An edit clears prior approvals',[(801,'/stage BOOK-7 qa:open docs:pass'),(802,'/approve BOOK-7 1'),(801,'/stage BOOK-7 qa:pass docs:pass'),(802,'/approve BOOK-7 2'),(801,'/stage BOOK-7 qa:pass docs:pass smoke:pass'),(803,'/approve BOOK-7 2')]),
                'complete':('Two reviewers complete the current revision',[(802,'/review BOOK-7'),(802,'/approve BOOK-7 3'),(802,'/approve BOOK-7 3'),(803,'/approve BOOK-7 3'),(804,'/totals')])}
            for name,(title,steps) in scenes.items():
                out=[]
                for actor,cmd in steps:
                    ans=await h.send(actor,cmd);label={801:'Owner',802:'Reviewer A',803:'Reviewer B',804:'Lead'}[actor]
                    out.append(f'<article><b>{label}</b> <code>{escape(cmd)}</code><pre>{escape(ans)}</pre></article>')
                (folder/f'{name}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>body{{background:#111e30;color:#edf6ff;margin:25px auto;width:950px;font:16px/1.4 system-ui}}h1{{margin:0;font-size:38px}}article{{background:#1a314c;border:1px solid #4c6c8b;border-radius:10px;padding:9px 14px;margin:9px 0}}b{{color:#aff1df}}pre{{margin:3px 0;white-space:pre-wrap;font:16px/1.45 monospace}}code{{color:#ffe4ac;margin-left:10px}}</style><b>RUNBOOK APPROVAL QUEUE · ACTUAL LOCAL BOT TRIAL</b><h1>{title}</h1><p>Real Telegram handlers and simulated Bot API. All checklist values are invented.</p>{''.join(out)}''',encoding='utf-8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
