# SPDX-License-Identifier: GPL-3.0-or-later
"""An offline Telegram release board with exact-revision dependency sign-off."""
from contextlib import contextmanager
import json
import re
import sqlite3

from telegram.ext import Application,CommandHandler

CODE=re.compile(r'[A-Z][A-Z0-9_-]{0,15}\Z',re.ASCII)


class Board:
    def __init__(self,path,owners):
        self.path=path; self.owners=dict(owners)
        with self.write() as db:
            db.execute('CREATE TABLE IF NOT EXISTS board (id INTEGER PRIMARY KEY, rev INTEGER, signed INTEGER, snapshot TEXT)')
            db.execute('INSERT OR IGNORE INTO board VALUES (1,0,0,?)',('{}',))

    @contextmanager
    def write(self):
        db=sqlite3.connect(self.path,timeout=10)
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        finally:
            db.close()

    def load(self,db):
        rev,signed,snapshot=db.execute('SELECT rev,signed,snapshot FROM board WHERE id=1').fetchone()
        return rev,bool(signed),json.loads(snapshot)

    def save(self,db,rev,approved,items):
        db.execute('UPDATE board SET rev=?,signed=?,snapshot=? WHERE id=1',(rev,int(approved),json.dumps(items,sort_keys=True)))

    def classify(self,items):
        memo={}
        def state(code,path):
            if code in path:raise ValueError('Dependencies would form a cycle.')
            if code not in memo:
                item=items[code]
                waits=[state(dep,path|{code}) for dep in item['deps']]
                memo[code]='blocked' if any(w!='ready' for w in waits) else 'ready' if item['check']=='pass' else 'open'
            return memo[code]
        for c in items:state(c,set())
        return memo

    def define(self,code,alias,deps):
        if not CODE.fullmatch(code) or alias not in self.owners or len(deps)>8 or len(deps)!=len(set(deps)):
            raise ValueError('Use a short check ID, known owner alias and up to eight distinct dependencies.')
        with self.write() as db:
            rev,_,items=self.load(db)
            if any(dep not in items for dep in deps):raise ValueError('Define each dependency first.')
            if len(items)>=40 and code not in items:raise ValueError('This example supports at most 40 checks.')
            config=dict(owner=alias,deps=sorted(deps))
            if code in items and all(items[code][k]==v for k,v in config.items()):
                return f'{code} unchanged at board r{rev}.'
            items[code]=dict(config,check='open')
            self.classify(items)
            self.save(db,rev+1,False,items)
            return f'{code} assigned to {alias} · board r{rev+1} · sign-off clear.'

    def record(self,actor,code,rev,outcome):
        with self.write() as db:
            current,_,items=self.load(db)
            item=items.get(code)
            if not item or self.owners[item['owner']]!=actor:raise ValueError('No owned check at that ID.')
            if current!=rev:raise ValueError('Stale board revision; open your check now.')
            if outcome not in {'pass','open'}:raise ValueError('Use pass or open.')
            if item['check']==outcome:return f'{code} unchanged at board r{current}.'
            item['check']=outcome
            self.save(db,rev+1,False,items)
            return f'{code} check {outcome} · board r{rev+1} · {self.classify(items)[code]}.'

    def mine(self,actor):
        with self.write() as db:
            rev,_,items=self.load(db); states=self.classify(items)
        out=[f'{c}: {states[c]} ({i["check"]} check)' for c,i in sorted(items.items()) if self.owners[i['owner']]==actor]
        return f'Your checks at board r{rev}\n'+'\n'.join(out or ['No assigned checks.'])

    def deps(self):
        with self.write() as db:
            rev,signed,items=self.load(db); states=list(self.classify(items).values())
        return f'Board r{rev} · '+('signed off' if signed else 'not signed off')+'\n'+ '\n'.join(f'{s}: {states.count(s)}' for s in ('ready','open','blocked'))

    def signoff(self,rev):
        with self.write() as db:
            current,_,items=self.load(db)
            if current!=rev:raise ValueError('Stale board revision; review the current board.')
            if not items or any(s!='ready' for s in self.classify(items).values()):
                raise ValueError('Sign-off blocked by open checks or dependencies.')
            self.save(db,current,True,items)
            return f'Board r{current} signed off. No release was deployed.'


def build(board,coordinators,reviewers,observers,request,updates):
    role_sets=[set(board.owners.values()),coordinators,reviewers,observers]
    if any(role&a for i,role in enumerate(role_sets) for a in role_sets[i+1:]):
        raise ValueError('Use separate synthetic roles.')
    owners,coordinators,reviewers,observers=role_sets
    rights=dict(define=coordinators,check=owners,mine=owners,deps=coordinators|reviewers|observers,signoff=reviewers)
    app=Application.builder().token('111:OFFLINE_ONLY').request(request).get_updates_request(updates).build()

    def rev(s):
        if len(s)>9 or not s.isascii() or not s.isdecimal():raise ValueError('Supply a numeric board revision.')
        return int(s)

    def handler(action):
        async def act(update,context):
            if not update.effective_chat or update.effective_chat.type!='private' or not update.effective_user:
                return
            uid=update.effective_user.id
            if uid not in rights[action]:return
            a=context.args
            try:
                if action=='define' and len(a)>=2:answer=board.define(a[0],a[1],a[2:])
                elif action=='check' and len(a)==3:answer=board.record(uid,a[0],rev(a[1]),a[2])
                elif action=='mine' and not a:answer=board.mine(uid)
                elif action=='deps' and not a:answer=board.deps()
                elif action=='signoff' and len(a)==1:answer=board.signoff(rev(a[0]))
                else:raise ValueError('Wrong arguments; see the guide.')
            except ValueError as err:answer=str(err)
            await update.message.reply_text(answer)
        return act

    for action in rights:app.add_handler(CommandHandler(action,handler(action)))
    return app
