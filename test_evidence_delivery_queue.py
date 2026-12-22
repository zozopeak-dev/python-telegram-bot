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
from evidence_delivery_queue import build, Queue

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        name=url.rsplit('/',1)[-1]; params=request_data.parameters if request_data else {}
        if name=='getMe':result={'id':10,'is_bot':True,'first_name':'Evidence','username':'evidence_demo_bot'}
        elif name=='sendMessage':
            uid=int(params['chat_id']);text=params['text'];self.out.append((uid,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':uid,'type':'private'},'text':text}
        else:raise AssertionError(name)
        return 200,json.dumps({'ok':True,'result':result}).encode()

class Trial:
    async def start(self,root):
        self.ledger=Queue(root/'evidence.sqlite');self.at=1767528000;self.n=0;self.api=API()
        self.app=build(self.ledger,senders={801},reviewers={802},recipients={803},leads={804},request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        message={'message_id':n,'date':self.at,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'text':text,
            'chat':{'id':uid if private else -800,'type':'private' if private else 'group'},'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json(dict(update_id=n,message=message),self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class EvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.h = await Trial().start(Path(t.name))
        self.addAsyncCleanup(self.h.app.shutdown)

    async def test_revised_approval(self):
        send = self.h.send
        await send(801,'/stage PACK-7 SET-A'); await send(802,'/approve PACK-7 1')
        await send(801,'/stage PACK-7 SET-B')
        self.assertIn('stale',await send(801,'/dispatch PACK-7 1 accepted'))
        self.assertIn('not allowed',await send(801,'/dispatch PACK-7 2 accepted'))
        self.assertIn('approved',await send(802,'/approve PACK-7 2'))

    async def test_retry_accept_once_and_repeat_receipt(self):
        send = self.h.send
        await send(801,'/stage PACK-7 SET-A'); await send(802,'/approve PACK-7 1')
        self.assertIn('retryable · attempts 1',await send(801,'/dispatch PACK-7 1 retry'))
        self.assertIn('receipt-pending · attempts 2',await send(801,'/dispatch PACK-7 1 accepted'))
        self.assertIn('no new attempt',await send(801,'/dispatch PACK-7 1 accepted'))
        response = await send(803,'/receipt PACK-7 1')
        self.assertIn('received · attempts 2',response)
        self.assertEqual(response,await send(803,'/receipt PACK-7 1'))
        self.assertIn('Use a new package ID',await send(801,'/stage PACK-7 SET-B'))

    async def test_roles_and_private_chat(self):
        send = self.h.send
        await send(801,'/stage PACK-7 SET-A')
        for actor,cmd,private in [(801,'/approve PACK-7 1',True),(803,'/review PACK-7',True),
                (805,'/totals',True),(802,'/approve PACK-7 1',False),(804,'/review PACK-7',True)]:
            self.assertIsNone(await send(actor,cmd,private))
        totals = await send(804,'/totals')
        self.assertIn('staged: 1',totals); self.assertNotIn('PACK-7',totals); self.assertNotIn('SET-A',totals)

    async def test_receipt_requires_handoff_and_retry_limit(self):
        send = self.h.send
        await send(801,'/stage PACK-7 SET-A'); await send(802,'/approve PACK-7 1')
        self.assertIn('not allowed',await send(803,'/receipt PACK-7 1'))
        for n in range(1,4):
            self.assertIn(f'attempts {n}',await send(801,'/dispatch PACK-7 1 retry'))
        self.assertIn('Three attempts used',await send(801,'/dispatch PACK-7 1 accepted'))

    async def test_competing_accepts(self):
        q = self.h.ledger
        q.stage('PACK-7','SET-A'); q.step('approve','PACK-7',1)
        gate = Barrier(3)
        def action(_):
            gate.wait(timeout=4)
            return q.step('dispatch','PACK-7',1,'accepted')
        with ThreadPoolExecutor(3) as pool:
            rs = list(pool.map(action, range(3)))
        self.assertEqual(sum('no new attempt' in s for s in rs),2)
        self.assertIn('attempts 1',q.review('PACK-7'))


async def demo(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        h = await Trial().start(Path(tmp))
        try:
            scenes = {
                'approval': ('Revision change resets approval',[(801,'/stage PACK-7 SET-A'),(802,'/approve PACK-7 1'),(801,'/stage PACK-7 SET-B'),(801,'/dispatch PACK-7 1 accepted'),(802,'/approve PACK-7 2')]),
                'delivery': ('Retry, simulated handoff and receipt',[(801,'/dispatch PACK-7 2 retry'),(801,'/dispatch PACK-7 2 accepted'),(801,'/dispatch PACK-7 2 accepted'),(803,'/receipt PACK-7 2'),(804,'/totals')]),
            }
            transcript = {}
            for name,(title,steps) in scenes.items():
                out = []
                responses = []
                for actor,cmd in steps:
                    answer = await h.send(actor,cmd)
                    role = {801:'Sender',802:'Reviewer',803:'Receipt role',804:'Lead'}[actor]
                    responses.append({'role':role,'command':cmd,'reply':answer})
                    out.append(f'<article><b>{role}</b> <code>{escape(cmd)}</code><pre>{escape(answer)}</pre></article>')
                transcript[name] = responses
                (folder/f'{name}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>body{{background:#10203a;color:#edf6ff;margin:25px auto;width:970px;font:16px/1.4 system-ui}}h1{{margin:0;font-size:38px}}article{{background:#1e3651;border:1px solid #5e7691;border-radius:10px;padding:9px 14px;margin:9px 0}}b{{color:#aff1df}}pre{{margin:3px 0;white-space:pre-wrap;font:16px/1.4 monospace}}code{{color:#ffe4ac;margin-left:10px}}</style><b>EVIDENCE DELIVERY QUEUE · ACTUAL LOCAL BOT TRIAL</b><h1>{title}</h1><p>Real Telegram handlers with a simulated Bot API. No evidence is sent.</p>{''.join(out)}''',encoding='utf-8')
            (folder/'transcript.json').write_text(json.dumps(transcript, ensure_ascii=False, indent=2),encoding='utf-8')
        finally:
            await h.app.shutdown()


if __name__ == '__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':
        asyncio.run(demo(Path(sys.argv[2])))
    else:
        unittest.main()
