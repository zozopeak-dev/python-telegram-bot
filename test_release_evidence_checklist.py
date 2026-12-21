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
from release_evidence_checklist import Checklist,build

OWNER,LEAD,QA,DOCS,GUEST=701,702,703,704,705
ROUTES={'qa':QA,'docs':DOCS}

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self): pass
    async def shutdown(self): pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        cmd=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if cmd=='getMe':obj={'id':99,'is_bot':True,'first_name':'Evidence Review','username':'release_evidence_demo_bot'}
        elif cmd in ('sendMessage','sendDocument'):
            doc=None
            if cmd=='sendDocument':
                item,=request_data.multipart_data.values();assert item[0]=='evidence-closeout.csv';doc=item[1].decode()
            to=int(p['chat_id']);text=p.get('text') or p.get('caption');self.out.append((to,text,doc))
            obj={'message_id':len(self.out)+10,'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':text} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError(cmd)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.d=Checklist(root/'evidence.sqlite',ROUTES);self.api=API();self.n=0
        self.app=build('111:OFFLINE_ONLY',self.d,{OWNER},{LEAD},request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,cmd,kind='private'):
        self.n+=1;n=self.n;before=len(self.api.out)
        ob={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if kind=='private' else -900,'type':kind},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(ob,self.app.bot));new=self.api.out[before:]
        if not new:return None,None
        assert len(new)==1 and new[0][0]==uid
        return new[0][1:]
    async def seed(self):
        await self.send(OWNER,'/release demo-web')

class Evidence(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.h=await Run().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_missing_evidence_and_typed_references(self):
        h=self.h;await h.seed()
        self.assertIn('docs (missing), qa (missing)',(await h.send(LEAD,'/closeout 1 0'))[0])
        self.assertIn('like QA-123',(await h.send(OWNER,'/evidence 1 qa DOCS-A1'))[0])
        self.assertIn('like QA-123',(await h.send(OWNER,'/evidence 1 qa https://example.invalid/qa'))[0])
        self.assertIn('owner',(await h.send(QA,'/evidence 1 qa QA-A1'))[0])
        await h.send(OWNER,'/evidence 1 qa QA-A1')
        self.assertIn('revision unchanged',(await h.send(OWNER,'/evidence 1 qa qa-a1'))[0])
        self.assertIn('generation 1',(await h.send(OWNER,'/status 1'))[0])
    async def test_item_scope_and_private_chats(self):
        h=self.h;await h.seed();await h.send(OWNER,'/evidence 1 docs DOCS-A1')
        self.assertIn('not available',(await h.send(QA,'/item 1 docs'))[0]);self.assertIn('assigned item',(await h.send(QA,'/decide 1 docs 1 approve'))[0])
        self.assertIn('not available',(await h.send(LEAD,'/item 1 docs'))[0]);self.assertIn('DOCS-A1',(await h.send(DOCS,'/item 1 docs'))[0])
        self.assertNotIn('docs ·',(await h.send(QA,'/status 1'))[0]);self.assertEqual(await h.send(LEAD,'/status 1','group'),(None,None));self.assertEqual(await h.send(GUEST,'/item 1 docs'),(None,None))
    async def test_revisions_gate_closeout_and_redact(self):
        h=self.h;await h.seed();await h.send(OWNER,'/evidence 1 qa QA-A1');await h.send(OWNER,'/evidence 1 docs DOCS-A1')
        self.assertIn('short review reason',(await h.send(QA,'/decide 1 qa 1 reject'))[0]);await h.send(QA,'/decide 1 qa 1 reject || Attach a run for both builds.')
        self.assertIn('both builds',(await h.send(OWNER,'/item 1 qa'))[0]);self.assertNotIn('both builds',(await h.send(LEAD,'/status 1'))[0]);
        await h.send(DOCS,'/decide 1 docs 1 approve');await h.send(OWNER,'/evidence 1 qa QA-A2')
        self.assertIn('revision is stale',(await h.send(QA,'/decide 1 qa 1 approve'))[0]);self.assertIn('generation is stale',(await h.send(LEAD,'/closeout 1 2'))[0]);
        self.assertIn('qa (pending)',(await h.send(LEAD,'/closeout 1 3'))[0]);self.assertIn('fully reviewed',(await h.send(LEAD,'/export 1'))[0]);
        await h.send(QA,'/decide 1 qa 2 approve');await h.send(LEAD,'/closeout 1 3');
        self.assertIn('closeout is locked',(await h.send(OWNER,'/evidence 1 qa QA-A3'))[0].lower());self.assertIn('lead role',(await h.send(OWNER,'/export 1'))[0].lower());
        self.assertEqual((await h.send(LEAD,'/export 1'))[1],'release_id,generation,item_type,approved_revision\r\n1,3,docs,1\r\n1,3,qa,2\r\n')
    async def test_race_replacement_prevents_stale_close(self):
        h=self.h;await h.seed()
        for kind,ref,user in [('qa','QA-A1',QA),('docs','DOCS-A1',DOCS)]:
            await h.send(OWNER,f'/evidence 1 {kind} {ref}');await h.send(user,f'/decide 1 {kind} 1 approve')
        gate=Barrier(2)
        def act(name):
            gate.wait(timeout=3)
            try:
                if name=='close':h.d.close(1,LEAD,2)
                else:h.d.submit(1,'qa',OWNER,'QA-A2')
                return name
            except ValueError:return None
        with ThreadPoolExecutor(2) as p:found=[x for x in p.map(act,('close','edit')) if x]
        self.assertEqual(len(found),1)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Run().start(Path(tmp))
        try:
            await h.seed()
            scenes={
             'intake':('Closeout needs typed evidence for every required item',[(LEAD,'/closeout 1 0'),(OWNER,'/evidence 1 qa DOCS-A1'),(OWNER,'/evidence 1 qa QA-A1'),(DOCS,'/item 1 qa'),(QA,'/item 1 qa')]),
             'revision':('Replace rejected evidence and review it again',[(QA,'/decide 1 qa 1 reject || Add both test runs.'),(OWNER,'/evidence 1 qa QA-A2'),(QA,'/decide 1 qa 1 approve'),(OWNER,'/evidence 1 docs DOCS-A1'),(DOCS,'/decide 1 docs 1 approve')]),
             'closeout':('Export only the approved versions',[(LEAD,'/closeout 1 3'),(QA,'/decide 1 qa 2 approve'),(LEAD,'/closeout 1 3'),(LEAD,'/export 1')])}
            labels={OWNER:'Release owner',LEAD:'Release lead',QA:'QA reviewer',DOCS:'Docs reviewer'}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,cmd in calls:
                    text,doc=await h.send(actor,cmd)
                    extra=f'<b>Redacted closeout CSV</b><pre>{escape(doc)}</pre>' if doc else ''
                    cards.append(f'<article><b>{labels[actor]}</b><pre>{escape(cmd)}</pre><b>Bot response</b><pre>{escape(text)}</pre>{extra}</article>')
                (folder/(key+'.html')).write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>body{{background:#101b2d;color:#edf5ff;margin:0;font:16px/1.4 system-ui}}main{{max-width:930px;margin:auto;padding:26px 18px}}h1{{font-size:clamp(28px,5vw,44px);margin:.25rem 0 .5rem}}p{{color:#c8d9ec}}b{{color:#a9eadc}}article{{background:#1b314d;border:1px solid #466585;border-radius:10px;padding:8px 14px;margin:10px 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;margin:3px 0 6px;padding:5px 9px;background:#12243b;border-radius:4px;font:15px/1.4 monospace}}</style><main><b>RELEASE EVIDENCE CHECKLIST / ACTUAL LOCAL TRIAL</b><h1>{title}</h1><p>Real Telegram handlers with a simulated Bot API. Every item and reference is synthetic.</p>{''.join(cards)}</main>''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
