# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate and approve a small catalog-change preview, with no catalog writes."""
from contextlib import contextmanager
import csv
from io import StringIO
import json
import re
import sqlite3

from telegram import InputFile, LinkPreviewOptions
from telegram.ext import ApplicationBuilder, CommandHandler, filters

COLUMNS=('sku','title','stock')
KEY=re.compile(r'[a-z][a-z0-9-]{2,29}\Z')
SKU=re.compile(r'[A-Z0-9][A-Z0-9-]{1,23}\Z')


def audit(text, catalog):
    if not text or len(text)>3000:raise ValueError('Paste a CSV body of up to 3000 characters.')
    accepted={};seen={};issues=[]
    try:
        source=csv.reader(StringIO(text,newline=''),strict=True)
        if tuple(next(source,[]))!=COLUMNS:raise ValueError('Expected the exact CSV header sku,title,stock.')
        for number,row in enumerate(source,2):
            if number>26:raise ValueError('The preview is limited to 25 rows.')
            if len(row)!=3:
                issues.append(f'Row {number}: expected three fields');continue
            sku,title,qty=(part.strip() for part in row)
            if not sku.isascii() or not SKU.fullmatch(sku.upper()):
                issues.append(f'Row {number}: invalid SKU');continue
            sku=sku.upper()
            if not title or len(title)>80 or not title.isprintable() or title[0] in '=+-@':
                issues.append(f'Row {number}: invalid or spreadsheet-unsafe title for {sku}');continue
            if not re.fullmatch(r'[0-9]{1,6}',qty,flags=re.ASCII):
                issues.append(f'Row {number}: stock must be a whole number from 0 to 999999 for {sku}');continue
            payload=(title,int(qty))
            if sku in seen:
                first,old=seen[sku]
                issue='duplicate SKU with identical values' if payload==old else 'conflicting values for the same SKU'
                issues.append(f'Rows {first} and {number}: {issue} ({sku})');continue
            seen[sku]=(number,payload);before=catalog.get(sku)
            mode='add' if before is None else 'unchanged' if tuple(before)==payload else 'update'
            accepted[sku]=dict(sku=sku,title=title,stock=int(qty),mode=mode,previous_stock=before[1] if before is not None else None)
    except csv.Error as e:raise ValueError('Malformed CSV quoting.') from e
    if not seen and not issues:raise ValueError('At least one item row is required.')
    return dict(rows=list(accepted.values()),issues=issues)


class Preview:
    def __init__(self,path,catalog):
        self.path=path;self.catalog={k:tuple(v) for k,v in catalog.items()}
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS batch(id INTEGER PRIMARY KEY, label TEXT UNIQUE,
                owner INTEGER NOT NULL, reviewer INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 0, approved INTEGER);
                CREATE TABLE IF NOT EXISTS revision(batch_id INTEGER REFERENCES batch(id), id INTEGER, data TEXT NOT NULL,
                PRIMARY KEY(batch_id,id));''')

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.path,timeout=8);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON');db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db;db.commit()
        finally:db.close()

    @staticmethod
    def access(db,n,who):
        batch=db.execute('SELECT * FROM batch WHERE id=?',(n,)).fetchone()
        if batch is None or who not in (batch['owner'],batch['reviewer']):raise ValueError('Batch is not available.')
        return batch

    @staticmethod
    def existing(db,n,v):
        row=db.execute('SELECT data FROM revision WHERE batch_id=? AND id=?',(n,v)).fetchone()
        if row is None:raise ValueError('Upload a preview revision first.')
        return row['data']

    def create(self,owner,reviewer,label):
        if not KEY.fullmatch(label):raise ValueError('Use a key such as spring-stock.')
        if owner==reviewer:raise ValueError('Choose a separate reviewer.')
        with self.db(True) as db:
            if db.execute('SELECT 1 FROM batch WHERE label=?',(label,)).fetchone():raise ValueError('Batch key already exists.')
            return db.execute('INSERT INTO batch(label,owner,reviewer) VALUES(?,?,?)',(label,owner,reviewer)).lastrowid

    def stage(self,n,who,text):
        result=audit(text,self.catalog);serialized=json.dumps(result,ensure_ascii=False,sort_keys=True)
        with self.db(True) as db:
            b=self.access(db,n,who)
            if who!=b['owner']:raise ValueError('Only the batch owner can stage CSV.')
            v=b['revision']
            if v and serialized==self.existing(db,n,v):return v,False
            db.execute('INSERT INTO revision(batch_id,id,data) VALUES(?,?,?)',(n,v+1,serialized))
            db.execute('UPDATE batch SET revision=?,approved=NULL WHERE id=?',(v+1,n))
        return v+1,True

    @staticmethod
    def review_state(data):
        if data['issues']:
            return 'blocked', 'Cannot approve while validation issues remain.'
        if len(data['rows']) > 12:
            return 'split required', 'Split into batches of at most 12 rows to review every item in chat.'
        if not any(row['mode'] != 'unchanged' for row in data['rows']):
            return 'no changes', 'There are no catalog changes to approve.'
        return 'pending approval', None

    def inspect(self,n,who):
        with self.db() as db:
            b=self.access(db,n,who);v=b['revision'];data=json.loads(self.existing(db,n,v))
            state,_=self.review_state(data)
            if b['approved']==v:state='approved'
        counts={k:sum(r['mode']==k for r in data['rows']) for k in ('add','update','unchanged')}
        lines=[f'Batch #{n} · revision {v} · {state}',f"{counts['add']} add · {counts['update']} update · {counts['unchanged']} unchanged"]
        lines+=data['issues'][:10]
        if len(data['issues'])>10:lines.append(f"... {len(data['issues'])-10} more issues; no approval possible")
        lines += [f"{r['mode']} {r['sku']}: {r['title']} ({r['stock']} stock; previous {r['previous_stock'] if r['previous_stock'] is not None else 'none'})" for r in data['rows'][:12]]
        if len(data['rows'])>12:lines.append('Additional rows omitted from chat display; split this batch to review all its rows.')
        return '\n'.join(lines)

    def approve(self,n,who,v):
        with self.db(True) as db:
            b=self.access(db,n,who)
            if who!=b['reviewer']:raise ValueError('Only the assigned reviewer can approve.')
            if v!=b['revision']:raise ValueError('Stale revision. Review the current CSV preview.')
            data=json.loads(self.existing(db,n,v))
            _,reason=self.review_state(data)
            if reason:raise ValueError(reason)
            db.execute('UPDATE batch SET approved=? WHERE id=?',(v,n))

    def export(self,n,who,v):
        with self.db() as db:
            b=self.access(db,n,who)
            if who!=b['reviewer'] or v!=b['revision'] or v!=b['approved']:
                raise ValueError('Only the assigned reviewer can export the approved current revision.')
            items=json.loads(self.existing(db,n,v))['rows']
        data=StringIO(newline='');w=csv.writer(data);w.writerow(('operation',*COLUMNS))
        w.writerows((x['mode'],x['sku'],x['title'],x['stock']) for x in items if x['mode']!='unchanged')
        return data.getvalue().encode()


def build(token,preview,owners,reviewers,*,request=None,updates=None):
    owners,reviewers=map(set,(owners,reviewers));b=ApplicationBuilder().token(token)
    if request is not None:b.request(request)
    if updates is not None:b.get_updates_request(updates)
    app=b.build()
    commands={'batch':2,'uploadcsv':1,'preview':1,'approve':2,'export':2}
    def number(raw):
        if not re.fullmatch(r'[1-9][0-9]{0,15}',raw) or int(raw)>=2**52:raise ValueError('Use a valid numeric ID or revision.')
        return int(raw)
    async def handler(update,ctx):
        m=update.effective_message;who=update.effective_user.id
        first,_,tail=m.text.partition('\n');words=first.split();cmd=words[0].split('@')[0][1:].lower();args=words[1:]
        async def say(msg):await m.reply_text(msg,link_preview_options=LinkPreviewOptions(is_disabled=True))
        try:
            if len(args)!=commands[cmd] or tail.strip() and cmd!='uploadcsv':raise ValueError('Check the command format in the guide.')
            if cmd=='batch':
                uid=number(args[1])
                if who not in owners or uid not in reviewers:raise ValueError('Owner and a configured reviewer are required.')
                n=preview.create(who,uid,args[0]);await say(f'Batch #{n} created. Nothing has been imported.');return
            n=number(args[0])
            if cmd=='uploadcsv':
                rev,changed=preview.stage(n,who,tail);await say(f'Preview revision {rev} staged.' if changed else f'Same preview; revision {rev} unchanged.')
            elif cmd=='preview':await say(preview.inspect(n,who))
            elif cmd=='approve':preview.approve(n,who,number(args[1]));await say(f'Preview #{n} revision {args[1]} approved. Nothing imported.')
            else:await m.reply_document(InputFile(preview.export(n,who,number(args[1])),filename='catalog-preview.csv'),caption='Approved catalog-change preview only. No catalog update was made.')
        except ValueError as e:await say(str(e))
    app.add_handler(CommandHandler(list(commands),handler,filters=filters.ChatType.PRIVATE & filters.User(user_id=owners|reviewers)))
    return app
