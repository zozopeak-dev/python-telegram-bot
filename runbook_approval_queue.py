# SPDX-License-Identifier: GPL-3.0-or-later
"""Review a local runbook checklist through private Telegram commands."""
from contextlib import contextmanager
import json
import re
import sqlite3
from telegram.ext import ApplicationBuilder, CommandHandler, filters


class Queue:
    def __init__(self,path):
        self.path=path
        with self.db(True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS book (code TEXT PRIMARY KEY, owner INTEGER, rev INTEGER, checks TEXT, votes TEXT)')

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.path,timeout=8);db.row_factory=sqlite3.Row
        try:
            with db:
                if write:db.execute('BEGIN IMMEDIATE')
                yield db
        finally:db.close()

    def submit(self,code,owner,checks):
        if not re.fullmatch(r'[A-Z][A-Z0-9-]{0,19}',code) or not 1<=len(checks)<=8:
            raise ValueError('Use a short runbook code and 1 to 8 checks.')
        parsed={}
        for item in checks:
            match=re.fullmatch(r'([A-Za-z][A-Za-z0-9_-]{0,23}):(pass|open)',item)
            if not match or match[1] in parsed:raise ValueError('Use unique check:pass or check:open entries.')
            parsed[match[1]]=match[2]
        with self.db(True) as db:
            row=db.execute('SELECT * FROM book WHERE code=?',(code,)).fetchone()
            if row and row['owner']!=owner:raise ValueError('Runbook unavailable.')
            if row and json.loads(row['checks'])==parsed:return f'No change; r{row["rev"]} stays current.'
            rev=row['rev']+1 if row else 1
            db.execute('INSERT OR REPLACE INTO book VALUES(?,?,?,?,?)',(code,owner,rev,json.dumps(parsed,sort_keys=True),'[]'))
        return f'{code} staged at r{rev}. Prior approvals do not carry forward.'

    @staticmethod
    def get(db, code):
        row=db.execute('SELECT * FROM book WHERE code=?',(code,)).fetchone()
        if not row:raise ValueError('Runbook unavailable.')
        return row

    def review(self,code,uid,reviewers):
        with self.db() as db:row=self.get(db,code)
        if uid!=row['owner'] and uid not in reviewers:raise ValueError('Runbook unavailable.')
        checks=json.loads(row['checks']);votes=json.loads(row['votes']);state='open checks' if 'open' in checks.values() else 'complete' if len(votes)>=2 else 'ready for review'
        return '\n'.join([f'{code} · r{row["rev"]} · {state} · {len(votes)}/2 approvals',*(f'{k}: {v}' for k,v in checks.items())])

    def decide(self,code,uid,rev,reviewers):
        with self.db(True) as db:
            row=self.get(db,code)
            if uid==row['owner'] or uid not in reviewers:raise ValueError('Only a separate reviewer can approve.')
            if row['rev']!=rev:raise ValueError('Stale revision. Review the current checklist.')
            if 'open' in json.loads(row['checks']).values():raise ValueError('Open checks block approval.')
            votes=json.loads(row['votes'])
            if uid in votes:raise ValueError('Already approved by you.')
            if len(votes)>=2:raise ValueError('Revision already complete.')
            votes.append(uid);db.execute('UPDATE book SET votes=? WHERE code=?',(json.dumps(votes),code))
        return f'Approval recorded for r{rev}: {len(votes)}/2.'

    def counts(self):
        with self.db() as db:rows=db.execute('SELECT checks,votes FROM book').fetchall()
        complete=sum(len(json.loads(r['votes']))==2 for r in rows);open_checks=sum('open' in json.loads(r['checks']).values() for r in rows)
        return f'Runbook completion totals\nComplete: {complete} · open checks: {open_checks} · awaiting approvals: {len(rows)-complete-open_checks}'


def build(token,queue,owners,reviewers,leads,*,request=None,updates=None):
    owners,reviewers,leads=map(set,(owners,reviewers,leads));app=ApplicationBuilder().token(token)
    if request is not None:app.request(request)
    if updates is not None:app.get_updates_request(updates)
    app=app.build()
    def route(kind):
        async def handle(update,context):
            uid=update.effective_user.id;args=context.args
            if uid not in owners|reviewers|leads:return
            try:
                if kind=='stage' and uid in owners and 2<=len(args)<=9:reply=queue.submit(args[0],uid,args[1:])
                elif kind=='review' and len(args)==1:reply=queue.review(args[0],uid,reviewers)
                elif kind=='approve' and len(args)==2 and re.fullmatch('[1-9][0-9]{0,11}',args[1]):reply=queue.decide(args[0],uid,int(args[1]),reviewers)
                elif kind=='totals' and uid in leads and not args:reply=queue.counts()
                else:reply='Command or role not available.'
            except ValueError as exc:reply=str(exc)
            await update.effective_message.reply_text(reply)
        return handle
    for name in ('stage','review','approve','totals'):
        app.add_handler(CommandHandler(name,route(name),filters=filters.ChatType.PRIVATE))
    return app
