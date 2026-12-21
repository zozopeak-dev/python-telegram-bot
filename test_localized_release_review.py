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
from localized_release_review import Desk,build

AUTHOR,LEAD,AR,AR_BACKUP,FR,FR_BACKUP,GUEST=601,602,603,604,605,606,607
ROUTES={'ar':(AR,AR_BACKUP),'fr':(FR,FR_BACKUP)}

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self): pass
    async def shutdown(self): pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        cmd=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if cmd=='getMe':obj={'id':99,'is_bot':True,'first_name':'Locale Review','username':'locale_review_demo_bot'}
        elif cmd in ('sendMessage','sendDocument'):
            doc=None
            if cmd=='sendDocument':
                item,=request_data.multipart_data.values();assert item[0]=='locale-signoff.csv';doc=item[1].decode()
            to=int(p['chat_id']);text=p.get('text') or p.get('caption');self.out.append((to,text,doc))
            obj={'message_id':len(self.out)+10,'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':text} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError(cmd)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.d=Desk(root/'matrix.sqlite',ROUTES);self.api=API();self.n=0
        self.app=build('111:OFFLINE_ONLY',self.d,{AUTHOR},{LEAD},request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,cmd,kind='private'):
        self.n+=1;n=self.n;before=len(self.api.out)
        ob={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if kind=='private' else -900,'type':kind},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(ob,self.app.bot));new=self.api.out[before:]
        if not new:return None,None
        assert len(new)==1 and new[0][0]==uid
        return new[0][1:]
    async def seed(self):
        await self.send(AUTHOR,'/release spring-demo ar fr')
        await self.send(AUTHOR,'/copy 1 ar || اطلّع على معاينة الإصدار.')
        await self.send(AUTHOR,'/copy 1 fr || Consultez la version de démonstration.')

class LocaleReview(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.h=await Run().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_scope_and_backup_handoff(self):
        h=self.h;await h.seed()
        self.assertIn('not available',(await h.send(FR,'/view 1 ar'))[0]);self.assertIn('not available',(await h.send(AR_BACKUP,'/view 1 ar'))[0]);
        self.assertNotIn('fr ·',(await h.send(AR,'/matrix 1'))[0]);self.assertIn('Lead role',(await h.send(AR,'/handoff 1 ar'))[0]);
        await h.send(LEAD,'/handoff 1 ar');self.assertIn('not available',(await h.send(AR,'/view 1 ar'))[0]);
        self.assertIn('اطلّع',(await h.send(AR_BACKUP,'/view 1 ar'))[0]);self.assertIn('current independent reviewer',(await h.send(AR,'/review 1 ar 1 approve'))[0]);
        self.assertIn('approved',(await h.send(AR_BACKUP,'/review 1 ar 1 approve'))[0]);
        self.assertEqual(await h.send(LEAD,'/matrix 1','group'),(None,None));self.assertEqual(await h.send(GUEST,'/matrix 1'),(None,None));
    async def test_scoped_rejection_and_per_locale_revision(self):
        h=self.h;await h.seed();await h.send(FR,'/review 1 fr 1 approve');
        self.assertIn('1 to 220',(await h.send(AR,'/review 1 ar 1 reject'))[0]);
        self.assertIn('changes requested',(await h.send(AR,'/review 1 ar 1 reject || Use a clearer action.'))[0]);
        self.assertIn('clearer action',(await h.send(AUTHOR,'/view 1 ar'))[0]);
        await h.send(AUTHOR,'/copy 1 ar || شاهد معاينة الإصدار.');self.assertIn('Stale revision',(await h.send(AR,'/review 1 ar 1 approve'))[0]);
        summary=(await h.send(LEAD,'/matrix 1'))[0];self.assertIn('fr · r1 · approved',summary);self.assertIn('ar · r2 · pending review',summary);
    async def test_freeze_redacted_matrix_and_immutable_copy(self):
        h=self.h;await h.seed();self.assertIn('Freeze',(await h.send(LEAD,'/export 1'))[0]);
        self.assertIn('approvals missing for ar, fr',(await h.send(LEAD,'/freeze 1 2'))[0]);await h.send(AR,'/review 1 ar 1 approve');await h.send(FR,'/review 1 fr 1 approve');
        await h.send(AUTHOR,'/copy 1 ar || شاهد معاينة الإصدار.');await h.send(AR,'/review 1 ar 2 approve');
        self.assertIn('version changed',(await h.send(LEAD,'/freeze 1 2'))[0]);self.assertIn('frozen',(await h.send(LEAD,'/freeze 1 3'))[0]);
        self.assertIn('frozen',(await h.send(AUTHOR,'/copy 1 fr || Une autre version.'))[0]);self.assertIn('Lead role',(await h.send(AUTHOR,'/export 1'))[0]);
        self.assertEqual((await h.send(LEAD,'/export 1'))[1],'release_id,matrix_version,locale,approved_revision\r\n1,3,ar,2\r\n1,3,fr,1\r\n');
    async def test_revision_race_can_never_freeze_stale_content(self):
        h=self.h;await h.seed();await h.send(AR,'/review 1 ar 1 approve');await h.send(FR,'/review 1 fr 1 approve');race=Barrier(2)
        def act(which):
            race.wait(timeout=3)
            try:
                if which=='freeze':h.d.freeze(1,2)
                else:h.d.submit(1,'ar',AUTHOR,'نسخة أخرى')
                return which
            except ValueError:return None
        with ThreadPoolExecutor(2) as p:out=list(p.map(act,('freeze','copy')))
        self.assertEqual(sum(bool(x) for x in out),1)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Run().start(Path(tmp))
        try:
            await h.seed()
            scenes={
              'coverage':('Handoff grants only the Arabic lane',[(FR,'/view 1 ar'),(LEAD,'/handoff 1 ar'),(AR,'/review 1 ar 1 approve'),(AR_BACKUP,'/view 1 ar')]),
              'revision':('Revised Arabic copy needs a fresh decision',[(FR,'/review 1 fr 1 approve'),(AR_BACKUP,'/review 1 ar 1 reject || Use a clearer action.'),(AUTHOR,'/copy 1 ar || شاهد معاينة الإصدار.'),(AR_BACKUP,'/review 1 ar 1 approve'),(LEAD,'/matrix 1')]),
              'freeze':('Freeze only the approved release matrix',[(LEAD,'/freeze 1 3'),(AR_BACKUP,'/review 1 ar 2 approve'),(LEAD,'/freeze 1 3'),(LEAD,'/export 1')])}
            labels={AUTHOR:'Author',LEAD:'Release lead',AR:'Arabic primary',AR_BACKUP:'Arabic backup',FR:'French primary'}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,cmd in calls:
                    text,doc=await h.send(actor,cmd)
                    extra=f'<b>Redacted approval CSV</b><pre>{escape(doc)}</pre>' if doc else ''
                    cards.append(f'<article><b>{labels[actor]}</b><pre>{escape(cmd)}</pre><b>Bot response</b><pre>{escape(text)}</pre>{extra}</article>')
                (folder/(key+'.html')).write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>body{{margin:0;background:#101b2d;color:#edf5ff;font:16px/1.4 system-ui}}main{{max-width:930px;margin:auto;padding:26px 18px}}h1{{font-size:clamp(28px,5vw,44px);margin:.3rem 0 .6rem}}p{{color:#c8d9ec}}b{{color:#a9eadc}}article{{background:#1b314d;border:1px solid #466585;border-radius:10px;padding:8px 14px;margin:10px 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:plaintext;margin:3px 0 6px;padding:5px 9px;background:#12243b;border-radius:4px;font:15px/1.4 monospace}}</style></head><body><main><b>LOCALIZED RELEASE REVIEW / ACTUAL LOCAL TRIAL</b><h1>{title}</h1><p>Real Telegram handlers, simulated Bot API and synthetic Arabic/French release copy.</p>{''.join(cards)}</main></body></html>''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
