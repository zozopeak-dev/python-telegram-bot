# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio,json,sys,unittest
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from telegram import Update
from telegram.request import BaseRequest
from asset_intake_desk import Desk,build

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
                item,=request_data.multipart_data.values();assert item[0]=='approved-assets.csv';doc=item[1].decode('utf8')
            to=int(p['chat_id']);text=p.get('text') or p.get('caption');self.out.append((to,text,doc))
            obj={'message_id':len(self.out)+10,'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':text} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError(cmd)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.desk=Desk(root/'intake.sqlite');self.api=API();self.n=0;self.app=build('111:OFFLINE_ONLY',self.desk,{OWNER,OTHER},{REVIEW:{'caption'},OTHER:{'audio'}},request=self.api,updates=API());await self.app.initialize();return self
    async def send(self,uid,cmd,kind='private'):
        self.n+=1;n=self.n;before=len(self.api.out)
        ob={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if kind=='private' else -900,'type':kind},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(ob,self.app.bot));new=self.api.out[before:]
        if not new:return None,None
        assert len(new)==1 and new[0][0]==uid
        return new[0][1:]
class Intake(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.h=await Run().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_wrong_extension_and_duplicate_reference(self):
        h=self.h;self.assertIn('does not match',(await h.send(OWNER,'/intake batch1 caption intro.mov 100'))[0]);self.assertIn('#1',(await h.send(OWNER,'/intake batch1 caption intro.vtt 100'))[0]);self.assertIn('already registered',(await h.send(OTHER,'/intake BATCH1 audio intro.wav 100'))[0]);self.assertIn('filename is invalid',(await h.send(OWNER,'/intake path caption ../intro.vtt 100'))[0])
    async def test_review_route_and_approved_csv(self):
        h=self.h;await h.send(OWNER,'/intake cue-a caption intro.vtt 100');await h.send(OWNER,'/intake cue-b caption alt.srt 200');await h.send(OWNER,'/intake snd-a audio mix.wav 400');self.assertNotIn('intro',(await h.send(REVIEW,'/queue caption'))[0]);self.assertIn('not in your review route',(await h.send(OTHER,'/queue caption'))[0]);self.assertIn('not available',(await h.send(REVIEW,'/claim 3'))[0]);self.assertIn('assigned reviewer',(await h.send(REVIEW,'/approve 1'))[0]);await h.send(REVIEW,'/claim 1');await h.send(REVIEW,'/approve 1');await h.send(REVIEW,'/claim 2');await h.send(REVIEW,'/reject 2 Need timing metadata');_,doc=await h.send(REVIEW,'/export caption');self.assertEqual(doc,'reference,kind,filename,declared_bytes\r\ncue-a,caption,intro.vtt,100\r\n');self.assertIn('Need timing',(await h.send(OWNER,'/mine'))[0]);self.assertNotIn('Need timing',(await h.send(OTHER,'/mine'))[0])
    async def test_private_role_and_self_claim(self):
        h=self.h;self.assertEqual(await h.send(GUEST,'/queue audio'),(None,None));self.assertEqual(await h.send(REVIEW,'/export caption','group'),(None,None));await h.send(OTHER,'/intake own-a audio clip.wav 100');self.assertIn('or is yours',(await h.send(OTHER,'/claim 1'))[0]);self.assertIn('not in your review route',(await h.send(OWNER,'/export caption'))[0])
    async def test_queue_does_not_offer_self_claim_and_metadata_is_reopenable(self):
        h=self.h;await h.send(OTHER,'/intake own-a audio clip.wav 100')
        self.assertIn('No assets',(await h.send(OTHER,'/queue audio'))[0])
        await h.send(OWNER,'/intake cue-a caption intro.vtt 100')
        self.assertIn('not available',(await h.send(REVIEW,'/view 2'))[0])
        await h.send(REVIEW,'/claim 2')
        self.assertIn('intro.vtt',(await h.send(REVIEW,'/view 2'))[0])
        self.assertIn('not available',(await h.send(OTHER,'/view 2'))[0])
        self.assertEqual(await h.send(REVIEW,'/view 2','group'),(None,None))

    async def test_concurrent_duplicate_and_claim(self):
        h=self.h;bar=Barrier(4)
        def submit(i):
            bar.wait(timeout=3)
            try:return h.desk.submit(i,'same','caption','sample.vtt','100')
            except ValueError:return None
        with ThreadPoolExecutor(4) as pool:ids=[n for n in pool.map(submit,range(10,14)) if n]
        self.assertEqual(len(ids),1);bar=Barrier(4)
        def claim(i):bar.wait(timeout=3);return bool(h.desk.claim(ids[0],i,{'caption'}))
        with ThreadPoolExecutor(4) as pool:self.assertEqual(sum(pool.map(claim,range(20,24))),1)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Run().start(Path(tmp));a=OWNER;b=REVIEW
        try:
            scenes={'intake':('Validate type and prevent duplicate intake',[(a,'/intake demo-a caption intro.mov 1830'),(a,'/intake demo-a caption intro.vtt 1830'),(a,'/intake DEMO-A caption alt.srt 2100')]),'review':('Review only the assigned asset type',[(OTHER,'/claim 1'),(b,'/queue caption'),(b,'/claim 1'),(b,'/approve 1')]),'export':('Export approved metadata only',[(a,'/intake demo-b caption second.srt 1500'),(b,'/export caption')])}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,cmd in calls:
                    text,doc=await h.send(actor,cmd);extra=f'<b>Approved CSV</b><pre>{escape(doc)}</pre>' if doc else '';label={a:'Submitter',b:'Caption reviewer',OTHER:'Audio reviewer'}[actor]
                    cards.append(f'<article><b>{label}</b><pre>{escape(cmd)}</pre><b>Bot response</b><pre>{escape(text)}</pre>{extra}</article>')
                (folder/f'{key}.html').write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>*{{box-sizing:border-box}}body{{margin:0;background:#111e32;color:#eff6ff;font:16px/1.46 system-ui}}main{{max-width:960px;margin:auto;padding:1.6rem 1rem}}h1{{font-size:clamp(2rem,5vw,3rem);line-height:1.14;margin:.35rem 0}}p{{color:#c8d9ec}}b{{color:#adf0df}}article{{background:#1b314d;border:1px solid #466585;border-radius:.6rem;padding:.55rem .8rem;margin:.6rem 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;margin:.25rem 0 .45rem;padding:.4rem .55rem;background:#12243b;border-radius:.3rem;font:.94rem/1.48 ui-monospace,monospace}}</style></head><body><main><b>Telegram Asset Intake Desk · Actual local run</b><h1>{title}</h1><p>Python Telegram Bot handlers with a simulated Bot API and invented metadata. No file transfers or live posting.</p>{''.join(cards)}</main></body></html>''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
