# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline Telegram example for exact-version review quorum by category."""
from contextlib import closing,contextmanager
import re,sqlite3
from telegram.ext import Application,CommandHandler,filters

CODE=re.compile(r'[A-Z][A-Z0-9-]{1,23}\Z')


class Refused(ValueError):pass


class Desk:
    def __init__(self,path,config,initial):
        self.path=path;self.config={item:(owner,{cat:(need,frozenset(people)) for cat,(need,people) in groups.items()}) for item,(owner,groups) in config.items()}
        for item,(owner,groups) in self.config.items():
            seen={owner}
            if not groups or not CODE.fullmatch(item):raise ValueError('A configured item needs a valid key and at least one category.')
            for cat,(need,people) in groups.items():
                if not CODE.fullmatch(cat) or not 1<=need<=len(people) or seen&people:raise ValueError('Review categories must be disjoint and reachable.')
                seen|=people
        with closing(sqlite3.connect(path)) as db,db:
            db.executescript('''CREATE TABLE IF NOT EXISTS item (name TEXT PRIMARY KEY,rev INTEGER NOT NULL,code TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS used (name TEXT,code TEXT,PRIMARY KEY(name,code));
            CREATE TABLE IF NOT EXISTS decisions (name TEXT,rev INTEGER,person INTEGER,state TEXT,PRIMARY KEY(name,rev,person));''')
            for item,code in initial.items():
                if item not in self.config or not CODE.fullmatch(code):raise ValueError('Invalid initial item or code.')
                if db.execute('INSERT OR IGNORE INTO item VALUES(?,1,?)',(item,code)).rowcount:db.execute('INSERT INTO used VALUES(?,?)',(item,code))

    @contextmanager
    def transact(self):
        with closing(sqlite3.connect(self.path,timeout=5)) as db,db:
            db.execute('BEGIN IMMEDIATE');yield db

    def scope(self,item,user,role=None):
        owner,groups=self.config.get(item,(None,{}));cat=next((cat for cat,(_,ids) in groups.items() if user in ids),None)
        if role=='review' and cat or role=='owner' and owner==user or role is None and (owner==user or cat):return cat
        raise Refused('No access to this item or action.')

    @staticmethod
    def current(db,item,expected=None):
        row=db.execute('SELECT rev,code FROM item WHERE name=?',(item,)).fetchone()
        if not row:raise Refused('Item is not set up.')
        if expected is not None and row[0]!=expected:raise Refused('Stale review revision.')
        return row

    def progress(self,db,item,rev):
        rows=dict(db.execute('SELECT person,state FROM decisions WHERE name=? AND rev=?',(item,rev)))
        out=[]
        for cat,(need,people) in sorted(self.config[item][1].items()):
            out.append((cat,sum(rows.get(u)=='approve' for u in people),need,sum(rows.get(u)=='absent' for u in people)))
        return all(active>=need for _,active,need,_ in out),out

    def view(self,item,user):
        self.scope(item,user)
        with self.transact() as d:
            rev,code=self.current(d,item);complete,details=self.progress(d,item,rev)
            return f'{item} · r{rev} · {code} · '+('quorum met' if complete else 'waiting for quorum')+'\n'+'\n'.join(f'{cat}: {yes}/{need} approvals · {miss} absent' for cat,yes,need,miss in details)

    def revise(self,item,user,expected,code):
        self.scope(item,user,'owner')
        if not CODE.fullmatch(code):raise Refused('Use a local review code.')
        with self.transact() as d:
            rev,_=self.current(d,item,expected)
            if d.execute('SELECT 1 FROM used WHERE name=? AND code=?',(item,code)).fetchone():raise Refused('Use a new code for this version.')
            d.execute('INSERT INTO used VALUES(?,?)',(item,code));d.execute('UPDATE item SET rev=?,code=? WHERE name=?',(rev+1,code,item))
            return f'New revision r{rev+1} · prior decisions do not carry over.'

    def decide(self,item,user,expected,state):
        cat=self.scope(item,user,'review')
        if state not in {'approve','absent'}:raise Refused('Choose approve or absent.')
        with self.transact() as d:
            rev,_=self.current(d,item,expected)
            d.execute('INSERT INTO decisions VALUES(?,?,?,?) ON CONFLICT(name,rev,person) DO UPDATE SET state=excluded.state',(item,rev,user,state))
            complete,_=self.progress(d,item,rev)
            return f'{cat} · r{rev} · {state} recorded · '+('quorum met' if complete else 'waiting for quorum')+'.'

    def totals(self):
        ready=waiting=0
        with self.transact() as d:
            for item,rev in d.execute('SELECT name,rev FROM item'):
                if item not in self.config:continue
                if self.progress(d,item,rev)[0]:ready+=1
                else:waiting+=1
        return f'Review totals\nQuorum met: {ready}\nWaiting: {waiting}'


def build(desk,observers,api,updates_api):
    scoped={u for owner,groups in desk.config.values() for u in {owner}.union(*(ids for _,ids in groups.values()))}
    observers=set(observers)
    if scoped&observers or api is None or updates_api is None:raise ValueError('Supply distinct observer roles and explicit offline adapters.')
    app=Application.builder().token('123456:offline-quorum-example').request(api).get_updates_request(updates_api).build()
    async def handler(update,context):
        u=update.effective_user.id;cmd=update.effective_message.text.split()[0].split('@')[0][1:].lower();a=context.args
        if u not in (observers if cmd=='quorumtotals' else scoped):return
        try:
            n={'quorumtotals':0,'quorum':1,'vote':3,'revise':3}[cmd]
            if len(a)!=n or n==3 and not re.fullmatch(r'[0-9]{1,9}',a[1]):raise Refused('Check the example command arguments.')
            if cmd=='quorumtotals':text=desk.totals()
            elif cmd=='quorum':text=desk.view(a[0].upper(),u)
            elif cmd=='vote':text=desk.decide(a[0].upper(),u,int(a[1]),a[2].lower())
            else:text=desk.revise(a[0].upper(),u,int(a[1]),a[2].upper())
        except Refused as e:text=f'Cannot apply: {e}'
        await update.effective_message.reply_text(text)
    app.add_handler(CommandHandler(['quorum','vote','revise','quorumtotals'],handler,filters=filters.ChatType.PRIVATE))
    return app
