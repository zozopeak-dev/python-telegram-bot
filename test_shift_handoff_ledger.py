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
from shift_handoff_ledger import build, Ledger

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
        self.ledger=Ledger(root/'shift.sqlite');self.at=1767528000;self.n=0;self.api=API()
        self.app=build('111:OFFLINE_ONLY',self.ledger,{801,802,803},{803},clock=lambda:self.at,request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        message={'message_id':n,'date':self.at,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'text':text,
            'chat':{'id':uid if private else -800,'type':'private' if private else 'group'},'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json(dict(update_id=n,message=message),self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class Shift(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.h=await Trial().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_private_accept_transfers_responsibility(self):
        send=self.h.send;await send(801,'/add QUEUE-A 802');self.assertNotIn('QUEUE-A',await send(802,'/queue'))
        self.assertIn('still own',await send(801,'/offer QUEUE-A 1'));self.assertIn('incoming offer',await send(802,'/queue'))
        self.assertIn('now own',await send(802,'/accept QUEUE-A 2'));self.assertNotIn('QUEUE-A',await send(801,'/queue'));self.assertIn('r3 · owned',await send(802,'/queue'))
    async def test_old_revision_cannot_accept_reissued_offer(self):
        send=self.h.send;await send(801,'/add QUEUE-A 802');await send(801,'/offer QUEUE-A 1');await send(801,'/cancel QUEUE-A 2');await send(801,'/offer QUEUE-A 3')
        self.assertIn('Stale revision',await send(802,'/accept QUEUE-A 2'));self.assertIn('r5',await send(802,'/accept QUEUE-A 4'))
    async def test_exact_expiry_gives_no_transfer(self):
        send=self.h.send;await send(801,'/add QUEUE-A 802');await send(801,'/offer QUEUE-A 1');self.h.at+=1800
        self.assertNotIn('QUEUE-A',await send(802,'/queue'));self.assertIn('not available',await send(802,'/accept QUEUE-A 2'))
        self.assertIn('r2 · owned',await send(801,'/queue'));self.assertIn('0 pending',await send(803,'/summary'))
    async def test_aggregate_and_access(self):
        send=self.h.send;await send(801,'/add QUEUE-A 802');await send(801,'/offer QUEUE-A 1')
        self.assertNotIn('QUEUE-A',await send(803,'/summary'));self.assertIn('lead-only',await send(801,'/summary'))
        self.assertIsNone(await send(802,'/queue',False));self.assertIsNone(await send(809,'/queue'));self.assertIn('not available',await send(803,'/accept QUEUE-A 2'))
    async def test_accept_cancel_race_has_one_winner(self):
        d=self.h.ledger;t=self.h.at;d.create('QUEUE-A',801,802);d.change('offer','QUEUE-A',801,1,t);gate=Barrier(2)
        def fn(task):
            gate.wait(timeout=3)
            try:d.change(task,'QUEUE-A',802 if task=='accept' else 801,2,t);return 1
            except ValueError:return 0
        with ThreadPoolExecutor(2) as pool: self.assertEqual(sum(pool.map(fn,['accept','cancel'])),1)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as t:
        h=await Trial().start(Path(t))
        try:
            scenes={'offer':('Offer does not transfer ownership',[(801,'/add INV-31 802',True),(801,'/offer INV-31 1',True),(802,'/queue',True),(803,'/summary',True)]),
                'accept':('Only the current offer can be accepted',[(801,'/cancel INV-31 2',True),(801,'/offer INV-31 3',True),(802,'/accept INV-31 2',True),(802,'/accept INV-31 4',True),(801,'/queue',True),(802,'/queue',True)])}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,command,private in calls:
                    result=await h.send(actor,command,private);label={801:'Primary',802:'Backup',803:'Lead'}[actor]
                    cards.append(f'<article><b>{label}</b> <code>{escape(command)}</code><pre>{escape(result or "No reply")}</pre></article>')
                (folder/f'{key}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>body{{background:#111e30;color:#eff6ff;margin:24px auto;width:950px;font:16px/1.4 system-ui}}h1{{margin:0;font-size:40px}}article{{background:#1a314c;border:1px solid #4c6c8b;border-radius:10px;padding:9px 14px;margin:9px 0}}b{{color:#aff1df}}pre{{margin:3px 0;white-space:pre-wrap;font:16px/1.45 monospace}}code{{color:#ffe4ac;margin-left:10px}}</style><b>SHIFT HANDOFF LEDGER · ACTUAL LOCAL BOT TRIAL</b><h1>{title}</h1><p>Real Telegram handlers, simulated Bot API, and a fixed UTC demo clock. All values invented.</p>{''.join(cards)}''',encoding='utf-8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
