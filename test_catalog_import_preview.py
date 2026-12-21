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
from catalog_import_preview import Preview,audit,build

OWNER,REVIEWER,OTHER,GUEST=801,802,803,804
CATALOG={'A-100':('Amber lamp',3),'A-200':('Blue lamp',4)}

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self): pass
    async def shutdown(self): pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        cmd=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if cmd=='getMe':obj={'id':99,'is_bot':True,'first_name':'Catalog Preview','username':'catalog_preview_demo_bot'}
        elif cmd in ('sendMessage','sendDocument'):
            doc=None
            if cmd=='sendDocument':
                item,=request_data.multipart_data.values();assert item[0]=='catalog-preview.csv';doc=item[1].decode()
            to=int(p['chat_id']);text=p.get('text') or p.get('caption');self.out.append((to,text,doc))
            obj={'message_id':len(self.out)+10,'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':text} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError(cmd)
        return 200,json.dumps({'ok':True,'result':obj}).encode()

class Run:
    async def start(self,root):
        self.d=Preview(root/'catalog.sqlite',CATALOG);self.api=API();self.n=0
        self.app=build('111:OFFLINE_ONLY',self.d,{OWNER},{REVIEWER,OTHER},request=self.api,updates=API())
        await self.app.initialize();return self
    async def send(self,uid,cmd,kind='private'):
        self.n+=1;n=self.n;before=len(self.api.out)
        ob={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':uid,'first_name':'Synthetic','is_bot':False},'chat':{'id':uid if kind=='private' else -900,'type':kind},'text':cmd,'entities':[{'type':'bot_command','offset':0,'length':len(cmd.split()[0])}]}}
        await self.app.process_update(Update.de_json(ob,self.app.bot));new=self.api.out[before:]
        if not new:return None,None
        assert len(new)==1 and new[0][0]==uid
        return new[0][1:]
    async def seed(self):
        await self.send(OWNER,f'/batch stock-sample {REVIEWER}')

BAD='sku,title,stock\nA-100,Amber lamp,3\na-100,Amber lamp,3\nA-200,Blue lamp,10\nA-200,Blue lamp,11'
GOOD='sku,title,stock\nA-100,Amber lamp,3\nA-200,Blue lamp,9\nA-300,Oak table,2'
NEW=GOOD.replace('Oak table,2','Oak table,5')

class Catalog(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.h=await Run().start(Path(t.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def upload(self,s):return await self.h.send(OWNER,'/uploadcsv 1\n'+s)
    async def test_conflicts_and_duplicates_block_approval(self):
        h=self.h;await h.seed();await self.upload(BAD)
        text=(await h.send(REVIEWER,'/preview 1'))[0]
        self.assertIn('duplicate SKU with identical values (A-100)',text)
        self.assertIn('conflicting values for the same SKU (A-200)',text)
        self.assertIn('validation issues',(await h.send(REVIEWER,'/approve 1 1'))[0])
    async def test_approval_is_revision_bound_and_export_skips_noops(self):
        h=self.h;await h.seed();await self.upload(GOOD);await h.send(REVIEWER,'/approve 1 1')
        self.assertIn('unchanged',(await self.upload(GOOD))[0]);await self.upload(NEW)
        self.assertIn('Stale revision',(await h.send(REVIEWER,'/approve 1 1'))[0])
        self.assertIn('approved current',(await h.send(REVIEWER,'/export 1 1'))[0]);await h.send(REVIEWER,'/approve 1 2')
        self.assertEqual((await h.send(REVIEWER,'/export 1 2'))[1],'operation,sku,title,stock\r\nupdate,A-200,Blue lamp,9\r\nadd,A-300,Oak table,5\r\n')
        self.assertEqual(h.d.catalog,CATALOG)
    async def test_only_assigned_reviewer_and_private_chat(self):
        h=self.h;await h.seed();await self.upload(GOOD)
        self.assertIn('not available',(await h.send(OTHER,'/preview 1'))[0]);self.assertIn('assigned reviewer',(await h.send(OWNER,'/approve 1 1'))[0])
        self.assertEqual(await h.send(REVIEWER,'/preview 1','group'),(None,None))
        self.assertEqual(await h.send(GUEST,'/preview 1'),(None,None))
    async def test_reject_invalid_out_of_bounds_and_spreadsheet_cells(self):
        data=audit('sku,title,stock\nA-100,=formula,2\nA-200,Valid,-1\nA-300,Valid,0',CATALOG)
        self.assertEqual(len(data['issues']),2);self.assertEqual(data['rows'][0]['stock'],0)
        with self.assertRaises(ValueError):audit('sku,title,stock\nA-100,"unclosed,2',CATALOG)
        h=self.h;await h.seed();await self.upload('sku,title,stock\n'+'\n'.join(f'ITEM-{i},Sample,1' for i in range(13)))
        self.assertIn('split this batch',(await h.send(REVIEWER,'/preview 1'))[0]);self.assertIn('Split into batches',(await h.send(REVIEWER,'/approve 1 1'))[0])
    async def test_preview_status_matches_whether_revision_can_be_approved(self):
        h=self.h;await h.seed()
        cases=(
            ('sku,title,stock\nA-100,Amber lamp,3', 'no changes', 'There are no catalog changes'),
            ('sku,title,stock\n'+'\n'.join(f'SPLIT-{i},Sample,3' for i in range(13)), 'split required', 'Split into batches'),
            (BAD, 'blocked', 'validation issues'),
            (GOOD, 'pending approval', 'approved. Nothing imported'),
        )
        for v,(csv,status,response) in enumerate(cases,1):
            await self.upload(csv)
            preview=(await h.send(REVIEWER,'/preview 1'))[0]
            self.assertTrue(preview.splitlines()[0].endswith(' · '+status), preview)
            self.assertIn(response,(await h.send(REVIEWER,f'/approve 1 {v}'))[0])
        self.assertTrue((await h.send(REVIEWER,'/preview 1'))[0].splitlines()[0].endswith(' · approved'))

    async def test_staging_approval_race_cannot_leave_old_export_available(self):
        h=self.h;await h.seed();await self.upload(GOOD);gate=Barrier(2)
        def act(name):
            gate.wait(timeout=3)
            try:
                if name=='approve':h.d.approve(1,REVIEWER,1)
                else:h.d.stage(1,OWNER,NEW)
                return name
            except ValueError:return None
        with ThreadPoolExecutor(2) as p:out=list(p.map(act,('approve','stage')))
        self.assertIn('stage',out)
        with self.assertRaises(ValueError):h.d.export(1,REVIEWER,1)
        with self.assertRaises(ValueError):h.d.export(1,REVIEWER,2)

async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as tmp:
        h=await Run().start(Path(tmp))
        try:
            await h.seed()
            scenes={
             'validation':('Duplicate and conflicting rows block the import preview',[(OWNER,'/uploadcsv 1\n'+BAD),(REVIEWER,'/preview 1'),(REVIEWER,'/approve 1 1')]),
             'approval':('Only the assigned reviewer can approve current rows',[(OWNER,'/uploadcsv 1\n'+GOOD),(OTHER,'/preview 1'),(REVIEWER,'/approve 1 1'),(REVIEWER,'/preview 1')]),
             'export':('Export only additions and updates',[(REVIEWER,'/approve 1 2'),(REVIEWER,'/export 1 2')])}
            labels={OWNER:'Batch owner',REVIEWER:'Assigned reviewer',OTHER:'Unassigned reviewer'}
            for key,(title,calls) in scenes.items():
                cards=[]
                for actor,cmd in calls:
                    text,doc=await h.send(actor,cmd)
                    extra=f'<b>Approved change preview CSV</b><pre>{escape(doc)}</pre>' if doc else ''
                    cards.append(f'<article><b>{labels[actor]}</b><pre>{escape(cmd)}</pre><b>Bot response</b><pre>{escape(text)}</pre>{extra}</article>')
                (folder/(key+'.html')).write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>body{{background:#101b2d;color:#edf5ff;margin:0;font:16px/1.4 system-ui}}main{{max-width:930px;margin:auto;padding:26px 18px}}h1{{font-size:clamp(28px,5vw,44px);margin:.25rem 0 .5rem}}p{{color:#c8d9ec}}b{{color:#a9eadc}}article{{background:#1b314d;border:1px solid #466585;border-radius:10px;padding:8px 14px;margin:10px 0}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;margin:3px 0 6px;padding:5px 9px;background:#12243b;border-radius:4px;font:15px/1.4 monospace}}</style><main><b>CATALOG IMPORT PREVIEW / ACTUAL LOCAL TRIAL</b><h1>{title}</h1><p>Real Telegram handlers, a simulated Bot API, and invented rows. No catalog writes.</p>{''.join(cards)}</main>''',encoding='utf8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
