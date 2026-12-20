# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio,json,sys,unittest
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from telegram import Update
from telegram.request import BaseRequest
from handoff_signoff import Board,build

OWNER=401; REVIEW=402; OTHER=403; GUEST=404

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        cmd=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if cmd=='getMe':obj={'id':99,'is_bot':True,'first_name':'Signoff','username':'signoff_demo_bot'}
        elif cmd in ('sendMessage','sendDocument'):
            doc=None
            if cmd=='sendDocument':
                item,=request_data.multipart_data.values();assert item[0]=='handoff-signoff.csv';doc=item[1].decode('utf8')
            to=int(p['chat_id']);text=p.get('text') or p.get('caption');self.out.append((to,text,doc))
            obj={'message_id':len(self.out)+10,'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':text} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError(cmd)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.board=Board(root/'board.sqlite');self.api=API();self.n=0;self.app=build('111:OFFLINE_ONLY',self.board,{OWNER,OTHER},{OWNER,REVIEW},request=self.api,updates=API());await self.app.initialize();return self
    async def send(self,uid,cmd,kind='private'):
        self.n+=1;n=self.n;before=len(self.api.out)
        ob={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if kind=='private' else -900,'type':kind},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(ob,self.app.bot));new=self.api.out[before:]
        if not new:return None,None
        assert len(new)==1 and new[0][0]==uid
        return new[0][1:]
    async def new(self):return (await self.send(OWNER,'/batch film audio,captions'))[0]
    async def ready(self):
        await self.new();await self.send(OWNER,'/set 1 audio ready');await self.send(OWNER,'/set 1 captions ready')

class Signoff(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.run=await Run().start(Path(t.name));self.addAsyncCleanup(self.run.app.shutdown)
    async def test_block_then_sign_and_redact(self):
        h=self.run;await h.new();await h.send(OWNER,'/set 1 audio blocked');self.assertIn('every checklist',(await h.send(REVIEW,'/sign 1 2'))[0]);await h.send(OWNER,'/set 1 audio ready');await h.send(OWNER,'/set 1 captions ready');self.assertIn('revision 4 signed',(await h.send(REVIEW,'/sign 1 4'))[0]);_,doc=await h.send(REVIEW,'/export 1');self.assertEqual(doc,'batch_id,signed_revision,ready_items,status\r\n1,4,2,signed\r\n')
    async def test_reopen_clears_signoff_and_rejects_stale_revision(self):
        h=self.run;await h.ready();await h.send(REVIEW,'/sign 1 3');self.assertIn('reopened',(await h.send(OWNER,'/set 1 captions blocked'))[0]);self.assertIn('Export blocked',(await h.send(REVIEW,'/export 1'))[0]);await h.send(OWNER,'/set 1 captions ready');self.assertIn('wrong revision',(await h.send(REVIEW,'/sign 1 3'))[0]);self.assertIn('revision 5 signed',(await h.send(REVIEW,'/sign 1 5'))[0]);self.assertIn('1,5,2,signed',(await h.send(REVIEW,'/export 1'))[1])
    async def test_roles_groups_and_noop(self):
        h=self.run;await h.ready();self.assertIn('own batch',(await h.send(OWNER,'/sign 1 3'))[0]);self.assertEqual(await h.send(REVIEW,'/export 1','group'),(None,None));self.assertEqual(await h.send(GUEST,'/show 1'),(None,None));self.assertIn('not available',(await h.send(OTHER,'/show 1'))[0]);self.assertIn('no revision',(await h.send(OWNER,'/set 1 captions ready'))[0]);self.assertIn('revision 3',(await h.send(REVIEW,'/show 1'))[0])
    async def test_unique_keys_and_double_approval_collision(self):
        h=self.run;await h.ready();self.assertIn('already has',(await h.send(OTHER,'/batch film other'))[0]);self.assertIn('distinct',(await h.send(OTHER,'/batch alternative a,a'))[0]);bar=Barrier(4)
        def try_sign(uid):
            bar.wait(timeout=3)
            try:h.board.sign(1,3,uid);return True
            except ValueError:return False
        with ThreadPoolExecutor(4) as pool:self.assertEqual(sum(pool.map(try_sign,[500,501,502,503])),1)
        self.assertIn('already signed',(await h.send(REVIEW,'/sign 1 3'))[0])

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Run().start(Path(tmp));a=OWNER;b=REVIEW
        try:
            scenes={'blocked':('A blocked item stops signoff',[(a,'/batch film audio,captions'),(a,'/set 1 audio blocked'),(b,'/sign 1 2')]),'signed':('Ready items unlock a private export',[(a,'/set 1 audio ready'),(a,'/set 1 captions ready'),(b,'/sign 1 4'),(b,'/export 1')]),'reopened':('Reopening invalidates the old approval',[(a,'/set 1 captions blocked'),(b,'/export 1'),(b,'/sign 1 4')])}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,cmd in calls:
                    text,doc=await h.send(actor,cmd);extra=f'<b>Redacted CSV</b><pre>{escape(doc)}</pre>' if doc else '';label='Owner' if actor==a else 'Reviewer'
                    cards.append(f'<article><b>{label}</b><pre>{escape(cmd)}</pre><b>Bot response</b><pre>{escape(text)}</pre>{extra}</article>')
                (folder/f'{key}.html').write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>*{{box-sizing:border-box}}body{{margin:0;background:#121e31;color:#eff6ff;font:16px/1.45 system-ui}}main{{max-width:960px;margin:auto;padding:1.6rem 1rem}}h1{{font-size:clamp(2rem,5vw,3rem);line-height:1.14;margin:.35rem 0}}p{{color:#c8d9ec}}b{{color:#adf0df}}article{{background:#1b314d;border:1px solid #466585;border-radius:.6rem;padding:.55rem .8rem;margin:.6rem 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;margin:.25rem 0 .45rem;padding:.4rem .55rem;background:#12243b;border-radius:.3rem;font:.94rem/1.48 ui-monospace,monospace}}</style></head><body><main><b>Telegram Handoff Signoff · Actual local run</b><h1>{title}</h1><p>Real Python Telegram Bot handlers, simulated Bot API and synthetic checklist only. Nothing was posted.</p>{''.join(cards)}</main></body></html>''',encoding='utf-8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
