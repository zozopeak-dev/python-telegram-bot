# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio,csv,json,sys
from html import escape
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from telegram import Update
from telegram.request import BaseRequest
from localization_review_desk import Desk,build,check,placeholders

AUTHOR=301; OTHER=302; REVIEW=303; SECOND=304; OUTSIDE=305
DRAFT='/submit welcome en AR || Welcome {name}. Open {link}. || مرحبًا {name}.'
FIXED='/revise 1 || مرحبًا {name}. افتح {link}.'
NOTE='/decision 1 1 revise || Restore the link placeholder and check the Arabic verb.'

class API(BaseRequest):
    read_timeout=None
    def __init__(self):self.out=[]
    async def initialize(self):pass
    async def shutdown(self):pass
    async def do_request(self,url,method,request_data=None,**kwargs):
        op=url.rsplit('/',1)[-1];p=request_data.parameters if request_data else {}
        if op=='getMe':data={'id':998,'is_bot':True,'first_name':'Localization Desk','username':'l10n_test_bot'}
        elif op in ('sendMessage','sendDocument'):
            doc=None
            if op=='sendDocument':
                item,=request_data.multipart_data.values();assert item[0]=='localization-status.csv';doc=item[1].decode('utf-8')
            to=int(p['chat_id']);message=p.get('text') or p.get('caption');self.out.append((to,message,doc))
            data={'message_id':100+len(self.out),'date':1700000000,'chat':{'id':to,'type':'private'},**({'text':message} if doc is None else {'document':{'file_id':'fake','file_unique_id':'fake'}})}
        else:raise AssertionError('Unexpected bot operation '+op)
        return 200,json.dumps({'ok':True,'result':data},ensure_ascii=False).encode()


class Harness:
    async def start(self,folder):
        self.db=folder/'localization.sqlite';self.desk=Desk(self.db);self.api=API();self.seq=0
        self.app=build('111:OFFLINE_TEST_ONLY',self.desk,{AUTHOR,OTHER},{AUTHOR,REVIEW,SECOND},request=self.api,updates=API());await self.app.initialize();return self
    async def send(self,id,command,kind='private'):
        self.seq+=1;n=self.seq;before=len(self.api.out)
        data={'update_id':n,'message':{'message_id':n,'date':1700000000,'from':{'id':id,'first_name':'Synthetic','is_bot':False},'chat':{'id':id if kind=='private' else -999,'type':kind},'text':command,'entities':[{'type':'bot_command','offset':0,'length':len(command.split()[0])}]}}
        await self.app.process_update(Update.de_json(data,self.app.bot));result=self.api.out[before:]
        if not result:return None,None
        assert len(result)==1 and result[0][0]==id
        return result[0][1:]

class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);self.h=await Harness().start(Path(tmp.name));self.addAsyncCleanup(self.h.app.shutdown)
    async def test_draft_claim_placeholder_check_revision_and_approval(self):
        h=self.h;self.assertIn('Missing: link',(await h.send(AUTHOR,DRAFT))[0]);self.assertIn('Claimed',(await h.send(REVIEW,'/claim 1'))[0]);self.assertIn('مرحبًا',(await h.send(REVIEW,'/view 1'))[0]);self.assertIn('Fix placeholders',(await h.send(REVIEW,'/decision 1 1 approve'))[0]);self.assertIn('changes requested',(await h.send(REVIEW,NOTE))[0]);self.assertIn('Arabic verb',(await h.send(AUTHOR,'/view 1'))[0]);self.assertIn('revision 2',(await h.send(AUTHOR,FIXED))[0]);self.assertIn('No current',(await h.send(REVIEW,'/decision 1 1 approve'))[0]);self.assertIn('approved',(await h.send(REVIEW,'/decision 1 2 approve'))[0]);self.assertIn('approved',(await h.send(AUTHOR,'/mine'))[0]);self.assertEqual(Desk(h.db).details(1,AUTHOR)['rev'],2)
    async def test_private_scopes_self_review_and_claim_conflict(self):
        h=self.h;self.assertEqual(await h.send(OUTSIDE,'/help'),(None,None));self.assertEqual(await h.send(AUTHOR,DRAFT,'group'),(None,None));await h.send(AUTHOR,DRAFT)
        self.assertIn('or yours',(await h.send(AUTHOR,'/claim 1'))[0]);self.assertIn('not available',(await h.send(SECOND,'/view 1'))[0]);await h.send(REVIEW,'/claim 1')
        self.assertIn('already claimed',(await h.send(SECOND,'/claim 1'))[0]);self.assertIn('not available',(await h.send(OTHER,'/view 1'))[0]);self.assertIn('No current',(await h.send(SECOND,'/decision 1 1 approve'))[0]);self.assertEqual(await h.send(REVIEW,'/statuscsv','group'),(None,None))
    async def test_export_is_redacted_and_keeps_operational_state(self):
        h=self.h;await h.send(AUTHOR,DRAFT);await h.send(REVIEW,'/claim 1');await h.send(REVIEW,NOTE);_,doc=await h.send(REVIEW,'/statuscsv')
        self.assertEqual(list(csv.DictReader(StringIO(doc))),[{'draft_id':'1','source_locale':'en','target_locale':'ar','state':'changes','revision':'1','placeholder_check':'review'}])
        self.assertTrue(all(x not in doc for x in ('welcome','{name}','مرحبًا','Arabic verb',str(AUTHOR),str(REVIEW))));txt,file=await h.send(OTHER,'/statuscsv');self.assertIn('not available for your role',txt);self.assertIsNone(file)
    async def test_duplicate_and_wrong_revision_do_not_create_new_records(self):
        h=self.h;await h.send(AUTHOR,DRAFT);self.assertIn('already submitted',(await h.send(AUTHOR,DRAFT))[0]);self.assertIn('#2',(await h.send(OTHER,DRAFT))[0]);await h.send(REVIEW,'/claim 1');self.assertIn('No draft',(await h.send(AUTHOR,FIXED))[0]);await h.send(REVIEW,NOTE);self.assertIn('No draft',(await h.send(OTHER,FIXED))[0]);self.assertEqual(h.desk.details(1,AUTHOR)['rev'],1)
    async def test_placeholders_escaped_braces_and_multiplicity(self):
        self.assertEqual(check('A {{literal}} {token} {token}','{token}'),'Missing: token');self.assertEqual(check('{link}','{{link}} {link}'),'');self.assertIn('Invalid',check('{link}','{link!r}'))
        with self.assertRaises(ValueError):placeholders('{name[0]}')
        self.assertIn('different source',(await self.h.send(AUTHOR,'/submit sample ar AR || a || b'))[0])


async def demo(folder):
    folder.mkdir(parents=True,exist_ok=True);label={AUTHOR:'Author',REVIEW:'Assigned reviewer',SECOND:'Second reviewer'}
    with TemporaryDirectory() as tmp:
        h=await Harness().start(Path(tmp))
        try:
            scenes=[('review','A draft with a missing placeholder',[(AUTHOR,DRAFT),(REVIEW,'/claim 1'),(REVIEW,'/decision 1 1 approve'),(REVIEW,NOTE)]),
                    ('revision','Recheck a corrected Arabic revision',[(AUTHOR,'/view 1'),(AUTHOR,FIXED),(REVIEW,'/decision 1 1 approve'),(REVIEW,'/decision 1 2 approve')]),
                    ('export','Export progress without draft text',[(SECOND,'/view 1'),(REVIEW,'/statuscsv')])]
            for key,title,ops in scenes:
                blocks=[]
                for who,cmd in ops:
                    out,doc=await h.send(who,cmd)
                    extra=f'<h3>Redacted CSV</h3><pre>{escape(doc)}</pre>' if doc else ''
                    blocks.append(f'<article><b>{label[who]}</b><pre>{escape(cmd)}</pre><b>Bot output</b><pre>{escape(out)}</pre>{extra}</article>')
                (folder/f'{key}.html').write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#111c30;color:#eff5ff;font:16px/1.5 system-ui}}main{{max-width:1000px;margin:auto;padding:1.6rem 1rem}}h1{{font-size:clamp(2rem,5vw,3rem);line-height:1.12;margin:.3rem 0}}p{{color:#c9d8ed}}b,.tag{{color:#a7efdf}}article{{background:#1a3049;border:1px solid #416581;padding:.6rem .85rem;border-radius:.64rem;margin:.55rem 0}}pre{{color:#edf6ff;background:#11243b;border-radius:.36rem;padding:.4rem .6rem;white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:plaintext;font:.94rem/1.48 ui-monospace,monospace;margin:.28rem 0 .5rem}}h3{{font-size:1rem;margin:.4rem 0}}
</style></head><body><main><div class="tag">Python Telegram Bot extension · Actual mocked run</div><h1>{title}</h1><p>Private simulated Telegram updates. Synthetic content only; nothing posted.</p>{''.join(blocks)}</main></body></html>''',encoding='utf-8')
        finally:await h.app.shutdown()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--demo':asyncio.run(demo(Path(sys.argv[2])))
    else:unittest.main()
