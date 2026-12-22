# SPDX-License-Identifier: GPL-3.0-or-later
"""Run role-scoped synthetic training checklists through local Telegram handlers."""
from contextlib import contextmanager
import json
import re
import sqlite3

from telegram.ext import Application, CommandHandler

ID=re.compile(r'[A-Z][A-Z0-9_-]{0,23}\Z',re.ASCII)


class Checklist:
    def __init__(self,path,rosters):
        self.path=path
        self.rosters={name:frozenset(ids) for name,ids in rosters.items()}
        if any(not ID.fullmatch(name) or len(ids)!=2 for name,ids in self.rosters.items()):
            raise ValueError('Each synthetic cohort must name exactly two distinct trainees.')
        with self.write() as db:
            db.execute('CREATE TABLE IF NOT EXISTS plans (cohort TEXT PRIMARY KEY, rev INTEGER, modules TEXT)')
            db.execute('''CREATE TABLE IF NOT EXISTS progress (cohort TEXT, rev INTEGER, actor INTEGER, module TEXT,
                       PRIMARY KEY(cohort,rev,actor,module))''')
            db.execute('''CREATE TABLE IF NOT EXISTS signoff (cohort TEXT, rev INTEGER, actor INTEGER,
                       PRIMARY KEY(cohort,rev,actor))''')

    @contextmanager
    def write(self):
        db=sqlite3.connect(self.path,timeout=10)
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        finally:
            db.close()

    def publish(self,cohort,modules):
        modules=sorted(modules)
        if cohort not in self.rosters or not 1<=len(modules)<=12 or len(set(modules))!=len(modules) or any(not ID.fullmatch(m) for m in modules):
            raise ValueError('Use a known cohort and 1–12 distinct synthetic module IDs.')
        payload=json.dumps(modules)
        with self.write() as db:
            old=db.execute('SELECT rev,modules FROM plans WHERE cohort=?',(cohort,)).fetchone()
            if old and old[1]==payload:
                return f'{cohort} r{old[0]} unchanged.'
            rev=old[0]+1 if old else 1
            db.execute('INSERT OR REPLACE INTO plans VALUES (?,?,?)',(cohort,rev,payload))
            return f'{cohort} r{rev} published · {len(modules)} modules · acknowledgements 0/2.'

    def _plan(self,db,cohort,actor):
        if actor not in self.rosters.get(cohort,()):
            raise ValueError('Outside your training cohort.')
        row=db.execute('SELECT rev,modules FROM plans WHERE cohort=?',(cohort,)).fetchone()
        if not row:
            raise ValueError('No checklist published.')
        return row[0],json.loads(row[1])

    def _completed(self,db,cohort,revision,actor):
        return {x[0] for x in db.execute('SELECT module FROM progress WHERE cohort=? AND rev=? AND actor=?',(cohort,revision,actor))}

    def trainee(self,action,cohort,actor,revision=None,module=None):
        with self.write() as db:
            current,modules=self._plan(db,cohort,actor)
            if action!='mine' and revision!=current:
                raise ValueError('Stale revision; open your current checklist.')
            params=(cohort,current,actor)
            done=self._completed(db,*params)
            if action=='done':
                if module not in modules:
                    raise ValueError('Unknown module on this revision.')
                db.execute('INSERT OR IGNORE INTO progress VALUES (?,?,?,?)',(*params,module))
                done.add(module)
            elif action=='ack':
                if len(done)!=len(modules):
                    raise ValueError('Complete all your modules before acknowledging.')
                db.execute('INSERT OR IGNORE INTO signoff VALUES (?,?,?)',params)
                signed={x[0] for x in db.execute('SELECT actor FROM signoff WHERE cohort=? AND rev=?',params[:2])}
                count=len(signed & self.rosters[cohort])
                return f'{cohort} r{current} · acknowledgements {count}/2 · '+('complete.' if count==2 else 'waiting.')
            elif action!='mine':
                raise ValueError('Unknown action.')
            pending=', '.join(x for x in modules if x not in done) or 'none'
            return f'{cohort} r{current} · {len(done)}/{len(modules)} done · remaining: {pending}.'

    def totals(self):
        with self.write() as db:
            counts=[sum(actor in self.rosters.get(cohort,()) for (actor,) in db.execute(
                'SELECT actor FROM signoff WHERE cohort=? AND rev=?',(cohort,rev)))
                for cohort,rev in db.execute('SELECT cohort,rev FROM plans') if cohort in self.rosters]
        return f'Training totals\nwaiting: {sum(n<2 for n in counts)}\ncomplete: {sum(n==2 for n in counts)}'


def build(queue,coordinators,leads,request,updates):
    trainees=set().union(*queue.rosters.values())
    if trainees & (coordinators|leads) or coordinators & leads:
        raise ValueError('Use disjoint synthetic leadership and trainee roles.')
    app=Application.builder().token('111:OFFLINE_ONLY').request(request).get_updates_request(updates).build()
    allowed={'publish':coordinators,'mine':trainees,'done':trainees,'ack':trainees,'totals':leads}

    def handler(action):
        async def act(update,context):
            if not update.effective_chat or update.effective_chat.type!='private' or not update.effective_user:
                return
            uid=update.effective_user.id
            if uid not in allowed[action]:
                return
            a=context.args
            try:
                if action=='publish' and len(a)>=2: text=queue.publish(a[0],a[1:])
                elif action=='totals' and not a: text=queue.totals()
                elif action=='mine' and len(a)==1: text=queue.trainee(action,a[0],uid)
                elif action in {'done','ack'} and len(a)==(3 if action=='done' else 2):
                    if len(a[1])>9 or not a[1].isascii() or not a[1].isdecimal():
                        raise ValueError('Supply the numeric revision.')
                    text=queue.trainee(action,a[0],uid,int(a[1]),*a[2:])
                else: raise ValueError('Wrong arguments; see the guide.')
            except ValueError as err: text=str(err)
            await update.message.reply_text(text)
        return act

    for action in allowed: app.add_handler(CommandHandler(action,handler(action)))
    return app
