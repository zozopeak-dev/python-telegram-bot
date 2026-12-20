# SPDX-License-Identifier: GPL-3.0-or-later
"""Private localization review example. It does not translate or publish copy."""
from __future__ import annotations
from collections import Counter
from contextlib import closing,contextmanager
import csv
from io import StringIO,BytesIO
from pathlib import Path
import re
import sqlite3
from string import Formatter
import unicodedata
from telegram import LinkPreviewOptions
from telegram.constants import ChatType
from telegram.ext import Application,CommandHandler,filters

LOCALE=re.compile(r'([A-Za-z]{2})(?:-([A-Za-z]{4}))?(?:-([A-Za-z]{2}))?')
KEY=re.compile('[a-z][a-z0-9_-]{0,39}')
NAME=re.compile('[A-Za-z][A-Za-z0-9_]{0,31}')


def locale(raw):
    m=LOCALE.fullmatch(raw)
    if not m:raise ValueError('Use a language tag such as en, ar or fr-CA.')
    a,b,c=m.groups();return '-'.join(x for x in (a.lower(),b.title() if b else None,c.upper() if c else None) if x)


def text(raw,limit):
    v=raw.strip()
    if not 1<=len(v)<=limit or any(unicodedata.category(c).startswith('C') and c not in '\n\t' for c in v):raise ValueError(f'Text must be 1 to {limit} characters and have no control characters.')
    return v


def placeholders(s):
    tokens=Counter()
    try:
        for _,name,spec,conv in Formatter().parse(s):
            if name is not None:
                if not NAME.fullmatch(name) or spec or conv:raise ValueError
                tokens[name]+=1
    except ValueError as e:raise ValueError('Use only simple {name} placeholders or doubled braces for literal braces.') from e
    return tokens


def check(reference,localized):
    a=placeholders(reference)
    try:b=placeholders(localized)
    except ValueError:return 'Invalid placeholder syntax.'
    listing=lambda c:', '.join(sorted(k if v==1 else f'{k} × {v}' for k,v in c.items()))
    short=lambda v:v if len(v)<=440 else v[:437]+'...'
    return short('; '.join(part for part in (f'Missing: {listing(a-b)}' if a-b else '',f'Unexpected: {listing(b-a)}' if b-a else '') if part))


class Desk:
    def __init__(self,path):
        self.path=Path(path)
        with self.db() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS item (id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, key TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, original TEXT NOT NULL, reviewer INTEGER, state TEXT NOT NULL, rev INTEGER NOT NULL, UNIQUE(owner,key,target));
              CREATE TABLE IF NOT EXISTS version (item INTEGER NOT NULL REFERENCES item(id), rev INTEGER NOT NULL, content TEXT NOT NULL, feedback TEXT NOT NULL DEFAULT '', PRIMARY KEY(item,rev));''')
    @contextmanager
    def db(self,write=False):
        with closing(sqlite3.connect(self.path,timeout=5)) as c, c:
            c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON')
            if write:c.execute('BEGIN IMMEDIATE')
            yield c
    def submit(self,owner,key,src,dst,original,translated):
        src,dst=locale(src),locale(dst)
        if not KEY.fullmatch(key) or src==dst:raise ValueError('Use a lowercase draft key and different source/target locales.')
        original=text(original,650);translated=text(translated,650);warning=check(original,translated)
        with self.db(True) as c:
            if c.execute('SELECT count(*) FROM item').fetchone()[0]>=2000:raise ValueError('The demo queue reached its 2,000 item capacity.')
            try:r=c.execute("INSERT INTO item(owner,key,source,target,original,state,rev) VALUES(?,?,?,?,?,'open',1)",(owner,key,src,dst,original)).lastrowid
            except sqlite3.IntegrityError as e:raise ValueError('You already submitted that draft key for this target locale.') from e
            c.execute('INSERT INTO version(item,rev,content) VALUES(?,1,?)',(r,translated));return r,warning
    def list(self,owner=None):
        with self.db() as c:
            return c.execute('SELECT id,key,source,target,state,rev FROM item WHERE owner=? ORDER BY id DESC LIMIT 15',(owner,)).fetchall() if owner is not None else c.execute("SELECT id,source,target,state,rev FROM item WHERE state='open' ORDER BY id LIMIT 15").fetchall()
    def claim(self,num,reviewer):
        with self.db(True) as c:
            return c.execute("UPDATE item SET reviewer=?,state='review' WHERE id=? AND owner<>? AND state='open'",(reviewer,num,reviewer)).rowcount==1
    def details(self,num,user):
        with self.db() as c:
            return c.execute('SELECT i.*, v.content, v.feedback FROM item i JOIN version v ON v.item=i.id AND v.rev=i.rev WHERE i.id=? AND (i.owner=? OR i.reviewer=?)',(num,user,user)).fetchone()
    def decide(self,num,rev,reviewer,action,feedback):
        if action not in ('approve','revise'):raise ValueError('Unknown review action.')
        with self.db(True) as c:
            r=c.execute('SELECT i.*, v.content FROM item i JOIN version v ON v.item=i.id AND v.rev=i.rev WHERE i.id=? AND i.reviewer=? AND i.rev=? AND i.state=\'review\'',(num,reviewer,rev)).fetchone()
            if not r:raise ValueError('No current claimed revision matches this decision.')
            if action=='approve':
                warning=check(r['original'],r['content'])
                if warning:raise ValueError('Fix placeholders first. '+warning)
                c.execute("UPDATE item SET state='approved' WHERE id=?",(num,));return 'approved'
            feedback=text(feedback,300)
            c.execute('UPDATE version SET feedback=? WHERE item=? AND rev=?',(feedback,num,rev));c.execute("UPDATE item SET state='changes' WHERE id=?",(num,));return 'changes requested'
    def revise(self,num,author,body):
        translated=text(body,650)
        with self.db(True) as c:
            r=c.execute("SELECT original,rev FROM item WHERE id=? AND owner=? AND state='changes'",(num,author)).fetchone()
            if not r:raise ValueError('No draft awaiting changes matches this request.')
            warning=check(r['original'],translated);rev=r['rev']+1
            c.execute('INSERT INTO version(item,rev,content) VALUES(?,?,?)',(num,rev,translated));c.execute("UPDATE item SET rev=?,state='review' WHERE id=?",(rev,num));return rev,warning
    def export(self):
        file=StringIO(newline='');w=csv.writer(file);w.writerow(('draft_id','source_locale','target_locale','state','revision','placeholder_check'))
        with self.db() as c:
            for r in c.execute('SELECT i.id,i.source,i.target,i.state,i.rev,i.original,v.content FROM item i JOIN version v ON v.item=i.id AND v.rev=i.rev ORDER BY i.id'):
                w.writerow((r['id'],r['source'],r['target'],r['state'],r['rev'],'review' if check(r['original'],r['content']) else 'pass'))
        return file.getvalue().encode('utf-8')


def build(token,desk,authors,reviewers,*,request=None,updates=None):
    authors,reviewers=frozenset(authors),frozenset(reviewers)
    if not authors or not reviewers or any(type(x) is not int or x<=0 for x in authors|reviewers):raise ValueError('Configure author and reviewer user IDs.')
    b=Application.builder().token(token).concurrent_updates(False)
    if request is not None:b=b.request(request)
    if updates is not None:b=b.get_updates_request(updates)
    app=b.build()
    async def handle(update,ctx):
        m=update.effective_message;u=update.effective_user
        if not m or not u or u.id not in authors|reviewers or update.effective_chat.type!=ChatType.PRIVATE:return
        uid=u.id;first,*rest=m.text.split(maxsplit=1);cmd=first.split('@')[0].lower();args=rest[0] if rest else '';pieces=[s.strip() for s in args.split('||')]
        async def say(s):await m.reply_text(s,link_preview_options=LinkPreviewOptions(is_disabled=True))
        def permit(ok):
            if not ok:raise ValueError('That command is not available for your role.')
        def num(s):
            if not re.fullmatch('[1-9][0-9]{0,8}',s):raise ValueError('Use a valid draft or revision number.')
            return int(s)
        try:
            if cmd=='/help':await say('/submit KEY SOURCE TARGET || SOURCE COPY || LOCALIZED COPY\n/mine\n/open\n/claim ID\n/view ID\n/decision ID REV approve\n/decision ID REV revise || CHECKLIST\n/revise ID || LOCALIZED COPY\n/statuscsv\nNo publication from this bot.')
            elif cmd=='/submit':
                permit(uid in authors)
                if len(pieces)!=3 or len(pieces[0].split())!=3:raise ValueError('Use /submit KEY SOURCE TARGET || SOURCE COPY || LOCALIZED COPY.')
                n,flag=desk.submit(uid,*pieces[0].split(),pieces[1],pieces[2]);await say(f'Draft #{n}, revision 1, added to the review queue.'+(f' Placeholder check: {flag}' if flag else ' Placeholder check passed.'))
            elif cmd in ('/open','/mine'):
                permit(uid in (reviewers if cmd=='/open' else authors));rows=desk.list(None if cmd=='/open' else uid)
                await say('\n'.join(f'#{r["id"]} · {r["source"]} → {r["target"]} · revision {r["rev"]} · {r["state"]}' for r in rows) if rows else 'No drafts in this list.')
            elif cmd=='/claim':
                permit(uid in reviewers);n=num(args)
                await say(f'Claimed draft #{n}. Use /view {n}.' if desk.claim(n,uid) else 'Draft is unavailable, already claimed, or yours.')
            elif cmd=='/view':
                r=desk.details(num(args),uid)
                if not r:raise ValueError('Draft is not available to you.')
                flag=check(r['original'],r['content']);feedback=r['feedback'];note=f'\n\nChecklist\n{feedback}' if feedback else ''
                await say(f"Draft #{r['id']} · {r['key']} · revision {r['rev']} · {r['state']}\n\n{r['source']} source\n{r['original']}\n\n{r['target']} localized\n{r['content']}\n\nPlaceholder check: {flag or 'passed'}{note}")
            elif cmd=='/decision':
                permit(uid in reviewers);bits=pieces[0].split()
                if len(bits)!=3 or bits[2] not in ('approve','revise') or len(pieces)!=(1 if bits[2]=='approve' else 2):raise ValueError('Use /decision ID REV approve or /decision ID REV revise || CHECKLIST.')
                n,rev=num(bits[0]),num(bits[1]);s=desk.decide(n,rev,uid,bits[2],pieces[-1] if bits[2]=='revise' else '');await say(f'Draft #{n} revision {rev}: {s}. Nothing published.')
            elif cmd=='/revise':
                permit(uid in authors)
                if len(pieces)!=2:raise ValueError('Use /revise ID || LOCALIZED COPY.')
                n=num(pieces[0]);rev,flag=desk.revise(n,uid,pieces[1]);await say(f'Draft #{n} now revision {rev}, returned to its reviewer.'+(f' Placeholder check: {flag}' if flag else ' Placeholder check passed.'))
            elif cmd=='/statuscsv':
                permit(uid in reviewers);await m.reply_document(BytesIO(desk.export()),filename='localization-status.csv',caption='Redacted status. No text, draft keys, notes or user IDs.')
        except ValueError as e:await say(str(e))
        except sqlite3.Error:await say('The review store is unavailable. Please re-open the draft before retrying.')
    for cmd in ('help','submit','mine','open','claim','view','decision','revise','statuscsv'):app.add_handler(CommandHandler(cmd,handle,filters=filters.ChatType.PRIVATE))
    return app
