# SPDX-License-Identifier: GPL-3.0-or-later
"""Route local localization notes to explicitly assigned language reviewers."""
from contextlib import contextmanager
import re
import sqlite3
from unicodedata import category
from telegram.ext import ApplicationBuilder, CommandHandler, filters

LEVELS={'blocker':0,'major':1,'minor':2}


class Triage:
    def __init__(self,path,routes):
        self.path=path;self.routes={k:frozenset(v) for k,v in routes.items()}
        with self.db(True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS issue(code TEXT PRIMARY KEY, locale TEXT, rank INTEGER, note TEXT, author INTEGER, rev INTEGER, closed INTEGER)')

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            with db:
                if write:db.execute('BEGIN IMMEDIATE')
                yield db
        finally:db.close()

    def submit(self,code,locale,level,note,uid):
        locale=locale.lower();note=note.strip()
        if not re.fullmatch('[A-Z][A-Z0-9-]{0,19}',code) or not self.routes.get(locale) or level not in LEVELS or not 1<=len(note)<=200 or any(category(c) in ('Cc','Cf') for c in note):
            raise ValueError('Expected code, routed locale, blocker/major/minor and one short note.')
        with self.db(True) as db:
            row=db.execute('SELECT * FROM issue WHERE code=?',(code,)).fetchone()
            if row and (row['author']!=uid or locale!=row['locale']):raise ValueError('Issue not available for editing.')
            if row and row['note']==note and row['rank']==LEVELS[level]:return f'No change; r{row["rev"]} stays current.'
            rev=row['rev']+1 if row else 1
            db.execute('INSERT OR REPLACE INTO issue VALUES (?,?,?,?,?,?,0)',(code,locale,LEVELS[level],note,uid,rev))
        return f'{code} staged at r{rev} for {locale} review.'

    def list(self,locale,uid):
        locale=locale.lower()
        if uid not in self.routes.get(locale,()):raise ValueError('Locale queue unavailable.')
        with self.db() as db:
            rows=db.execute('SELECT * FROM issue WHERE locale=? AND closed=0 ORDER BY rank,code LIMIT 11',(locale,)).fetchall()
        levels=list(LEVELS);lines=[f'{locale} private review queue']
        lines.extend(f'{r["code"]} · r{r["rev"]} · {levels[r["rank"]]} | {r["note"]}' for r in rows[:10]);
        if not rows:lines.append('No open issues.')
        if len(rows)>10:lines.append('Showing first 10 by severity then code.')
        return '\n'.join(lines)

    def resolve(self,code,rev,uid):
        with self.db(True) as db:
            row=db.execute('SELECT * FROM issue WHERE code=?',(code,)).fetchone()
            if not row or uid==row['author'] or uid not in self.routes.get(row['locale'],()):raise ValueError('Issue not available for review.')
            if row['rev']!=rev:raise ValueError('Stale revision. Reopen the locale queue.')
            if row['closed']:raise ValueError('Issue already resolved.')
            db.execute('UPDATE issue SET closed=1 WHERE code=?',(code,))
        return f'{code} resolved at r{rev}.'

    def summary(self):
        with self.db() as db:rows=db.execute('SELECT closed, COUNT(*) FROM issue GROUP BY closed').fetchall()
        counts=dict(rows);return f'Localization totals\nOpen: {counts.get(0,0)} · resolved: {counts.get(1,0)}'


def build(token,store,authors,leads,*,request=None,updates=None):
    authors=set(authors);leads=set(leads);reviewers=set().union(*store.routes.values());app=ApplicationBuilder().token(token)
    if request is not None:app.request(request)
    if updates is not None:app.get_updates_request(updates)
    app=app.build()
    def route(name):
        async def handle(update,context):
            uid=update.effective_user.id;msg=update.effective_message;args=context.args
            if uid not in authors|leads|reviewers:return
            try:
                if name=='note' and uid in authors and len(args)>=4:out=store.submit(*args[:3],' '.join(args[3:]),uid)
                elif name=='queue' and len(args)==1:out=store.list(args[0],uid)
                elif name=='resolve' and len(args)==2 and re.fullmatch('[1-9][0-9]{0,11}',args[1]):out=store.resolve(args[0],int(args[1]),uid)
                elif name=='totals' and uid in leads and not args:out=store.summary()
                else:out='Command or role unavailable.'
            except ValueError as e:out=str(e)
            await msg.reply_text(out)
        return handle
    for n in ('note','queue','resolve','totals'):app.add_handler(CommandHandler(n,route(n),filters=filters.ChatType.PRIVATE))
    return app
