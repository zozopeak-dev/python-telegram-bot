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
from qa_retest_queue import Queue,build

REPORTER,LEAD,FIXER,TESTER,OTHER,GUEST=501,502,503,504,505,506
ROLES=dict(leads={LEAD},fixers={FIXER},testers={TESTER,OTHER,FIXER,REPORTER})

class API(BaseRequest):
    read_timeout=None
    def __init__(self): self.out=[]
    async def initialize(self): pass
    async def shutdown(self): pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        cmd=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if cmd=='getMe': obj={'id':99,'is_bot':True,'first_name':'Retest','username':'retest_demo_bot'}
        elif cmd in ('sendMessage','sendDocument'):
            doc=None
            if cmd=='sendDocument':
                item,=request_data.multipart_data.values()
                assert item[0]=='qa-closeout.csv'
                doc=item[1].decode()
            to=int(p['chat_id']);text=p.get('text') or p.get('caption')
            self.out.append((to,text,doc))
            obj={'message_id':len(self.out)+10,'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':text} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else: raise AssertionError(cmd)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.queue=Queue(root/'retests.sqlite');self.api=API();self.n=0
        self.app=build('111:OFFLINE_ONLY',self.queue,{REPORTER},**ROLES,request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,cmd,kind='private'):
        self.n+=1;n=self.n;before=len(self.api.out)
        ob={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if kind=='private' else -900,'type':kind},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(ob,self.app.bot));new=self.api.out[before:]
        if not new: return None,None
        assert len(new)==1 and new[0][0]==uid
        return new[0][1:]
    async def seed(self):
        await self.send(REPORTER,'/report critical Synthetic invoice panel clips')
        await self.send(LEAD,f'/route 1 {FIXER}')
        await self.send(FIXER,'/fixed 1 1 PATCH-A')

class Retest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.h=await Run().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_lifecycle_stale_retest_and_closed_only_export(self):
        h=self.h;await h.seed()
        await h.send(REPORTER,'/report minor Synthetic unopened case')
        self.assertEqual((await h.send(LEAD,'/export'))[1],'case_id,severity,retest_rounds\r\n')
        await h.send(LEAD,f'/assign 1 1 {TESTER}')
        self.assertIn('reopened',(await h.send(TESTER,'/verify 1 1 fail QA-FAIL'))[0])
        self.assertIn('QA-FAIL',(await h.send(FIXER,'/status 1'))[0])
        await h.send(FIXER,'/fixed 1 2 PATCH-B');await h.send(LEAD,f'/assign 1 2 {TESTER}')
        self.assertIn('Not available',(await h.send(TESTER,'/verify 1 1 pass QA-OLD'))[0])
        self.assertIn('closed',(await h.send(TESTER,'/verify 1 2 pass QA-PASS'))[0])
        self.assertEqual((await h.send(LEAD,'/export'))[1],'case_id,severity,retest_rounds\r\n1,critical,2\r\n')
    async def test_independent_assignment_and_private_authority(self):
        h=self.h;await h.seed()
        for actor in (FIXER,REPORTER): self.assertIn('Not available',(await h.send(LEAD,f'/assign 1 1 {actor}'))[0])
        await h.send(LEAD,f'/assign 1 1 {TESTER}')
        self.assertIn('PATCH-A',(await h.send(TESTER,'/status 1'))[0])
        self.assertNotIn('PATCH-A',(await h.send(REPORTER,'/status 1'))[0])
        self.assertIn('not available',(await h.send(OTHER,'/status 1'))[0])
        self.assertIn('Not available',(await h.send(OTHER,'/verify 1 1 pass QA-OTHER'))[0])
        self.assertIn('Lead role',(await h.send(TESTER,'/export'))[0])
        self.assertEqual(await h.send(LEAD,'/export','group'),(None,None))
        self.assertEqual(await h.send(GUEST,'/status 1'),(None,None))
    async def test_validation_and_priority_queue(self):
        h=self.h
        self.assertIn('critical, major',(await h.send(REPORTER,'/report urgent Synthetic typo'))[0])
        await h.send(REPORTER,'/report minor Synthetic spacing')
        await h.send(REPORTER,'/report critical Synthetic outage')
        self.assertTrue((await h.send(LEAD,'/queue'))[0].startswith('#2 · critical'))
        self.assertIn('No open cases',(await h.send(TESTER,'/queue'))[0]);await h.send(LEAD,f'/route 2 {FIXER}')
        self.assertIn('No links',(await h.send(FIXER,'/fixed 2 1 https://example.invalid/test'))[0])
        self.assertIn('fixing',(await h.send(FIXER,'/status 2'))[0])
    async def test_same_round_race_one_wins(self):
        h=self.h;await h.seed();race=Barrier(2)
        def assign(tester):
            race.wait(timeout=3)
            try: return h.queue.move(1,LEAD,'assign',**ROLES,person=tester,round_=1)
            except ValueError:return None
        with ThreadPoolExecutor(2) as pool: result=list(pool.map(assign,(TESTER,OTHER)))
        self.assertEqual(result.count(('retesting',1)),1)
        with h.queue.db() as db: self.assertEqual(db.execute("SELECT count(*) FROM trail WHERE action='assign'").fetchone()[0],1)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Run().start(Path(tmp))
        try:
            await h.seed()
            scenes={
              'private':('Only an independent tester can take the case',[(LEAD,f'/assign 1 1 {FIXER}'),(LEAD,f'/assign 1 1 {TESTER}'),(OTHER,'/status 1'),(TESTER,'/status 1')]),
              'retest':('A failed test opens a new round',[(TESTER,'/verify 1 1 fail QA-FAIL'),(FIXER,'/status 1'),(FIXER,'/fixed 1 2 PATCH-B'),(LEAD,f'/assign 1 2 {TESTER}'),(TESTER,'/verify 1 1 pass QA-STALE')]),
              'closeout':('One verified closure, no private fields',[(REPORTER,'/report minor Synthetic issue still open'),(TESTER,'/verify 1 2 pass QA-PASS'),(LEAD,'/export')])}
            labels={REPORTER:'Reporter',LEAD:'Lead',FIXER:'Fixer',TESTER:'Assigned tester',OTHER:'Unassigned tester'}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,cmd in calls:
                    text,doc=await h.send(actor,cmd)
                    extra=f'<b>Redacted CSV</b><pre>{escape(doc)}</pre>' if doc else ''
                    cards.append(f'<article><b>{labels[actor]}</b><pre>{escape(cmd)}</pre><b>Bot response</b><pre>{escape(text)}</pre>{extra}</article>')
                (folder/(key+'.html')).write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>body{{margin:0;background:#101b2d;color:#edf5ff;font:16px/1.4 system-ui}}main{{max-width:930px;margin:auto;padding:26px 18px}}h1{{font-size:clamp(28px,5vw,44px);margin:.3rem 0 .6rem}}p{{color:#c8d9ec}}b{{color:#a9eadc}}article{{background:#1b314d;border:1px solid #466585;border-radius:10px;padding:8px 14px;margin:10px 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;margin:3px 0 6px;padding:5px 9px;background:#12243b;border-radius:4px;font:15px/1.4 monospace}}</style></head><body><main><b>QA RETEST QUEUE / ACTUAL LOCAL TRIAL</b><h1>{title}</h1><p>Real Telegram handlers, simulated Bot API and synthetic records. No live messages.</p>{''.join(cards)}</main></body></html>''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
