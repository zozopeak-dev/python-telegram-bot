# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Telegram sample: verify a briefing's evidence, then accept its handoff."""
from contextlib import closing,contextmanager
import json
import re
import sqlite3

from telegram.ext import Application,CommandHandler,filters

CODE=re.compile(r'[A-Z][A-Z0-9-]{1,23}\Z')


class Refused(ValueError):
    pass


class Board:
    def __init__(self,path,assignments):
        self.path=path;self.assignments=dict(assignments)
        if any(not CODE.fullmatch(k) or len(set(pair))!=2 or len(pair)!=2 for k,pair in assignments.items()):
            raise ValueError('Each brief needs a distinct verifier and recipient.')
        with closing(sqlite3.connect(path)) as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS briefs (
                code TEXT PRIMARY KEY, rev INTEGER NOT NULL,payload TEXT NOT NULL,state TEXT NOT NULL,
                note TEXT, verifier INTEGER, recipient INTEGER);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,code TEXT, rev INTEGER, event TEXT);''')

    @contextmanager
    def transact(self):
        with closing(sqlite3.connect(self.path,timeout=5)) as d,d:
            d.execute('BEGIN IMMEDIATE');yield d

    @staticmethod
    def current(d,code,expected=None):
        row=d.execute('SELECT rev,payload,state,note,verifier,recipient FROM briefs WHERE code=?',(code,)).fetchone()
        if expected is not None and expected!=(row[0] if row else 0):raise Refused('Stale briefing revision.')
        return row

    def scopes(self,code):
        if code not in self.assignments:raise Refused('No access to this briefing.')
        return self.assignments[code]

    @staticmethod
    def log(d,code,rev,action):d.execute('INSERT INTO audit(code,rev,event) VALUES (?,?,?)',(code,rev,action))

    def stage(self,code,revision,payload):
        self.scopes(code)
        if not isinstance(payload,dict) or set(payload)!={'label','sources'}:
            raise Refused('Provide a label and distinct local source codes.')
        label=payload['label']; sources=payload['sources']
        if not isinstance(label,str) or not 1<=len(label.strip())<=100 or '\n' in label or '\r' in label or not isinstance(sources,list) or not 1<=len(sources)<=8 or any(not isinstance(v,str) or not CODE.fullmatch(v) for v in sources) or len(set(sources))!=len(sources):
            raise Refused('Provide a one-line label and 1–8 distinct local source codes.')
        contents=json.dumps({'label':label.strip(),'sources':sorted(sources)},ensure_ascii=False)
        with self.transact() as d:
            row=self.current(d,code,revision)
            if row and row[2]=='accepted':raise Refused('Accepted briefing is sealed; start a new briefing code.')
            if row and row[1]==contents:return f'Briefing unchanged · r{revision}.'
            rev=revision+1
            d.execute('INSERT OR REPLACE INTO briefs VALUES (?,?,?,?,NULL,NULL,NULL)',(code,rev,contents,'awaiting evidence review'))
            self.log(d,code,rev,'staged')
            return f'{code} · r{rev} · awaiting evidence review.'

    def inspect(self,code,user,author=False):
        verifier,recipient=self.scopes(code)
        if user not in (verifier,recipient) and not author:raise Refused('No access to this briefing.')
        with self.transact() as d:
            row=self.current(d,code)
            if not row:raise Refused('Briefing not staged.')
            rev,payload,state,note,*_=row
            if user==recipient and not author and state not in ('verified','accepted'):
                return f'{code} · r{rev} · waiting for evidence verification.'
            data=json.loads(payload)
            return f'{code} · r{rev} · {state}\n{data["label"]}\nSource codes: '+', '.join(data['sources'])+(f'\nReturn reason: {note}' if note else '')

    def verify(self,code,user,revision,confirmed):
        verifier,_=self.scopes(code)
        if user!=verifier:raise Refused('Only the assigned evidence verifier can do that.')
        if not confirmed or any(not isinstance(x,str) or not CODE.fullmatch(x) for x in confirmed):raise Refused('List the checked source codes.')
        with self.transact() as d:
            row=self.current(d,code,revision)
            if not row or row[2]!='awaiting evidence review':raise Refused('This revision is not awaiting evidence review.')
            if sorted(confirmed)!=json.loads(row[1])['sources']:raise Refused('Confirmed codes must match every staged source exactly.')
            d.execute("UPDATE briefs SET state='verified',verifier=? WHERE code=?",(user,code));self.log(d,code,revision,'verified')
            return f'{code} · r{revision} · verified; recipient can accept.'

    def return_brief(self,code,user,revision,reason):
        verifier,_=self.scopes(code)
        if user!=verifier:raise Refused('Only the assigned evidence verifier can do that.')
        if reason not in {'source-missing','source-stale','needs-clarity'}:raise Refused('Unknown evidence return reason.')
        with self.transact() as d:
            row=self.current(d,code,revision)
            if not row or row[2]!='awaiting evidence review':raise Refused('This revision is not awaiting evidence review.')
            d.execute("UPDATE briefs SET state='returned',note=? WHERE code=?",(reason,code));self.log(d,code,revision,'returned')
            return f'{code} · r{revision} · returned ({reason}).'

    def take(self,code,user,revision):
        verifier,recipient=self.scopes(code)
        if user!=recipient:raise Refused('Only the assigned handoff recipient can accept.')
        with self.transact() as d:
            row=self.current(d,code,revision)
            if row and row[2]=='accepted' and row[5]==user:return f'Already accepted · {code} r{revision}.'
            if not row or row[2]!='verified' or row[4]!=verifier:raise Refused('The exact revision needs separate evidence verification.')
            d.execute("UPDATE briefs SET state='accepted',recipient=? WHERE code=?",(user,code));self.log(d,code,revision,'accepted')
            return f'Accepted · {code} r{revision} · sealed.'

    def totals(self):
        with self.transact() as d:
            states=dict(d.execute('SELECT state,COUNT(*) FROM briefs GROUP BY state'))
        return 'Briefing overview\n'+'\n'.join(f'{key.title()}: {states.get(key,0)}' for key in ('awaiting evidence review','returned','verified','accepted'))


def decode(raw):
    def unique(items):
        d={}
        for key,val in items:
            if key in d:raise ValueError('duplicate key')
            d[key]=val
        return d
    return json.loads(raw,object_pairs_hook=unique)


def build(board,authors,observers,api,update_api):
    assigned={x for pair in board.assignments.values() for x in pair}
    if authors & observers or assigned & (authors | observers):
        raise ValueError('Author and observer roles must be separate from assigned reviewers.')
    app=Application.builder().token('123456:offline-briefing-example').request(api).get_updates_request(update_api).build()
    async def route(update,context):
        u=update.effective_user.id
        if u not in assigned|authors|observers:return
        cmd=update.effective_message.text.split(maxsplit=1)[0].split('@')[0][1:].casefold()
        args=context.args
        if (cmd=='stage' and u not in authors) or (cmd=='totals' and u not in observers) or (cmd in {'verify','return','take'} and u not in assigned) or (cmd=='brief' and u not in assigned|authors):return
        try:
            if cmd=='totals':
                if args:raise Refused('Use /totals without arguments.')
                msg=board.totals()
            elif cmd=='brief':
                if len(args)!=1:raise Refused('Use /brief CODE.')
                msg=board.inspect(args[0].upper(),u,u in authors)
            else:
                expected={'stage':(3,9999),'verify':(3,10),'return':(3,3),'take':(2,2)}[cmd]
                if not expected[0]<=len(args)<=expected[1] or not re.fullmatch(r'[0-9]{1,9}',args[1]):raise Refused('Provide a code, exact revision and the command details.')
                code,rev=args[0].upper(),int(args[1])
                if cmd=='stage':
                    raw=update.effective_message.text.split(maxsplit=3)[3]
                    try:payload=decode(raw)
                    except ValueError:raise Refused('Use one JSON object with no repeated keys.') from None
                    msg=board.stage(code,rev,payload)
                elif cmd=='verify':msg=board.verify(code,u,rev,args[2:])
                elif cmd=='return':msg=board.return_brief(code,u,rev,args[2])
                else:msg=board.take(code,u,rev)
        except Refused as e:msg=f'Cannot apply: {e}'
        await update.effective_message.reply_text(msg)
    app.add_handler(CommandHandler(['stage','brief','verify','return','take','totals'],route,filters=filters.ChatType.PRIVATE))
    return app
