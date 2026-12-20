# SPDX-License-Identifier: GPL-3.0-or-later
"""Private Telegram editorial inbox with a review queue and local planning calendar."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import io
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4
from telegram.ext import Application, CommandHandler

CHANNELS = {'reel','short','blog','newsletter'}
LABEL = re.compile(r'[a-z][a-z0-9-]{0,23}')
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


def valid_day(value):
    if not DAY.fullmatch(value): raise ValueError('Use an editorial date in YYYY-MM-DD format.')
    try: return date.fromisoformat(value)
    except ValueError as e: raise ValueError('That is not a valid editorial date.') from e


def key(value):
    return ' '.join(unicodedata.normalize('NFKC',value).casefold().split())


class Board:
    def __init__(self,path):
        self.path=Path(path)
        try: handle=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        except FileExistsError: pass
        else: os.close(handle)
        with self.db() as conn:
            conn.executescript('''CREATE TABLE IF NOT EXISTS idea(
                id INTEGER PRIMARY KEY, author INTEGER NOT NULL, title TEXT NOT NULL, fingerprint TEXT NOT NULL,
                channel TEXT NOT NULL, label TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'review',
                desk TEXT, slot TEXT, reason TEXT, UNIQUE(author,fingerprint));
                CREATE UNIQUE INDEX IF NOT EXISTS no_channel_collisions ON idea(channel,slot) WHERE stage='scheduled';
                CREATE TABLE IF NOT EXISTS setting(name TEXT PRIMARY KEY, value TEXT NOT NULL);''')
            conn.execute("INSERT OR IGNORE INTO setting(name,value) VALUES('calendar_id',?)", (uuid4().hex,))
            self.calendar_id=conn.execute("SELECT value FROM setting WHERE name='calendar_id'").fetchone()['value']

    @contextmanager
    def db(self):
        conn=sqlite3.connect(self.path,timeout=4)
        conn.row_factory=sqlite3.Row
        try:
            with conn: yield conn
        finally: conn.close()

    def add(self,actor,channel,label,title):
        with self.db() as conn:
            try:
                return conn.execute('INSERT INTO idea(author,fingerprint,channel,label,title) VALUES(?,?,?,?,?)',
                                    (actor,key(title),channel,label,title)).lastrowid
            except sqlite3.IntegrityError as e: raise ValueError('You already submitted this idea title.') from e

    def mine(self,actor):
        with self.db() as conn:
            return conn.execute('SELECT * FROM idea WHERE author=? ORDER BY id DESC LIMIT 6',(actor,)).fetchall()

    def queue(self,stage,label=None):
        sql='SELECT * FROM idea WHERE stage=?'; args=[stage]
        if label is not None: sql+=' AND label=?';args.append(label)
        with self.db() as conn: return conn.execute(sql+' ORDER BY slot, id LIMIT 6',args).fetchall()

    def change(self,tid,operation,value=None):
        with self.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT * FROM idea WHERE id=?',(tid,)).fetchone()
            if row is None: raise ValueError('Idea not found.')
            stage=row['stage']
            if operation=='approve' and stage=='review':
                conn.execute("UPDATE idea SET stage='approved' WHERE id=?",(tid,))
            elif operation=='decline' and stage=='review':
                conn.execute("UPDATE idea SET stage='declined',reason=? WHERE id=?",(value,tid))
            elif operation=='assign' and stage in {'approved','scheduled'}:
                conn.execute('UPDATE idea SET desk=? WHERE id=?',(value,tid))
            elif operation=='slot' and stage in {'approved','scheduled'}:
                if not row['desk']: raise ValueError('Assign an approved desk before reserving a slot.')
                try: conn.execute("UPDATE idea SET stage='scheduled',slot=? WHERE id=?",(value,tid))
                except sqlite3.IntegrityError as e: raise ValueError(f"That {row['channel']} date is already reserved. Pick another day.") from e
            elif operation=='unslot' and stage=='scheduled':
                conn.execute("UPDATE idea SET stage='approved',slot=NULL WHERE id=?",(tid,))
            else: raise ValueError(f'Cannot {operation} idea #{tid} from {stage}.')
            return conn.execute('SELECT * FROM idea WHERE id=?',(tid,)).fetchone()

    def calendar(self, start, end):
        with self.db() as conn:
            return conn.execute("SELECT id,channel,slot FROM idea WHERE stage='scheduled' AND slot BETWEEN ? AND ? ORDER BY slot,channel,id",
                                (start.isoformat(),end.isoformat())).fetchall()


def calendar_file(rows,calendar_id):
    now=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//ZoZoPeaK//Editorial Inbox//EN','CALSCALE:GREGORIAN']
    for row in rows:
        day=valid_day(row['slot']); following=day+timedelta(days=1)
        lines.extend(['BEGIN:VEVENT',f"UID:{row['id']}-{calendar_id}@local.invalid",f'DTSTAMP:{now}',
                      f'DTSTART;VALUE=DATE:{day:%Y%m%d}',f'DTEND;VALUE=DATE:{following:%Y%m%d}',
                      f"SUMMARY:Editorial slot {row['id']} ({row['channel']})",'END:VEVENT'])
    lines.append('END:VCALENDAR')
    return io.BytesIO(('\r\n'.join(lines)+'\r\n').encode())


def display(row):
    desk=f" · {row['desk']}" if row['desk'] else ''
    slot=f" · {row['slot']}" if row['slot'] else ''
    return f"#{row['id']} · {row['channel']} / {row['label']} · {row['stage']}{desk}{slot}\n{row['title']}"


def build(token,board,authors,editors,desks,*,request=None,updates=None):
    if not editors or not desks or any(type(i) is not int or i<=0 for i in authors|editors) or any(not LABEL.fullmatch(d) for d in desks):
        raise ValueError('Configure positive allowlisted IDs, at least one editor, and safe desk aliases.')
    builder=Application.builder().token(token)
    if request is not None: builder=builder.request(request)
    if updates is not None: builder=builder.get_updates_request(updates)
    app=builder.build(); authors=frozenset(authors|editors); editors=frozenset(editors); desks=frozenset(desks)
    editorial={'board','decide','assign','slot','unslot','calendar'}

    def id_arg(args,n):
        if len(args)<n or not re.fullmatch(r'[1-9][0-9]{0,11}',args[0]): raise ValueError('Supply a numeric idea ID.')
        return int(args[0])

    async def command(update,context):
        msg=update.message; user=update.effective_user
        if msg is None or user is None or msg.chat.type!='private' or user.id not in authors: return
        cmd=msg.text.split()[0].split('@',1)[0][1:].lower(); a=context.args
        editor=user.id in editors
        try:
            if cmd in editorial and not editor: raise ValueError('This command is reserved for approved editors.')
            if cmd in {'start','help'}:
                out='Editorial Inbox\n/idea channel label title · /myideas\nChannels: reel, short, blog, newsletter.'
                if editor: out+='\n/board stage [label] · /decide ID approve|decline [reason] · /assign ID desk · /slot ID YYYY-MM-DD · /unslot ID · /calendar START END'
            elif cmd=='idea':
                if len(a)<3 or a[0].lower() not in CHANNELS or not LABEL.fullmatch(a[1].lower()): raise ValueError('Use /idea reel label Your idea title.')
                title=' '.join(a[2:]);
                if not 8<=len(title)<=120: raise ValueError('Title must be 8 to 120 characters.')
                tid=board.add(user.id,a[0].lower(),a[1].lower(),title);out=f'Idea #{tid} submitted for review.'
            elif cmd=='myideas':
                rows=board.mine(user.id);out='Your ideas · latest 6\n'+ ('\n'.join(display(r)+(f"\nDecision: {r['reason']}" if r['reason'] else '') for r in rows) or 'No ideas yet.')
            elif cmd=='board':
                if len(a) not in {1,2} or a[0] not in {'review','approved','declined','scheduled'} or (len(a)==2 and not LABEL.fullmatch(a[1])): raise ValueError('Use /board review|approved|declined|scheduled [label].')
                rows=board.queue(a[0],a[1] if len(a)==2 else None);out=f'Editorial board · {a[0]} · up to 6 ideas\n'+ ('\n'.join(display(r) for r in rows) or 'No matching ideas.')
            elif cmd=='decide':
                tid=id_arg(a,2); operation=a[1]; reason=' '.join(a[2:])
                if (operation=='approve' and reason) or (operation=='decline' and not 5<=len(reason)<=150) or operation not in {'approve','decline'}: raise ValueError('Use /decide ID approve or /decide ID decline REASON (5–150 characters).')
                row=board.change(tid,operation,reason);out=f"Idea #{tid} is {row['stage']}."
            elif cmd=='assign':
                tid=id_arg(a,2)
                if len(a)!=2 or a[1] not in desks: raise ValueError('Use /assign ID with an approved desk alias.')
                board.change(tid,'assign',a[1]);out=f'Idea #{tid} assigned to {a[1]}.'
            elif cmd=='slot':
                tid=id_arg(a,2)
                if len(a)!=2: raise ValueError('Use /slot ID YYYY-MM-DD.')
                day=valid_day(a[1]);
                if day.year>9998: raise ValueError('Use year 9998 or earlier.')
                row=board.change(tid,'slot',day.isoformat());out=f"Idea #{tid} reserved: {row['channel']} · {day}. Nothing was posted."
            elif cmd=='unslot':
                tid=id_arg(a,1)
                if len(a)!=1: raise ValueError('Use /unslot ID.')
                board.change(tid,'unslot');out=f'Released the slot for #{tid}; its stage is approved.'
            elif cmd=='calendar':
                if len(a)!=2: raise ValueError('Use /calendar START END (YYYY-MM-DD; both dates included).')
                start,end=map(valid_day,a)
                if not timedelta(0)<=end-start<=timedelta(days=92): raise ValueError('Use an ordered date range of at most 93 days inclusive.')
                rows=board.calendar(start,end)
                await msg.reply_document(document=calendar_file(rows,board.calendar_id),filename='editorial-slots.ics',caption=f'{len(rows)} all-day slots. Calendar omits idea titles, author IDs, desk aliases and notes.')
                return
            else: return
        except ValueError as error: out=str(error)
        await msg.reply_text(out)
    app.add_handler(CommandHandler(['start','help','idea','myideas',*sorted(editorial)],command))
    return app


def ids(name):
    data=os.environ.get(name,'').strip()
    return {int(x) for x in data.split(',')} if data else set()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--db',required=True);parser.add_argument('--poll',action='store_true');a=parser.parse_args()
    token=os.environ.get('TELEGRAM_BOT_TOKEN')
    if not a.poll or not token: parser.error('Live use requires --poll, an approved bot token and allowlists. See EDITORIAL_INBOX.md for the offline demo.')
    try:
        editor=ids('EDITORIAL_EDITOR_IDS');authors=ids('EDITORIAL_AUTHOR_IDS');desks=set(os.environ.get('EDITORIAL_DESKS','').split(','))
        if not editor: raise ValueError('Set EDITORIAL_EDITOR_IDS first.')
        app=build(token,Board(a.db),authors,editor,desks)
    except ValueError as error: parser.error(str(error))
    app.run_polling(allowed_updates=['message'])


if __name__=='__main__': main()
