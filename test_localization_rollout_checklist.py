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
from localization_rollout_checklist import build, Rollout, validate

AR={'title':'مرحباً {name}','body':'يبدأ إطلاق {name} في {date}.'}
AR_BROKEN={'title':'مرحباً {name}','body':'يبدأ إطلاق {name} قريباً.'}
AR_NEW={'title':'أهلاً {name}','body':'يبدأ إطلاق {name} في {date}.'}
FR={'title':'Bonjour {name}','body':'Début pour {name} le {date}.'}
REVIEWERS={'ar':{802,803},'fr':{804}}


def stage(locale,rev,copy):return f'/stage {locale} {rev} '+json.dumps(copy,ensure_ascii=False)


class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        call=url.rsplit('/',1)[-1];params=request_data.parameters if request_data else {}
        if call=='getMe':result={'id':10,'is_bot':True,'first_name':'Rollout','username':'local_rollout_example_bot'}
        elif call=='sendMessage':
            user,text=int(params['chat_id']),params['text'];self.out.append((user,text))
            result={'message_id':len(self.out),'date':1767528000,'chat':{'id':user,'type':'private'},'text':text}
        else:raise AssertionError(call)
        return 200,json.dumps({'ok':True,'result':result},ensure_ascii=False).encode()


class Trial:
    async def start(self,root):
        self.board=Rollout(root/'rollout.sqlite',REVIEWERS);self.n=0;self.api=API()
        self.app=build(self.board,{801},{805},self.api,API());await self.app.initialize();return self
    async def send(self,user,text,private=True):
        self.n+=1;n=self.n;before=len(self.api.out)
        msg={'message_id':n,'date':1767528000,'from':{'id':user,'first_name':'Synthetic','is_bot':False},'text':text,
             'chat':{'id':user if private else -42,'type':'private' if private else 'group'},
             'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json({'update_id':n,'message':msg},self.app.bot));out=self.api.out[before:]
        if not out:return None
        assert len(out)==1 and out[0][0]==user
        return out[0][1]


class RolloutTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.h=await Trial().start(Path(t.name));self.s=self.h.send;self.addAsyncCleanup(self.h.app.shutdown)

    async def test_broken_placeholder_blocks_review_and_no_false_preview(self):
        self.assertIn('blocked',await self.s(801,stage('ar',0,AR_BROKEN)))
        self.assertIn('counts do not match',await self.s(802,'/preview ar'))
        self.assertIn('still block',await self.s(802,'/ack ar 1'))
        self.assertIn('Blocked: 1',await self.s(805,'/status'))

    async def test_distinct_scoped_acknowledgments_and_duplicate(self):
        await self.s(801,stage('ar',0,AR));await self.s(801,stage('fr',0,FR))
        self.assertIn('الفريق التجريبي',await self.s(802,'/preview ar'))
        self.assertIn('No access',await self.s(804,'/ack ar 1'));self.assertIn('No access',await self.s(802,'/preview fr'))
        self.assertIn('1/2',await self.s(802,'/ack ar 1'));self.assertIn('already acknowledged · 1/2',await self.s(802,'/ack ar 1'))
        self.assertIn('2/2',await self.s(803,'/ack ar 1'));self.assertIn('1/2 ready',await self.s(805,'/status'))
        await self.s(804,'/ack fr 1');self.assertIn('2/2 ready',await self.s(805,'/status'))

    async def test_content_changes_clear_acknowledgments_but_identical_copy_does_not(self):
        await self.s(801,stage('ar',0,AR));await self.s(802,'/ack ar 1');await self.s(803,'/ack ar 1')
        self.assertIn('unchanged',await self.s(801,stage('ar',1,AR)));self.assertIn('1/2 ready',await self.s(805,'/status'))
        self.assertIn('r2 staged',await self.s(801,stage('ar',1,AR_NEW)))
        self.assertIn('Stale',await self.s(802,'/ack ar 1'));self.assertIn('0/2 ready',await self.s(805,'/status'))
        self.assertIn('1/2',await self.s(802,'/ack ar 2'))

    async def test_reviewer_preview_and_status_never_leak_to_other_roles_or_group(self):
        await self.s(801,stage('ar',0,AR));self.assertIsNone(await self.s(801,'/preview ar'))
        self.assertIsNone(await self.s(805,'/preview ar'));self.assertIsNone(await self.s(805,'/status',False));self.assertIsNone(await self.s(899,'/status'))
        result=await self.s(805,'/status');self.assertNotIn('الفريق',result);self.assertNotIn(' ar',result);self.assertNotIn('802',result)

    async def test_malformed_and_extended_placeholder_syntax_rejected(self):
        self.assertIn('malformed braces',validate({'title':'{name','body':'{name} {date}'})[0]);self.assertIn('unsupported',validate({'title':'{name.foo}','body':'{name} {date}'})[0]);self.assertFalse(validate({'title':'{{local}} {name}','body':'{name} {date}'}))
        cmd='/stage ar 0 {"title":"{name}","title":"{name}","body":"{name} {date}"}'
        self.assertIn('repeats a key',await self.s(801,cmd));self.assertIn('Not staged: 2',await self.s(805,'/status'))

    async def test_concurrent_replacement_cannot_inherit_old_vote(self):
        await self.s(801,stage('ar',0,AR));b=self.h.board;gate=Barrier(2)
        def op(which):
            gate.wait(timeout=4)
            if which=='stage':return b.stage('ar',1,AR_NEW)
            try:return b.ack(802,'ar',1)
            except ValueError:return 'stale'
        with ThreadPoolExecutor(2) as pool:list(pool.map(op,['ack','stage']))
        self.assertIn('1/2',b.ack(803,'ar',2));self.assertIn('0/2 ready',b.status())


async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    scenes={
        'checks':('Placeholder mismatch blocks the locale',[(801,stage('ar',0,AR_BROKEN)),(802,'/ack ar 1'),(801,stage('ar',1,AR)),(802,'/preview ar'),(804,'/preview ar')]),
        'approval':('New copy needs fresh acknowledgments',[(802,'/ack ar 2'),(802,'/ack ar 2'),(803,'/ack ar 2'),(805,'/status'),(801,stage('ar',2,AR_NEW)),(803,'/ack ar 2'),(805,'/status')]),
    }
    roles={801:'Coordinator',802:'Arabic reviewer A',803:'Arabic reviewer B',804:'French reviewer',805:'Observer'}
    with TemporaryDirectory() as tmp:
        h=await Trial().start(Path(tmp));report={}
        try:
            for tag,(title,steps) in scenes.items():
                report[tag]=[];cards=[]
                for user,cmd in steps:
                    reply=await h.send(user,cmd);assert reply
                    report[tag].append(dict(role=roles[user],command=cmd,reply=reply))
                    cards.append(f'<article><b>{roles[user]}</b> <code dir="auto">{escape(cmd)}</code><pre dir="auto">{escape(reply)}</pre></article>')
                (folder/f'{tag}.html').write_text(f'''<!doctype html><meta charset="utf-8"><title>{title}</title><style>body{{background:#19232c;color:#f2f8fd;margin:28px auto;width:1000px;font:16px/1.4 system-ui}}h1{{margin:0 0 10px;font-size:39px}}article{{background:#263845;border:1px solid #566e80;border-radius:10px;padding:7px 12px;margin:8px 0}}b{{color:#b1f1df}}pre{{margin:2px 0;white-space:pre-wrap;font:15px/1.36 monospace}}code{{color:#f5d5a6;margin-left:8px}}p{{color:#c2d6e5}}</style><b>LOCALIZATION ROLLOUT / ACTUAL OFFLINE BOT TRIAL</b><h1>{title}</h1><p>Synthetic locales and reviewers. Real command handlers against an in-process Bot API, nothing sent to Telegram.</p>{''.join(cards)}''',encoding='utf-8')
            (folder/'transcript.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        finally:await h.app.shutdown()


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
