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
from training_checklist_queue import build, Checklist

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        name=url.rsplit('/',1)[-1]; params=request_data.parameters if request_data else {}
        if name=='getMe':result={'id':10,'is_bot':True,'first_name':'Training','username':'training_demo_bot'}
        elif name=='sendMessage':
            uid=int(params['chat_id']);text=params['text'];self.out.append((uid,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':uid,'type':'private'},'text':text}
        else:raise AssertionError(name)
        return 200,json.dumps({'ok':True,'result':result}).encode()

class Trial:
    async def start(self,root):
        self.ledger=Checklist(root/'training.sqlite',{'FIELD':{802,803},'DESK':{805,806}});self.at=1767528000;self.n=0;self.api=API()
        self.app=build(self.ledger,{801},{804},self.api,API())
        await self.app.initialize();return self
    async def send(self,uid,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        message={'message_id':n,'date':self.at,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'text':text,
            'chat':{'id':uid if private else -800,'type':'private' if private else 'group'},'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json(dict(update_id=n,message=message),self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==uid
        return out[0][1]

class TrainingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.h=await Trial().start(Path(t.name)); self.addAsyncCleanup(self.h.app.shutdown)

    async def test_two_distinct_acknowledgements(self):
        send=self.h.send;await send(801,'/publish FIELD TOOLS SAFETY')
        for m in ('TOOLS','SAFETY'):await send(802,'/done FIELD 1 '+m)
        self.assertIn('1/2',await send(802,'/ack FIELD 1'))
        self.assertIn('1/2',await send(802,'/ack FIELD 1'))
        self.assertIn('Complete all',await send(803,'/ack FIELD 1'))
        for m in ('TOOLS','SAFETY'):await send(803,'/done FIELD 1 '+m)
        self.assertIn('2/2 · complete',await send(803,'/ack FIELD 1'))

    async def test_unchanged_and_new_revision(self):
        send=self.h.send;await send(801,'/publish FIELD TOOLS SAFETY');await send(802,'/done FIELD 1 TOOLS')
        self.assertIn('r1 unchanged',await send(801,'/publish FIELD SAFETY TOOLS'))
        self.assertIn('1/2 done',await send(802,'/mine FIELD'))
        self.assertIn('r2 published',await send(801,'/publish FIELD SAFETY RADIO'))
        self.assertIn('Stale revision',await send(802,'/done FIELD 1 SAFETY'))
        self.assertIn('0/2 done',await send(802,'/mine FIELD'))

    async def test_scope_and_redaction(self):
        send=self.h.send;await send(801,'/publish FIELD TOOLS SAFETY')
        reply=await send(805,'/mine FIELD');self.assertIn('Outside',reply);self.assertNotIn('TOOLS',reply)
        self.assertIsNone(await send(802,'/mine FIELD',False));self.assertIsNone(await send(899,'/mine FIELD'))
        self.assertIsNone(await send(804,'/mine FIELD'));self.assertIsNone(await send(802,'/totals'))
        self.assertEqual(await send(804,'/totals'),'Training totals\nwaiting: 1\ncomplete: 0')

    async def test_module_validation(self):
        send=self.h.send;self.assertIn('distinct',await send(801,'/publish FIELD TOOLS TOOLS'))
        await send(801,'/publish FIELD TOOLS');self.assertIn('Unknown module',await send(802,'/done FIELD 1 RADIO'))
        self.assertIn('numeric revision',await send(802,'/done FIELD ² TOOLS'))
        self.assertIn('1/1 done',await send(802,'/done FIELD 1 TOOLS'))
        self.assertIn('1/1 done',await send(802,'/done FIELD 1 TOOLS'))

    async def test_replacement_races_old_ack(self):
        q=self.h.ledger;q.publish('FIELD',['TOOLS']);q.trainee('done','FIELD',802,1,'TOOLS')
        gate=Barrier(2)
        def race(op):
            gate.wait(timeout=4)
            if op=='replace':q.publish('FIELD',['TOOLS','RADIO'])
            else:
                try:q.trainee('ack','FIELD',802,1)
                except ValueError:pass
        with ThreadPoolExecutor(2) as pool:list(pool.map(race,['replace','ack']))
        self.assertIn('r2 · 0/2',q.trainee('mine','FIELD',802))
        self.assertIn('waiting: 1',q.totals())


async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as t:
        h=await Trial().start(Path(t)); transcript={}
        scenes={
            'revision':('A new revision resets progress',[(801,'/publish FIELD SAFETY TOOLS'),(802,'/done FIELD 1 SAFETY'),(801,'/publish FIELD SAFETY RADIO'),(802,'/done FIELD 1 TOOLS'),(805,'/mine FIELD'),(802,'/mine FIELD')]),
            'completion':('Two trainees acknowledge independently',[(802,'/done FIELD 2 SAFETY'),(802,'/done FIELD 2 RADIO'),(802,'/ack FIELD 2'),(802,'/ack FIELD 2'),(803,'/ack FIELD 2'),(803,'/done FIELD 2 SAFETY'),(803,'/done FIELD 2 RADIO'),(803,'/ack FIELD 2'),(804,'/totals')]),
        }
        try:
            for key,(title,steps) in scenes.items():
                records=[]; cards=[]
                for uid,cmd in steps:
                    role={801:'Coordinator',802:'Trainee A',803:'Trainee B',804:'Lead',805:'Other cohort'}[uid]
                    reply=await h.send(uid,cmd);records.append(dict(role=role,command=cmd,reply=reply))
                    if key!='completion' or not cmd.startswith('/done'):
                        cards.append(f'<article><b>{role}</b> <code>{escape(cmd)}</code><pre>{escape(reply)}</pre></article>')
                transcript[key]=records
                lead='Module completions ran before successful acknowledgements; the timeline focuses on sign-off.' if key=='completion' else 'Real command handlers with a simulated Bot API. No real trainee data.'
                (folder/f'{key}.html').write_text(f'''<!doctype html><meta charset=utf-8><title>{title}</title><style>body{{background:#10203a;color:#edf6ff;margin:25px auto;width:970px;font:16px/1.4 system-ui}}h1{{margin:0;font-size:37px}}article{{background:#1e3651;border:1px solid #5e7691;border-radius:10px;padding:8px 13px;margin:8px 0}}b{{color:#aff1df}}pre{{margin:2px 0;white-space:pre-wrap;font:16px/1.38 monospace}}code{{color:#ffe4ac;margin-left:10px}}</style><b>TRAINING CHECKLIST QUEUE · ACTUAL LOCAL BOT TRIAL</b><h1>{title}</h1><p>{lead}</p>{''.join(cards)}''',encoding='utf-8')
            (folder/'transcript.json').write_text(json.dumps(transcript,ensure_ascii=False,indent=2),encoding='utf8')
        finally:await h.app.shutdown()


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
