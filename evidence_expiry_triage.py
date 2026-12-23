# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline Telegram example for renewing scoped checklist evidence."""
from contextlib import closing,contextmanager
from datetime import datetime,timezone
import re
import sqlite3

from telegram.ext import Application,CommandHandler,filters

CODE=re.compile(r'[A-Z][A-Z0-9-]{1,23}\Z')
STAMP=re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z',re.ASCII)
DAY=86400


class Refused(ValueError):pass


def stamp(value):
    if not STAMP.fullmatch(value):raise Refused('Use a UTC expiry like 2026-12-24T12:00:00Z.')
    try:return int(datetime.fromisoformat(value[:-1]+'+00:00').timestamp())
    except ValueError:raise Refused('Use a valid UTC date and time.') from None


class Desk:
    def __init__(self,path,scope,clock,bootstrap):
        self.path=path;self.scope=dict(scope);self.clock=clock
        if any(len(v)!=2 or v[0]==v[1] for v in scope.values()):raise ValueError('Owner and reviewer must be distinct.')
        with closing(sqlite3.connect(path)) as db,db:
            db.executescript('''CREATE TABLE IF NOT EXISTS evidence (
                  item TEXT PRIMARY KEY, rev INTEGER, current_code TEXT, expires INTEGER,
                  pending_code TEXT,pending_expiry INTEGER);
                  CREATE TABLE IF NOT EXISTS used (item TEXT, code TEXT, PRIMARY KEY (item,code));''')
            for item,(code,expires) in bootstrap.items():
                if item not in scope or not CODE.fullmatch(code):raise ValueError('Invalid fixture item or evidence code.')
                inserted=db.execute('INSERT OR IGNORE INTO evidence VALUES(?,1,?,?,NULL,NULL)',(item,code,expires)).rowcount
                if inserted:db.execute('INSERT INTO used VALUES(?,?)',(item,code))

    @contextmanager
    def transact(self):
        with closing(sqlite3.connect(self.path,timeout=5)) as db,db:
            db.execute('BEGIN IMMEDIATE');yield db

    @staticmethod
    def get(db,item,expected=None):
        row=db.execute('SELECT rev,current_code,expires,pending_code,pending_expiry FROM evidence WHERE item=?',(item,)).fetchone()
        if not row:raise Refused('Item is not set up.')
        if expected is not None and expected!=row[0]:raise Refused('Stale evidence revision.')
        return row

    def select(self,item,user,role=None):
        roles=self.scope.get(item,())
        if user not in roles or role is not None and roles[role]!=user:
            raise Refused('No access to this item or action.')

    @staticmethod
    def state(expires,now):
        return 'expired' if now>=expires else 'due soon' if expires-now<=DAY else 'fresh'

    @staticmethod
    def window(expiry,now):
        if not now<expiry<=now+30*DAY:raise Refused('New expiry must be in the next 30 days.')

    def propose(self,item,user,expected,code,expiry):
        self.select(item,user,0)
        if not CODE.fullmatch(code):raise Refused('Use a local evidence code.')
        with self.transact() as d:
            rev,_,_,pending,pending_expiry=self.get(d,item,expected);now=self.clock();self.window(expiry,now)
            if (pending,pending_expiry)==(code,expiry):return f'Proposal unchanged · r{rev}.'
            if d.execute('SELECT 1 FROM used WHERE item=? AND code=?',(item,code)).fetchone():raise Refused('Use a new evidence code, not one already submitted.')
            d.execute('INSERT INTO used VALUES (?,?)',(item,code))
            d.execute('UPDATE evidence SET rev=?,pending_code=?,pending_expiry=? WHERE item=?',(rev+1,code,expiry,item))
            return f'Refresh proposed · r{rev+1} · current evidence is unchanged.'

    def approve(self,item,user,expected):
        self.select(item,user,1)
        with self.transact() as d:
            rev,_,_,pending,expiry=self.get(d,item,expected)
            if pending is None:raise Refused('No refresh is pending.')
            now=self.clock()
            if now>=expiry:raise Refused('Pending evidence has already expired; request a new code.')
            self.window(expiry,now)
            d.execute('UPDATE evidence SET rev=?,current_code=?,expires=?,pending_code=NULL,pending_expiry=NULL WHERE item=?',(rev+1,pending,expiry,item))
            return f'Refresh approved · r{rev+1} · {self.state(expiry,now)}.'

    def item(self,item,user):
        self.select(item,user)
        with self.transact() as d:
            rev,code,expiry,pending,pending_expiry=self.get(d,item);now=self.clock()
            at=datetime.fromtimestamp(expiry,timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')
            msg=f'{item} · r{rev} · {self.state(expiry,now)}\nEvidence: {code} · expires {at}'
            if pending:msg+=f'\nPending: {pending}'+(' (expired)' if now>=pending_expiry else '')
            return msg

    def totals(self):
        out={'fresh':0,'due soon':0,'expired':0};pending=0
        with self.transact() as d:
            now=self.clock()
            for item,expiry,code in d.execute('SELECT item,expires,pending_code FROM evidence'):
                if item not in self.scope:continue
                out[self.state(expiry,now)]+=1;pending+=code is not None
        return 'Evidence totals\n'+'\n'.join(f'{k.capitalize()}: {v}' for k,v in out.items())+f'\nPending refreshes: {pending}'


def build(desk,observers,api,update_api):
    scoped={u for pair in desk.scope.values() for u in pair}
    if scoped & observers:raise ValueError('Observers must be distinct from scoped users.')
    app=Application.builder().token('123456:offline-expiry-example').request(api).get_updates_request(update_api).build()
    async def handler(update,context):
        u=update.effective_user.id
        if u not in scoped|observers:return
        cmd=update.effective_message.text.split(maxsplit=1)[0].split('@')[0][1:].casefold();a=context.args
        if (cmd=='totals' and u not in observers) or (cmd!='totals' and u not in scoped):return
        try:
            need={'totals':0,'evidence':1,'refresh':4,'approve':2}[cmd]
            if len(a)!=need or need>1 and not re.fullmatch(r'[0-9]{1,9}',a[1]):raise Refused('Check the example guide for these arguments.')
            if cmd=='totals':msg=desk.totals()
            elif cmd=='evidence':msg=desk.item(a[0].upper(),u)
            elif cmd=='refresh':msg=desk.propose(a[0].upper(),u,int(a[1]),a[2].upper(),stamp(a[3]))
            else:msg=desk.approve(a[0].upper(),u,int(a[1]))
        except Refused as e:msg=f'Cannot apply: {e}'
        await update.effective_message.reply_text(msg)
    app.add_handler(CommandHandler(['totals','evidence','refresh','approve'],handler,filters=filters.ChatType.PRIVATE))
    return app
