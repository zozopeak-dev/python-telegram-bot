# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import csv
from datetime import date
from html import escape
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from telegram import Update
from telegram.request import BaseRequest
from daily_brief_desk import Desk,build,queue

OWNER=701; GUEST=702; EDITOR=703; DAY='2026-12-20'; TOKEN='111:OFFLINE_ONLY'
HEADERS=['item_id','status','priority','due','public_summary','private_notes','owner_email']
SAMPLES=[['A-11','working','medium','2026-12-19','Check the opening timestamps','Internal concern only','example@example.test'],
 ['B-02','blocked','high','2026-12-20','Waiting for the final audio export','Private note','person@example.test'],
 ['A-13','open','low','2026-12-20','راجع ترجمة المقطع الافتتاحي.','Private reviewer','private@example.test'],
 ['C-04','open','medium','2026-12-22','Prepare captions for the next clip','',''],
 ['D-01','done','low','2026-12-19','Do not include completed item details','','']]


def fixture(path,rows=SAMPLES,header=HEADERS):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(header);w.writerows(rows)
    return path


class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        op=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if op=='getMe':data={'id':999,'is_bot':True,'first_name':'Brief Desk','username':'brief_test_bot'}
        elif op in {'sendMessage','sendDocument'}:
            upload=None; name=None
            if op=='sendDocument':
                item,=request_data.multipart_data.values();name=item[0];upload=item[1].decode('utf-8')
            target=int(p['chat_id']);text=p.get('text') or p.get('caption');self.out.append((target,text,name,upload))
            data={'message_id':100+len(self.out),'date':1700000000,'chat':{'id':target,'type':'private'},**({'text':text} if upload is None else {'document':{'file_id':'fake','file_unique_id':'fake','file_name':name}})}
        else:raise AssertionError(f'Unexpected Telegram API operation: {op}')
        return 200,json.dumps({'ok':True,'result':data},ensure_ascii=False).encode()


class Harness:
    async def start(self,folder):
        self.src=fixture(folder/'desk.csv');self.other=fixture(folder/'archive.csv',[])
        self.db=folder/'revisions.sqlite';self.desk=Desk(self.db,{'studio':self.src,'archive':self.other});self.api=API();self.seq=0
        self.app=build(TOKEN,self.desk,{OWNER,EDITOR},request=self.api,updates=API());await self.app.initialize();return self
    async def send(self,user,cmd,kind='private'):
        self.seq+=1;n=self.seq;before=len(self.api.out)
        raw={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':user,'first_name':'Synthetic','is_bot':False},
             'chat':{'id':user if kind=='private' else -990,'type':kind},'text':cmd,
             'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(raw,self.app.bot));got=self.api.out[before:]
        if not got:return None
        assert len(got)==1 and got[0][0]==user
        return got[0][1:]


class Brief(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.h=await Harness().start(self.root);self.addAsyncCleanup(self.h.app.shutdown)
    async def test_preview_review_and_exact_utf8_export(self):
        preview,_,_=await self.h.send(OWNER,f'/preview studio {DAY}');self.assertIn('PREVIEW #1',preview)
        self.assertIn('4 open · 1 completed',preview);self.assertIn('راجع ترجمة المقطع الافتتاحي.',preview)
        self.assertLess(preview.index('B-02'),preview.index('A-11'));self.assertLess(preview.index('A-11'),preview.index('A-13'))
        self.assertNotIn('Private',preview);self.assertNotIn('@example.test',preview);self.assertNotIn('D-01',preview)
        self.assertIn('Export blocked',(await self.h.send(OWNER,'/export 1'))[0]);self.assertIn('Approved',(await self.h.send(EDITOR,'/approve 1'))[0]);text,name,body=await self.h.send(OWNER,'/export 1')
        self.assertEqual(name,'daily-brief-1.txt');self.assertIn('Private export only',text);self.assertEqual(body,preview.split('\n\n',1)[1].split('\nReview this snapshot,',1)[0]);self.assertEqual(Desk(self.h.db,{'studio':self.h.src}).export(1),body)
    async def test_roles_groups_and_private_destination(self):
        self.assertIsNone(await self.h.send(GUEST,'/queues'));self.assertIsNone(await self.h.send(OWNER,'/queues','group'))
        await self.h.send(OWNER,f'/preview studio {DAY}');self.assertIsNone(await self.h.send(GUEST,'/approve 1'));self.assertIsNone(await self.h.send(OWNER,'/approve 1','group'));self.assertIsNone(await self.h.send(GUEST,'/export 1'));self.assertIn('blocked',(await self.h.send(OWNER,'/export 1'))[0])
    async def test_a_new_preview_supersedes_old_only_for_that_queue(self):
        await self.h.send(OWNER,f'/preview studio {DAY}');await self.h.send(OWNER,'/approve 1')
        await self.h.send(OWNER,f'/preview archive {DAY}');self.assertIn('No open items.',self.h.desk.stage('archive',date.fromisoformat(DAY))[1]);self.assertIsNotNone(self.h.desk.export(1))
        revised=[r.copy() for r in SAMPLES];revised[0][4]='Updated public summary';fixture(self.h.src,revised)
        self.assertNotIn('Updated',self.h.desk.export(1));self.assertIn('PREVIEW #4',(await self.h.send(OWNER,f'/preview studio {DAY}'))[0])
        self.assertIn('superseded',(await self.h.send(OWNER,'/approve 1'))[0]);self.assertIsNone(self.h.desk.export(1));self.assertIsNone(self.h.desk.export(4))
        await self.h.send(OWNER,'/approve 4');self.assertIn('Updated',self.h.desk.export(4))
    async def test_bad_inputs_and_paths_do_not_create_revisions(self):
        self.assertIn('Unknown queue',(await self.h.send(OWNER,f'/preview ../archive {DAY}'))[0]);self.assertIn('valid calendar',(await self.h.send(OWNER,'/preview studio 2026-02-29'))[0]);fixture(self.h.src,[SAMPLES[0],SAMPLES[0]])
        self.assertIn('repeated',(await self.h.send(OWNER,f'/preview studio {DAY}'))[0]);self.assertIsNone(self.h.desk.export(1));fixture(self.h.src,SAMPLES)
        self.assertIn('#1',(await self.h.send(OWNER,f'/preview studio {DAY}'))[0]);self.assertIn('REVISION',(await self.h.send(OWNER,'/approve 999999999999999999999999'))[0])
    async def test_limits_and_never_copies_private_columns(self):
        records=[[f'open-{n}','open','low','','Short status',f'secret {n}','mail@example.test'] for n in range(17)]
        fixture(self.h.src,records);_,text=self.h.desk.stage('studio',date.fromisoformat(DAY));self.assertLess(len(text.encode('utf-16-le'))//2,4096)
        self.assertEqual(text.count('•'),10);self.assertIn('7 additional open items',text);self.assertNotIn('secret',text)
        records[-1][4]='line one\nline two';fixture(self.h.src,records)
        with self.assertRaisesRegex(ValueError,'one line'):queue(self.h.src)


async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Harness().start(Path(tmp))
        try:
            scenarios=[('preview','Preview and approval gate',[(OWNER,f'/preview studio {DAY}'),(OWNER,'/export 1')]),
                       ('export','Manual approval and exact export',[(EDITOR,'/approve 1'),(OWNER,'/export 1')]),
                       ('refresh','A fresh preview invalidates the old approval',[(OWNER,f'/preview studio {DAY}'),(OWNER,'/export 1')])]
            for file,title,calls in scenarios:
                blocks=[]
                for user,cmd in calls:
                    text,name,body=await h.send(user,cmd)
                    doc=f'<h3>Private file · {escape(name)}</h3><pre>{escape(body)}</pre>' if body else ''
                    blocks.append('<article><strong>'+('Reviewer A' if user==OWNER else 'Reviewer B')+f'</strong><p class="cmd">{escape(cmd)}</p><strong>Bot output</strong><pre>{escape(text)}</pre>{doc}</article>')
                (folder/f'{file}.html').write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#111d30;color:#f5f8ff;font:16px/1.46 system-ui}}main{{max-width:950px;margin:auto;padding:1.5rem 1rem}}h1{{line-height:1.1;font-size:clamp(2rem,5vw,3.2rem);margin:.22rem 0}}p{{margin:.35rem 0;color:#cbd9ec}}.eyebrow,strong{{color:#aaeede}}article{{background:#1d304a;border:1px solid #496783;border-radius:.65rem;margin:.7rem 0;padding:.65rem .85rem}}pre,.cmd{{color:#e8f1fa;background:#13233b;padding:.45rem .6rem;border-radius:.35rem;white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:plaintext;font: .93rem/1.42 ui-monospace,monospace;margin:.3rem 0}}h3{{font-size:.93rem;margin:.55rem 0 .3rem}}
</style></head><body><main><div class="eyebrow">Telegram Daily Brief Desk · Actual local test</div><h1>{title}</h1><p>Python Telegram Bot handlers with a simulated Bot API and synthetic local queues. Nothing was posted.</p>{''.join(blocks)}</main></body></html>''',encoding='utf-8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
