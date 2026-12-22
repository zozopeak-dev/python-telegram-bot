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
from shift_capacity_planner import CapacityError, Planner, build


class MockAPI(BaseRequest):
    read_timeout = None
    def __init__(self): self.replies = []
    async def initialize(self): pass
    async def shutdown(self): pass
    async def do_request(self, url, method, request_data=None, **kwargs):
        call = url.rsplit('/',1)[-1]
        if call == 'getMe':
            result = {'id':10,'is_bot':True,'first_name':'Capacity','username':'capacity_sample_bot'}
        elif call == 'sendMessage':
            values = request_data.parameters
            user, text = int(values['chat_id']), values['text']
            self.replies.append((user,text))
            result = {'message_id':len(self.replies),'date':1767528000,'chat':{'id':user,'type':'private'},'text':text}
        else:
            raise AssertionError(call)
        return 200, json.dumps({'ok':True,'result':result},ensure_ascii=False).encode()


class Trial:
    async def start(self, root):
        self.planner = Planner(root/'capacity.sqlite', {'EVE':{802,803},'DAY':{804}})
        self.api = MockAPI()
        self.app = build(self.planner,{801},{805},self.api,MockAPI())
        self.number = 0
        await self.app.initialize()
        return self

    async def send(self,user,text,private=True):
        self.number += 1
        begin = len(self.api.replies)
        chat = {'id':user,'type':'private'} if private else {'id':-42,'type':'group'}
        msg = {'chat':chat,'from':{'id':user,'first_name':'Synthetic','is_bot':False},'date':1767528000,
               'message_id':self.number,'text':text,'entities':[{'type':'bot_command','offset':0,'length':len(text.split()[0])}]}
        await self.app.process_update(Update.de_json({'update_id':self.number,'message':msg},self.app.bot))
        out = self.api.replies[begin:]
        if not out: return None
        assert len(out)==1 and out[0][0]==user
        return out[0][1]


def race(planner, workers, rev):
    gate=Barrier(len(workers))
    def once(worker):
        gate.wait(4)
        try: return planner.approve('EVE',worker,rev)
        except CapacityError as e: return str(e)
    with ThreadPoolExecutor(len(workers)) as pool:
        return list(pool.map(once,workers))


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.h=await Trial().start(Path(tmp.name));self.s=self.h.send
        self.addAsyncCleanup(self.h.app.shutdown)

    async def setup_requests(self):
        await self.s(801,'/capacity EVE 0 3')
        await self.s(802,'/request EVE 2')
        await self.s(803,'/request EVE 2')

    async def test_stale_and_current_no_room(self):
        await self.setup_requests()
        self.assertIn('Approved · 2/3',await self.s(801,'/approve EVE 802 3'))
        self.assertIn('Stale',await self.s(801,'/approve EVE 803 3'))
        self.assertIn('stays pending',await self.s(801,'/approve EVE 803 4'))
        self.assertIn('pending',await self.s(803,'/shift EVE'))

    async def test_reallocation_and_capacity_floor(self):
        await self.setup_requests();await self.s(801,'/approve EVE 802 3')
        self.assertIn('below approved',await self.s(801,'/capacity EVE 4 1'))
        self.assertIn('released · 0/3',await self.s(802,'/release EVE 4'))
        self.assertIn('Approved · 2/3',await self.s(801,'/approve EVE 803 5'))
        self.assertIn('Already approved',await self.s(803,'/request EVE 1'))

    async def test_scope_privacy_and_ignored_groups(self):
        await self.setup_requests()
        for user, command in [(804,'/request EVE 1'),(804,'/shift EVE'),(801,'/approve EVE 804 3')]:
            self.assertIn('No access',await self.s(user,command))
        for user, command, private in [(805,'/request EVE 1',True),(802,'/approve EVE 803 3',True),(899,'/shift EVE',True),(802,'/shift EVE',False)]:
            self.assertIsNone(await self.s(user,command,private))
        self.assertNotIn('803',await self.s(802,'/shift EVE'))
        self.assertNotIn('Pending',await self.s(805,'/shift EVE'))
        self.assertIn('802:2, 803:2',await self.s(801,'/shift EVE'))

    async def test_idempotence_and_release_staleness(self):
        await self.setup_requests()
        self.assertIn('unchanged · r3',await self.s(802,'/request EVE 2'))
        self.assertIn('unchanged · r3',await self.s(801,'/capacity EVE 3 3'))
        self.assertIn('Stale',await self.s(802,'/release EVE 2'))
        self.assertIn('Pending request: 1 units · r4',await self.s(802,'/request EVE 1'))
        self.assertIn('Stale',await self.s(801,'/approve EVE 802 3'))

    async def test_multiworker_concurrency(self):
        await self.setup_requests()
        out=await asyncio.to_thread(race,self.h.planner,[802,803],3)
        self.assertEqual(sum(x.startswith('Approved') for x in out),1)
        self.assertEqual(sum(x.startswith('Stale') for x in out),1)
        self.assertIn('2/3 units · r4',await self.s(805,'/shift EVE'))

    async def test_input_and_shift_isolation(self):
        self.assertIn('not set up',await self.s(802,'/request EVE 1'))
        self.assertIn('whole number',await self.s(801,'/capacity EVE 0 0'))
        self.assertIn('whole number',await self.s(801,'/capacity EVE -1 4'))
        await self.setup_requests();await self.s(801,'/capacity DAY 0 9');await self.s(804,'/request DAY 4')
        self.assertIn('Day'.upper()+' · 0/9 units · r2',await self.s(805,'/shift DAY'))
        self.assertIn('0/3 units · r3',await self.s(805,'/shift EVE'))


async def demo(folder):
    actors={801:'Coordinator',802:'Worker A',803:'Worker B',804:'Day shift worker',805:'Observer'}
    plan=[(801,'/capacity EVE 0 3'),(802,'/request EVE 2'),(803,'/request EVE 2'),(801,'/approve EVE 802 3'),
          (801,'/approve EVE 803 3'),(801,'/approve EVE 803 4'),(804,'/request EVE 1'),(802,'/release EVE 4'),
          (801,'/approve EVE 803 5'),(805,'/shift EVE')]
    with TemporaryDirectory() as d:
        trial=await Trial().start(Path(d))
        try: data=[(actors[u],cmd,await trial.send(u,cmd)) for u,cmd in plan]
        finally: await trial.app.shutdown()
    folder.mkdir(parents=True,exist_ok=True)
    (folder/'transcript.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    for label, pairs in [('reserve', data[:6]),('release',data[6:])]:
        rows=''.join('<article><b>'+escape(role)+'</b> <code>'+escape(cmd)+'</code><p>'+escape(out)+'</p></article>' for role,cmd,out in pairs)
        title='Two requests compete for three units' if label=='reserve' else 'Releasing units lets the second request proceed'
        (folder/f'{label}.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>
        *{{box-sizing:border-box}} body{{margin:0;background:#131923;color:#f4f7fd;font:17px system-ui;padding:32px 44px;width:1100px}} h1{{font-size:35px;margin:9px 0 12px}} small{{color:#9be7d7;font-weight:bold;letter-spacing:2px}} header p{{color:#bfcede;margin:0 0 20px}} article{{background:#203043;border:1px solid #4b657c;border-radius:10px;padding:9px 15px;margin:7px 0}} article b{{color:#a5e8d8}} code{{color:#ffdbab}} article p{{margin:4px 0;white-space:pre-wrap}}</style><header><small>SHIFT CAPACITY / ACTUAL OFFLINE BOT TRIAL</small><h1>{title}</h1><p>Synthetic roles; actual command handlers against a local Bot API. No Telegram messages sent.</p></header>{rows}</html>''',encoding='utf8')


if __name__=='__main__':
    if sys.argv[1:2]==['--demo']: asyncio.run(demo(Path(sys.argv[2])))
    else: unittest.main()
