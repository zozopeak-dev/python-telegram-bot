# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, acknowledged shift handoffs of local unresolved ticket codes."""
from contextlib import contextmanager
from datetime import datetime, timezone
import re
import sqlite3

from telegram.ext import ApplicationBuilder, CommandHandler, filters


class Ledger:
    def __init__(self, path):
        self.path=path
        with self.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS item (code TEXT PRIMARY KEY, owner INTEGER NOT NULL,
                peer INTEGER NOT NULL, rev INTEGER NOT NULL, expires INTEGER, closed INTEGER DEFAULT 0 NOT NULL)''')

    @contextmanager
    def db(self, write=False):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            with db:
                if write:db.execute('BEGIN IMMEDIATE')
                yield db
        finally:db.close()

    def create(self,code,owner,backup):
        if not re.fullmatch('[A-Z][A-Z0-9-]{0,19}',code) or owner==backup:
            raise ValueError('Use a short ticket code and a different approved backup.')
        with self.db(True) as db:
            if db.execute('SELECT 1 FROM item WHERE code=?',(code,)).fetchone():
                raise ValueError('Cannot add that code.')
            db.execute('INSERT INTO item(code,owner,peer,rev) VALUES(?,?,?,1)',(code,owner,backup))

    def change(self, action, code, uid, expected, now):
        with self.db(True) as db:
            row=db.execute('SELECT * FROM item WHERE code=?',(code,)).fetchone()
            if row is None or row['closed'] or uid not in (row['owner'],row['peer']):
                raise ValueError('Ticket not available.')
            live=row['expires'] is not None and now<row['expires']
            if action=='accept' and (not live or uid!=row['peer']):raise ValueError('Ticket not available.')
            if action!='accept' and uid!=row['owner']:raise ValueError('Ticket not available.')
            if expected!=row['rev']:raise ValueError('Stale revision. Refresh your queue.')
            rev=expected+1
            if action=='offer':
                if live:raise ValueError('A live offer already exists.')
                db.execute('UPDATE item SET rev=?,expires=? WHERE code=?',(rev,now+1800,code))
                return f'Offer r{rev} open for 30 minutes. You still own {code}.'
            if action=='accept':
                db.execute('UPDATE item SET owner=?,peer=?,rev=?,expires=NULL WHERE code=?',(row['peer'],row['owner'],rev,code))
                return f'Accepted {code} at r{rev}. You now own it.'
            if action=='cancel':
                if row['expires'] is None:raise ValueError('No offer to cancel.')
                db.execute('UPDATE item SET rev=?,expires=NULL WHERE code=?',(rev,code)); return f'Offer canceled. {code} remains yours at r{rev}.'
            if action=='close':
                db.execute('UPDATE item SET rev=?,closed=1,expires=NULL WHERE code=?',(rev,code));return f'{code} closed at r{rev}.'
            raise ValueError('Unknown action.')

    def queue(self,uid,now):
        with self.db() as db:
            rows=db.execute('''SELECT code, owner, expires, rev FROM item WHERE closed=0 AND
                    (owner=? OR (peer=? AND expires>?)) ORDER BY code LIMIT 21''',(uid,uid,now)).fetchall()
        lines=['Private shift queue']
        for x in rows[:20]:
            state=('owned, offer pending' if x['expires'] and now<x['expires'] else 'owned') if x['owner']==uid else 'incoming offer'
            lines.append(f"{x['code']} · r{x['rev']} · {state}")
        if not rows:lines.append('No open tickets or incoming offers.')
        if len(rows)==21:lines.append('Showing first 20 results.')
        return '\n'.join(lines)

    def summary(self,now):
        with self.db() as db:
            total,offered=db.execute('SELECT COUNT(*), COUNT(CASE WHEN expires>? THEN 1 END) FROM item WHERE closed=0',(now,)).fetchone()
        return f'Shift totals: {total} unresolved · {offered} pending handoff.'


def clock_now():return int(datetime.now(timezone.utc).timestamp())


def number(value):
    if not re.fullmatch('[1-9][0-9]{0,15}',value) or int(value)>=2**52:raise ValueError('Expected a positive ID or revision.')
    return int(value)


def build(token, ledger, people, leads, *, clock=clock_now, request=None, updates=None):
    people,leads=set(people),set(leads);app=ApplicationBuilder().token(token)
    if request is not None:app.request(request)
    if updates is not None:app.get_updates_request(updates)
    app=app.build()
    def handle(kind,count):
        async def route(update,context):
            uid=update.effective_user.id
            if uid not in people:return
            msg=update.effective_message;args=context.args;now=clock()
            try:
                if len(args)!=count:raise ValueError(f'/{kind} expects {count} argument(s).')
                if kind=='add':
                    backup=number(args[1]);
                    if backup not in people:raise ValueError('Backup not on staff list.')
                    ledger.create(args[0],uid,backup);out=f'{args[0]} added at r1. No handoff sent.'
                elif kind=='queue':out=ledger.queue(uid,now)
                elif kind=='summary':out=ledger.summary(now) if uid in leads else 'Summary is lead-only.'
                else:out=ledger.change(kind,args[0],uid,number(args[1]),now)
            except ValueError as e:out=str(e)
            await msg.reply_text(out)
        return route
    for kind,count in [('add',2),('queue',0),('summary',0),('offer',2),('accept',2),('cancel',2),('close',2)]:
        app.add_handler(CommandHandler(kind,handle(kind,count),filters=filters.ChatType.PRIVATE))
    return app
