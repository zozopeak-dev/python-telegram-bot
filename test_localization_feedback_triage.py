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
from localization_feedback_triage import build, Triage

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        name=url.rsplit('/',1)[-1]; params=request_data.parameters if request_data else {}
        if name=='getMe':result={'id':10,'is_bot':True,'first_name':'Triage','username':'triage_demo_bot'}
        elif name=='sendMessage':
            uid=int(params['chat_id']);text=params['text'];self.out.append((uid,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':uid,'type':'private'},'text':text}
        else:raise AssertionError(name)
        return 200,json.dumps({'ok':True,'result':result}).encode()

class Trial:
    async def start(self,root):
        self.ledger=Triage(root/'triage.sqlite',{'ar':{802},'fr':{803}});self.at=1767528000;self.n=0;self.api=API()
        self.app=build('111:OFFLINE_ONLY',self.ledger,{801},{804},request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        message={'message_id':n,'date':self.at,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'text':text,
            'chat':{'id':uid if private else -800,'type':'private' if private else 'group'},'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json(dict(update_id=n,message=message),self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class Feedback(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.h=await Trial().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_ar_priority_order(self):
        s=self.h.send;await s(801,'/note AR-1 ar minor مسافة زائدة');await s(801,'/note AR-2 ar blocker عنوان ناقص');out=await s(802,'/queue ar')
        self.assertLess(out.index('AR-2'),out.index('AR-1'));self.assertIn('عنوان ناقص',out)
    async def test_locale_and_group_scope(self):
        s=self.h.send;await s(801,'/note AR-1 ar blocker عنوان ناقص');self.assertIn('unavailable',await s(803,'/queue ar'));self.assertIn('not available',await s(803,'/resolve AR-1 1'));self.assertIsNone(await s(802,'/queue ar',False));self.assertIsNone(await s(899,'/queue ar'))
    async def test_edit_invalidates_stale_resolution(self):
        s=self.h.send;await s(801,'/note AR-1 ar blocker عنوان ناقص');await s(801,'/note AR-1 ar major عنوان ناقص');self.assertIn('Stale',await s(802,'/resolve AR-1 1'));self.assertIn('resolved at r2',await s(802,'/resolve AR-1 2'))
    async def test_aggregate_does_not_return_details(self):
        s=self.h.send;await s(801,'/note FR-1 fr major Vérifier le titre');out=await s(804,'/totals');self.assertIn('Open: 1',out);self.assertNotIn('FR-1',out);self.assertNotIn('titre',out)
    async def test_race_leaves_current_revision_open(self):
        q=self.h.ledger;q.submit('AR-1','ar','major','first',801);gate=Barrier(2)
        def act(x):
            gate.wait(timeout=3)
            try:
                if x:q.resolve('AR-1',1,802)
                else:q.submit('AR-1','ar','major','updated',801)
            except ValueError:assert x
        with ThreadPoolExecutor(2) as pool:list(pool.map(act,(0,1)))
        self.assertIn('r2 · major | updated',q.list('ar',802))

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as t:
        h=await Trial().start(Path(t))
        try:
            scenes={'queue':('Review notes stay in their locale queue',[(801,'/note AR-1 ar minor مسافة زائدة'),(801,'/note AR-2 ar blocker عنوان ناقص'),(801,'/note FR-1 fr major Vérifier le titre'),(802,'/queue ar'),(803,'/queue ar')]),
                'resolve':('Resolve the current revision only',[(801,'/note AR-2 ar major عنوان ناقص'),(802,'/resolve AR-2 1'),(802,'/resolve AR-2 2'),(804,'/totals')])}
            for name,(title,steps) in scenes.items():
                cards=[]
                for actor,cmd in steps:
                    ans=await h.send(actor,cmd);label={801:'Author',802:'Arabic reviewer',803:'French reviewer',804:'Lead'}[actor]
                    cards.append(f'<article><b>{label}</b> <code>{escape(cmd)}</code><pre>{escape(ans)}</pre></article>')
                (folder/f'{name}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>body{{background:#111e30;color:#eff6ff;margin:26px auto;width:950px;font:16px/1.4 system-ui}}h1{{margin:0;font-size:39px}}article{{background:#1a314c;border:1px solid #4c6c8b;border-radius:10px;padding:9px 14px;margin:9px 0}}b{{color:#aff1df}}pre{{margin:3px 0;white-space:pre-wrap;font:16px/1.45 monospace}}code{{color:#ffe4ac;margin-left:10px}}</style><b>LOCALIZATION FEEDBACK TRIAGE · ACTUAL LOCAL BOT TRIAL</b><h1>{title}</h1><p>Actual handlers against a simulated Bot API. All notes are invented.</p>{''.join(cards)}''',encoding='utf-8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
