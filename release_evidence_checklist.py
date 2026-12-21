# SPDX-License-Identifier: GPL-3.0-or-later
"""Collect and review typed release evidence in private Telegram chats."""
from contextlib import contextmanager
from io import StringIO
import csv
import re
import sqlite3

from telegram import InputFile, LinkPreviewOptions
from telegram.ext import ApplicationBuilder, CommandHandler, filters

SLUG=re.compile(r'[a-z][a-z0-9-]{2,31}\Z')
KIND=re.compile(r'[a-z][a-z0-9]{1,10}\Z')
COMMANDS=('release','evidence','item','decide','status','closeout','export')


class Checklist:
    def __init__(self,path,reviewers):
        self.path=path;self.reviewers=dict(reviewers)
        if not 2<=len(reviewers)<=12 or not all(KIND.fullmatch(k) and type(v) is int and v>0 for k,v in reviewers.items()):
            raise ValueError('Configure 2 to 12 required item types with reviewer IDs.')
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS release(id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
                owner INTEGER NOT NULL, generation INTEGER NOT NULL DEFAULT 0, closed INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS item(release_id INTEGER REFERENCES release(id), kind TEXT NOT NULL,
                reviewer INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'missing', reference TEXT, reason TEXT, PRIMARY KEY(release_id,kind));''')

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.path,timeout=8);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON');db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db;db.commit()
        finally:db.close()

    @staticmethod
    def release(db,rid):
        row=db.execute('SELECT * FROM release WHERE id=?',(rid,)).fetchone()
        if row is None:raise ValueError('Release is not available.')
        return row

    @staticmethod
    def item(db,rid,kind):
        row=db.execute('SELECT * FROM item WHERE release_id=? AND kind=?',(rid,kind)).fetchone()
        if row is None:raise ValueError('Evidence item is not available.')
        return row

    @staticmethod
    def ensure_open(row):
        if row['closed']:raise ValueError('Closeout is locked; start a new release for any edits.')

    def create(self,actor,key):
        if not SLUG.fullmatch(key):raise ValueError('Use a release key like web-2026.')
        if actor in self.reviewers.values():raise ValueError('The owner cannot review their own required evidence.')
        with self.db(True) as db:
            if db.execute('SELECT 1 FROM release WHERE slug=?',(key,)).fetchone():raise ValueError('Release key already exists.')
            rid=db.execute('INSERT INTO release(slug,owner) VALUES(?,?)',(key,actor)).lastrowid
            db.executemany('INSERT INTO item(release_id,kind,reviewer) VALUES(?,?,?)',[(rid,k,v) for k,v in sorted(self.reviewers.items())])
        return rid

    def submit(self,rid,kind,actor,ref):
        ref=ref.upper()
        if not KIND.fullmatch(kind) or not re.fullmatch(re.escape(kind.upper())+r'-[A-Z0-9][A-Z0-9_-]{1,32}',ref):
            raise ValueError(f'Use a typed reference like {kind.upper()}-123, not a link or attachment.')
        with self.db(True) as db:
            rel=self.release(db,rid)
            if actor!=rel['owner']:raise ValueError('Only the release owner can attach evidence.')
            self.ensure_open(rel);it=self.item(db,rid,kind)
            if ref==it['reference']:raise ValueError('Same evidence reference; revision unchanged.')
            v=it['revision']+1
            db.execute("UPDATE item SET reference=?,revision=?,state='pending',reason=NULL WHERE release_id=? AND kind=?",(ref,v,rid,kind))
            db.execute('UPDATE release SET generation=generation+1 WHERE id=?',(rid,))
        return v

    def decide(self,rid,kind,actor,revision,decision,reason=None):
        if decision not in ('approve','reject'):raise ValueError('Use approve or reject.')
        if decision=='reject' and (reason is None or not 3<=len(reason)<=160):raise ValueError('Rejection requires a short review reason.')
        if decision=='approve' and reason is not None:raise ValueError('Approval does not take a rejection reason.')
        with self.db(True) as db:
            self.ensure_open(self.release(db,rid));it=self.item(db,rid,kind)
            if it['reviewer']!=actor:raise ValueError('Only the assigned item reviewer can decide.')
            if it['revision']!=revision:raise ValueError('That evidence revision is stale.')
            if it['state']!='pending':raise ValueError('That item has no evidence pending review.')
            state='approved' if decision=='approve' else 'rejected'
            db.execute('UPDATE item SET state=?,reason=? WHERE release_id=? AND kind=?',(state,reason,rid,kind))
        return state

    def details(self,rid,kind,actor):
        with self.db() as db:
            rel=self.release(db,rid);item=self.item(db,rid,kind)
            if actor not in (rel['owner'],item['reviewer']):raise ValueError('Evidence details are not available to your role.')
            return f"{kind} · r{item['revision']} · {item['state']}\nReference: {item['reference'] or '(missing)'}" + (f"\nReason: {item['reason']}" if item['reason'] else '')

    def status(self,rid,actor,leads):
        with self.db() as db:
            r=self.release(db,rid);items=db.execute('SELECT * FROM item WHERE release_id=? ORDER BY kind',(rid,)).fetchall()
            if actor not in leads and actor!=r['owner']:
                items=[a for a in items if a['reviewer']==actor]
                if not items:raise ValueError('Release status is not available to your role.')
            return f"Release #{rid} · generation {r['generation']} · {'closed' if r['closed'] else 'open'}\n"+'\n'.join(
                f"{a['kind']} · r{a['revision']} · {a['state']}" for a in items)

    def close(self,rid,actor,generation):
        with self.db(True) as db:
            r=self.release(db,rid);self.ensure_open(r)
            if actor==r['owner']:raise ValueError('Closeout needs a lead other than the release owner.')
            if generation!=r['generation']:raise ValueError('Release generation is stale. Check /status again.')
            missing=db.execute("SELECT kind,state FROM item WHERE release_id=? AND state!='approved' ORDER BY kind",(rid,)).fetchall()
            if missing:raise ValueError('Closeout blocked: '+', '.join(f"{a['kind']} ({a['state']})" for a in missing)+'.')
            db.execute('UPDATE release SET closed=1 WHERE id=?',(rid,))

    def export(self,rid):
        with self.db() as db:
            rel=self.release(db,rid)
            if not rel['closed']:raise ValueError('Close the fully reviewed release before exporting.')
            rows=db.execute('SELECT kind,revision FROM item WHERE release_id=? ORDER BY kind',(rid,)).fetchall()
            out=StringIO(newline='');w=csv.writer(out);w.writerow(('release_id','generation','item_type','approved_revision'))
            for item in rows:w.writerow((rid,rel['generation'],item['kind'],item['revision']))
            return out.getvalue().encode()


def build(token,checklist,owners,leads,*,request=None,updates=None):
    owners,leads=set(owners),set(leads);reviewers=set(checklist.reviewers.values())
    b=ApplicationBuilder().token(token)
    if request is not None:b.request(request)
    if updates is not None:b.get_updates_request(updates)
    app=b.build()
    def integer(value,zero=False):
        if not re.fullmatch(r'[0-9]{1,9}',value) or not zero and int(value)==0:raise ValueError('Use valid numeric IDs and revisions.')
        return int(value)
    async def handle(update,ctx):
        m=update.effective_message;uid=update.effective_user.id
        raw=m.text.split(maxsplit=1);cmd=raw[0].split('@')[0][1:].lower()
        words,sep,reason=(raw[1] if len(raw)>1 else '').partition('||');args=words.split()
        async def say(text):await m.reply_text(text,link_preview_options=LinkPreviewOptions(is_disabled=True))
        try:
            arity={'release':1,'evidence':3,'item':2,'decide':4,'status':1,'closeout':2,'export':1}
            if len(args)!=arity[cmd] or sep and cmd!='decide':raise ValueError('Incorrect arguments for /'+cmd+'. See the guide.')
            if cmd=='release':
                if uid not in owners:raise ValueError('Release owner role required.')
                rid=checklist.create(uid,args[0]);await say(f'Release #{rid} created. Required evidence missing.');return
            rid=integer(args[0]);kind=args[1] if cmd in ('evidence','item','decide') else None
            if cmd in ('closeout','export') and uid not in leads:raise ValueError('Release lead role required.')
            if cmd=='evidence':
                version=checklist.submit(rid,kind,uid,args[2]);await say(f'{kind} evidence revision {version} pending review.')
            elif cmd=='item':await say(checklist.details(rid,kind,uid))
            elif cmd=='decide':
                result=checklist.decide(rid,kind,uid,integer(args[2]),args[3],reason.strip() if sep else None)
                await say(f'{kind} revision {args[2]} {result}.')
            elif cmd=='status':await say(checklist.status(rid,uid,leads))
            elif cmd=='closeout':checklist.close(rid,uid,integer(args[1],True));await say(f'Release #{rid} closeout locked. No release posted.')
            else:await m.reply_document(InputFile(checklist.export(rid),filename='evidence-closeout.csv'),caption='Redacted closeout: evidence references, reasons and user IDs omitted.')
        except ValueError as ex:await say(str(ex))
    app.add_handler(CommandHandler(list(COMMANDS),handle,filters=filters.ChatType.PRIVATE & filters.User(user_id=owners|leads|reviewers)))
    return app
