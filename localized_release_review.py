# SPDX-License-Identifier: GPL-3.0-or-later
"""Release-level locale gate for private Python Telegram Bot workflows."""
from contextlib import contextmanager
from io import StringIO
import csv
import re
import sqlite3

from telegram import InputFile, LinkPreviewOptions
from telegram.ext import ApplicationBuilder, CommandHandler, filters

LOCALE=re.compile(r'[a-z]{2,3}(?:-[a-z0-9]{2,8}){0,2}\Z')
RELEASE=re.compile(r'[a-z][a-z0-9-]{2,31}\Z')
ACTIONS=('release','copy','matrix','view','handoff','review','freeze','export')


def locale(value):
    code=value.lower()
    if not LOCALE.fullmatch(code): raise ValueError('Use a locale code such as ar or fr-ca.')
    return code


def content(value,maxlen=350):
    value=value.strip()
    if not value or len(value)>maxlen:raise ValueError(f'Use 1 to {maxlen} characters of text.')
    return value


class Desk:
    def __init__(self,path,routes):
        self.path=path
        self.routes={locale(k):tuple(v) for k,v in routes.items()}
        if any(len(v)!=2 or v[0]==v[1] for v in self.routes.values()):
            raise ValueError('Configure one primary and one different backup reviewer per locale.')
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS release(
                id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, author INTEGER NOT NULL,
                version INTEGER NOT NULL DEFAULT 0, frozen INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS lane(release_id INTEGER REFERENCES release(id), locale TEXT,
                primary_id INTEGER NOT NULL, backup_id INTEGER NOT NULL, reviewer INTEGER NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'awaiting copy',
                text TEXT, reason TEXT, PRIMARY KEY(release_id,locale));''')

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.path,timeout=8);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db;db.commit()
        finally:db.close()

    @staticmethod
    def release_row(db,rid):
        row=db.execute('SELECT * FROM release WHERE id=?',(rid,)).fetchone()
        if row is None:raise ValueError('Release is not available.')
        return row

    @staticmethod
    def lane_row(db,rid,code):
        row=db.execute('SELECT * FROM lane WHERE release_id=? AND locale=?',(rid,code)).fetchone()
        if row is None:raise ValueError('Locale is not available for this release.')
        return row

    @staticmethod
    def ensure_open(release):
        if release['frozen']:raise ValueError('This release is frozen. Open a new release for further edits.')

    def create(self,actor,slug,locales):
        codes=[locale(code) for code in locales]
        if not RELEASE.fullmatch(slug):raise ValueError('Use a release key like spring-26.')
        if not 2<=len(codes)<=12 or len(set(codes))!=len(codes):raise ValueError('Choose 2 to 12 distinct required locales.')
        if any(c not in self.routes for c in codes):raise ValueError('Every required locale needs a configured route.')
        if any(actor in self.routes[c] for c in codes):raise ValueError('The author cannot be a reviewer on a required lane.')
        with self.db(True) as db:
            if db.execute('SELECT 1 FROM release WHERE slug=?',(slug,)).fetchone():raise ValueError('This release key exists.')
            rid=db.execute('INSERT INTO release(slug,author) VALUES(?,?)',(slug,actor)).lastrowid
            db.executemany('INSERT INTO lane(release_id,locale,primary_id,backup_id,reviewer) VALUES(?,?,?,?,?)',
                           [(rid,c,*self.routes[c],self.routes[c][0]) for c in sorted(codes)])
        return rid

    def submit(self,rid,code,actor,text):
        text=content(text)
        with self.db(True) as db:
            r=self.release_row(db,rid)
            if actor!=r['author']:raise ValueError('Only the release author can submit copy.')
            self.ensure_open(r);lane=self.lane_row(db,rid,code)
            if text==lane['text']:raise ValueError('Copy is identical; the current revision is unchanged.')
            rev=lane['revision']+1
            db.execute("UPDATE lane SET revision=?,text=?,state='pending review',reason=NULL WHERE release_id=? AND locale=?",(rev,text,rid,code))
            db.execute('UPDATE release SET version=version+1 WHERE id=?',(rid,))
        return rev

    def handoff(self,rid,code):
        with self.db(True) as db:
            self.ensure_open(self.release_row(db,rid));lane=self.lane_row(db,rid,code)
            if lane['state']!='pending review' or lane['reviewer']==lane['backup_id']:
                raise ValueError('Backup handoff needs a pending locale still assigned to its primary.')
            db.execute('UPDATE lane SET reviewer=backup_id WHERE release_id=? AND locale=?',(rid,code))

    def review(self,rid,code,actor,revision,action,reason=None):
        if action not in ('approve','reject'):raise ValueError('Use approve or reject.')
        if action=='reject':reason=content(reason or '',220)
        elif reason is not None:raise ValueError('Approval does not take a rejection reason.')
        with self.db(True) as db:
            r=self.release_row(db,rid);self.ensure_open(r);lane=self.lane_row(db,rid,code)
            if actor!=lane['reviewer'] or actor==r['author']:raise ValueError('Only the current independent reviewer can decide.')
            if revision!=lane['revision']:raise ValueError('Stale revision. Review the current copy before deciding.')
            if lane['state']!='pending review':raise ValueError('This locale has no pending decision.')
            state='approved' if action=='approve' else 'changes requested'
            db.execute('UPDATE lane SET state=?,reason=? WHERE release_id=? AND locale=?',(state,reason,rid,code))
        return state

    def details(self,rid,code,actor,leads):
        with self.db() as db:
            rel=self.release_row(db,rid);lane=self.lane_row(db,rid,code)
            if actor!=lane['reviewer'] and actor!=rel['author'] and actor not in leads:raise ValueError('Locale details are not available to your role.')
            return f"{code} · revision {lane['revision']} · {lane['state']}\n{lane['text'] or '(no copy yet)'}" + (f"\nReason: {lane['reason']}" if lane['reason'] else '')

    def matrix(self,rid,actor,leads):
        with self.db() as db:
            r=self.release_row(db,rid)
            rows=db.execute('SELECT * FROM lane WHERE release_id=? ORDER BY locale',(rid,)).fetchall()
            if actor!=r['author'] and actor not in leads:
                rows=[a for a in rows if a['reviewer']==actor]
                if not rows:raise ValueError('Release matrix is not available to your role.')
            state='frozen' if r['frozen'] else 'open'
            return f"Release #{rid} · matrix version {r['version']} · {state}\n"+'\n'.join(
                f"{a['locale']} · r{a['revision']} · {a['state']} · {'backup' if a['reviewer']==a['backup_id'] else 'primary'}" for a in rows)

    def freeze(self,rid,version):
        with self.db(True) as db:
            r=self.release_row(db,rid);self.ensure_open(r)
            if version!=r['version']:raise ValueError('Matrix version changed. Review it again before freezing.')
            gaps=db.execute("SELECT locale FROM lane WHERE release_id=? AND state!='approved' ORDER BY locale",(rid,)).fetchall()
            if gaps:raise ValueError('Cannot freeze: approvals missing for '+', '.join(g['locale'] for g in gaps)+'.')
            db.execute('UPDATE release SET frozen=1 WHERE id=?',(rid,))

    def export(self,rid):
        with self.db() as db:
            r=self.release_row(db,rid)
            if not r['frozen']:raise ValueError('Freeze the approved release matrix before exporting.')
            rows=db.execute('SELECT locale,revision FROM lane WHERE release_id=? ORDER BY locale',(rid,)).fetchall()
            f=StringIO(newline='');w=csv.writer(f);w.writerow(('release_id','matrix_version','locale','approved_revision'))
            for row in rows:w.writerow((rid,r['version'],row['locale'],row['revision']))
            return f.getvalue().encode()


def build(token,desk,authors,leads,*,request=None,updates=None):
    authors,leads=set(authors),set(leads)
    reviewers={uid for route in desk.routes.values() for uid in route}
    b=ApplicationBuilder().token(token)
    if request is not None:b.request(request)
    if updates is not None:b.get_updates_request(updates)
    app=b.build()
    def positive(raw,zero=False):
        if not re.fullmatch(r'[0-9]{1,9}',raw) or (not zero and int(raw)<1):raise ValueError('Use a valid positive number.')
        return int(raw)
    async def handle(update,ctx):
        m=update.effective_message;who=update.effective_user.id
        command=m.text.split()[0].split('@')[0][1:].lower()
        source=m.text.split(maxsplit=1);tail=source[1] if len(source)>1 else ''
        words,sep,body=tail.partition('||');parts=words.split()
        async def say(text):await m.reply_text(text,link_preview_options=LinkPreviewOptions(is_disabled=True))
        try:
            if command=='release':
                if who not in authors:raise ValueError('Author role required.')
                if len(parts)<3 or sep:raise ValueError('Use /release key locale locale ...')
                rid=desk.create(who,parts[0],parts[1:]);await say(f'Release #{rid} opened. All required locale approvals must be current.');return
            need={'copy':2,'matrix':1,'view':2,'handoff':2,'review':4,'freeze':2,'export':1}
            if len(parts)!=need[command] or sep and command not in ('copy','review'):
                raise ValueError('Incorrect arguments for /'+command+'. See the command guide.')
            rid=positive(parts[0]);code=locale(parts[1]) if command in ('copy','view','handoff','review') else None
            if command in ('handoff','freeze','export') and who not in leads:raise ValueError('Lead role required.')
            if command=='copy':
                rev=desk.submit(rid,code,who,body);await say(f'{code} revision {rev} awaiting review.')
            elif command=='matrix':await say(desk.matrix(rid,who,leads))
            elif command=='view':await say(desk.details(rid,code,who,leads))
            elif command=='handoff':desk.handoff(rid,code);await say(f'{code} assigned to its backup reviewer.')
            elif command=='review':
                state=desk.review(rid,code,who,positive(parts[2]),parts[3],body if sep else None);await say(f'{code} revision {parts[2]}: {state}.')
            elif command=='freeze':
                desk.freeze(rid,positive(parts[1],True));await say(f'Release #{rid} frozen. All locale approvals are current. No release posted.')
            else:
                await m.reply_document(InputFile(desk.export(rid),filename='locale-signoff.csv'),caption='Frozen locale matrix. Copy, reasons and user IDs omitted.')
        except ValueError as err:await say(str(err))
    app.add_handler(CommandHandler(list(ACTIONS),handle,filters=filters.ChatType.PRIVATE & filters.User(user_id=authors|leads|reviewers)))
    return app
