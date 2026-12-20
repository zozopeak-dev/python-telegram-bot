# SPDX-License-Identifier: GPL-3.0-or-later
"""Review a daily brief from local queues. This example never posts to a publication channel."""
from __future__ import annotations
from contextlib import closing, contextmanager
import csv
from datetime import date
from io import BytesIO, StringIO
from pathlib import Path
import re
import sqlite3
import unicodedata
from telegram import LinkPreviewOptions
from telegram.constants import ChatType
from telegram.ext import Application, CommandHandler, filters

REQUIRED=('item_id','status','priority','due','public_summary')
STATUS={'open','working','blocked','done'}
PRIORITY={'high':0,'medium':1,'low':2}
SLUG=re.compile(r'[a-z][a-z0-9-]{0,19}')
ID=re.compile(r'[A-Za-z0-9_-]{1,32}')
DAY_FMT=re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


def day(raw):
    if not DAY_FMT.fullmatch(raw):raise ValueError('Use YYYY-MM-DD for dates.')
    try:return date.fromisoformat(raw)
    except ValueError as exc:raise ValueError('Use a valid calendar date.') from exc


def queue(path):
    with Path(path).open('rb') as f: raw=f.read(500_001)
    if len(raw)>500_000:raise ValueError('Queue file exceeds 500 KB.')
    reader=csv.DictReader(StringIO(raw.decode('utf-8-sig'),newline=''),strict=True)
    mandatory=set(REQUIRED); optional={'private_notes','owner_email'}; cols=reader.fieldnames or []
    if len(set(cols))!=len(cols) or not mandatory<=set(cols)<=mandatory|optional: raise ValueError('Queue columns do not match the expected schema.')
    rows=[];seen=set()
    for number,r in enumerate(reader,2):
        if len(rows)>=1000:raise ValueError('Queue exceeds 1,000 items.')
        if None in r or None in r.values():raise ValueError(f'Row {number}: check the number of fields.')
        k,st,p,d,s=[r[field].strip() for field in REQUIRED]
        if not ID.fullmatch(k) or k.casefold() in seen:raise ValueError(f'Row {number}: item ID is invalid or repeated.')
        if st not in STATUS or p not in PRIORITY:raise ValueError(f'Row {number}: unsupported status or priority.')
        if not 1<=len(s)<=125 or any((unicodedata.category(ch).startswith('C') or unicodedata.category(ch) in ('Zl','Zp')) for ch in s):raise ValueError(f'Row {number}: public summary must be one line, 1 to 125 characters, without control characters.')
        try: due=day(d) if d else None
        except ValueError as exc:raise ValueError(f'Row {number}: invalid due date.') from exc
        seen.add(k.casefold());rows.append((k,st,p,due,s))
    return rows


def digest(label,review_date,rows):
    actionable=[r for r in rows if r[1]!='done'];closed=len(rows)-len(actionable)
    def lane(row):
        _,st,_,due,_=row
        return 0 if st=='blocked' else 1 if due and due<review_date else 2 if due==review_date else 3
    actionable.sort(key=lambda x:(lane(x),PRIORITY[x[2]],x[3] or date.max,x[0].casefold()))
    counts=[sum(lane(x)==n for x in actionable) for n in range(4)]
    names=('BLOCKED','OVERDUE','DUE TODAY','LATER / NO DATE')
    out=[f'DAILY BRIEF | {label} | {review_date:%Y-%m-%d}',f'{len(actionable)} open · {closed} completed',
         f'{counts[0]} blocked · {counts[1]} overdue (not blocked) · {counts[2]} due today (not blocked)']
    for section in range(4):
        active=[r for r in actionable[:10] if lane(r)==section]
        if active:
            out.extend(('',names[section]))
            for k,_,prio,due,summary in active:
                out.append(f'• {k} [{prio}] {summary}' + (f' (due {due:%Y-%m-%d})' if due else ''))
    if len(actionable)>10:out.extend(('',f'{len(actionable)-10} additional open items not shown.'))
    if not actionable:out.extend(('','No open items.'))
    return '\n'.join(out)+'\n'


class Desk:
    def __init__(self,db,sources):
        self.db=Path(db);self.sources={k:Path(v) for k,v in sources.items()}
        if not self.sources or any(not SLUG.fullmatch(k) for k in self.sources):raise ValueError('Configure at least one named local source.')
        if any(x.resolve()==self.db.resolve() for x in self.sources.values()):raise ValueError('Database and sources must be distinct.')
        with self.connect() as c:
            c.executescript('CREATE TABLE IF NOT EXISTS revision (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, digest TEXT NOT NULL, status TEXT NOT NULL, reviewer INTEGER);CREATE INDEX IF NOT EXISTS revision_source_id ON revision(source,id);')
    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db,timeout=5)) as conn, conn:
            yield conn
    def stage(self,source,as_of):
        if source not in self.sources:raise ValueError('Unknown queue. Use /queues for the configured labels.')
        text=digest(source,as_of,queue(self.sources[source]))
        with self.connect() as c:
            cursor=c.execute("INSERT INTO revision(source,digest,status) VALUES(?,?,'pending')",(source,text));return cursor.lastrowid,text
    def approve(self,n,uid):
        with self.connect() as c:
            changes=c.execute("UPDATE revision AS r SET status='approved',reviewer=? WHERE id=? AND status='pending' AND id=(SELECT max(id) FROM revision WHERE source=r.source)",(uid,n)).rowcount
            return changes==1
    def export(self,n):
        with self.connect() as c:
            row=c.execute("SELECT digest FROM revision AS r WHERE id=? AND status='approved' AND id=(SELECT max(id) FROM revision WHERE source=r.source)",(n,)).fetchone()
            return row[0] if row else None


def build(token,desk,reviewers,*,request=None,updates=None):
    allowed=frozenset(reviewers)
    if not allowed or any(type(x) is not int or x<=0 for x in allowed):raise ValueError('Configure registered reviewer user IDs.')
    builder=Application.builder().token(token).concurrent_updates(False)
    if request is not None:builder=builder.request(request)
    if updates is not None:builder=builder.get_updates_request(updates)
    app=builder.build()
    async def handler(update,ctx):
        msg=update.effective_message; who=update.effective_user
        if not msg or not who or who.id not in allowed or update.effective_chat.type!=ChatType.PRIVATE:return
        cmd=msg.text.split(maxsplit=1)[0].split('@')[0].lower();args=ctx.args
        async def say(text):await msg.reply_text(text,link_preview_options=LinkPreviewOptions(is_disabled=True))
        try:
            if cmd=='/help':await say('Daily Brief Desk\n/queues\n/preview QUEUE YYYY-MM-DD\n/approve REVISION\n/export REVISION\nOnly an approved current snapshot can be exported. Nothing posts automatically.')
            elif cmd=='/queues':await say('Available queues: '+', '.join(sorted(desk.sources)))
            elif cmd=='/preview':
                if len(args)!=2:raise ValueError('Use /preview QUEUE YYYY-MM-DD.')
                n,text=desk.stage(args[0],day(args[1]));await say(f'PREVIEW #{n} · NOT APPROVED\n\n{text}\nReview this snapshot, then /approve {n}.')
            elif cmd in ('/approve','/export'):
                if len(args)!=1 or not re.fullmatch(r'[1-9][0-9]{0,15}',args[0]):raise ValueError(f'Use {cmd} REVISION.')
                n=int(args[0]);
                if cmd=='/approve':
                    await say(f'Approved snapshot #{n}. Use /export {n} for a private copy.' if desk.approve(n,who.id) else 'Cannot approve: snapshot is missing, superseded, or already approved.')
                else:
                    text=desk.export(n)
                    if text is None:await say('Export blocked: snapshot is missing, pending approval, or superseded.')
                    else:await msg.reply_document(BytesIO(text.encode('utf8')),filename=f'daily-brief-{n}.txt',caption=f'Approved snapshot #{n}. Private export only; not posted.')
        except (ValueError,UnicodeError,csv.Error) as exc:
            summary=str(exc) if isinstance(exc,ValueError) and not isinstance(exc,UnicodeError) else 'Check the queue CSV format and encoding.'
            await say(f'No change: {summary}')
        except (OSError,sqlite3.Error):await say('Cannot read the local queue or revision store. No export was sent.')
    private=filters.ChatType.PRIVATE
    for command in ('help','queues','preview','approve','export'):app.add_handler(CommandHandler(command,handler,filters=private))
    return app
