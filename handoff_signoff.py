# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, versioned delivery checklist signoff. No channel publishing."""
from contextlib import closing,contextmanager
from io import BytesIO,StringIO
import csv,re,sqlite3
from telegram import LinkPreviewOptions
from telegram.ext import Application,CommandHandler,filters

SLUG=re.compile('[a-z][a-z0-9-]{0,23}')


class Board:
    def __init__(self,path):
        self.path=path
        with self.db() as c:c.executescript('''CREATE TABLE IF NOT EXISTS batch (id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, owner INTEGER NOT NULL, rev INTEGER NOT NULL DEFAULT 1, signed INTEGER, reviewer INTEGER);
          CREATE TABLE IF NOT EXISTS item (batch INTEGER NOT NULL REFERENCES batch(id), key TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', PRIMARY KEY(batch,key));
          CREATE TABLE IF NOT EXISTS history (batch INTEGER NOT NULL REFERENCES batch(id), rev INTEGER NOT NULL, action TEXT NOT NULL, actor INTEGER NOT NULL, PRIMARY KEY(batch,rev,action));''')

    @contextmanager
    def db(self,write=False):
        with closing(sqlite3.connect(self.path,timeout=5)) as c,c:
            c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON')
            if write:c.execute('BEGIN IMMEDIATE')
            yield c

    def create(self,actor,key,checklist):
        if not SLUG.fullmatch(key) or not 1<=len(checklist)<=12 or len(set(checklist))!=len(checklist) or any(not SLUG.fullmatch(x) for x in checklist):raise ValueError('Provide a unique batch key and 1–12 distinct checklist keys.')
        with self.db(True) as c:
            if c.execute('SELECT count(*) FROM batch').fetchone()[0]>=2000:raise ValueError('Batch capacity reached.')
            try:n=c.execute('INSERT INTO batch(key,owner) VALUES(?,?)',(key,actor)).lastrowid
            except sqlite3.IntegrityError as e:raise ValueError('A batch already has that key.') from e
            c.executemany('INSERT INTO item(batch,key) VALUES(?,?)',[(n,x) for x in checklist]);c.execute("INSERT INTO history VALUES(?,1,'created',?)",(n,actor));return n

    def show(self,n,actor,reviewer):
        with self.db() as c:
            c.execute('BEGIN');b=c.execute('SELECT * FROM batch WHERE id=? AND (owner=? OR ?)',(n,actor,reviewer)).fetchone()
            if b is None:raise ValueError('Batch is not available.')
            states=c.execute('SELECT key,state FROM item WHERE batch=? ORDER BY key',(n,)).fetchall();return b,states

    def change(self,n,actor,key,status):
        if status not in ('pending','blocked','ready'):raise ValueError('Choose pending, blocked or ready.')
        with self.db(True) as c:
            b=c.execute('SELECT rev,signed FROM batch WHERE id=? AND owner=?',(n,actor)).fetchone()
            if not b:raise ValueError('Batch is not available to you.')
            item=c.execute('SELECT state FROM item WHERE batch=? AND key=?',(n,key)).fetchone()
            if not item:raise ValueError('Unknown checklist key.')
            if item['state']==status:raise ValueError('Item already has that state; no revision created.')
            rev=b['rev']+1;c.execute('UPDATE item SET state=? WHERE batch=? AND key=?',(status,n,key));c.execute('UPDATE batch SET rev=?,signed=NULL,reviewer=NULL WHERE id=?',(rev,n));c.execute('INSERT INTO history VALUES(?,?,?,?)',(n,rev,'reopened' if b['signed'] else 'updated',actor));return rev,bool(b['signed'])

    def sign(self,n,rev,actor):
        with self.db(True) as c:
            b=c.execute('SELECT * FROM batch WHERE id=?',(n,)).fetchone()
            if not b or b['owner']==actor or b['rev']!=rev or b['signed'] is not None:raise ValueError('Cannot sign: wrong revision, already signed, missing batch or your own batch.')
            if c.execute("SELECT count(*) FROM item WHERE batch=? AND state<>'ready'",(n,)).fetchone()[0]:raise ValueError('Cannot sign: every checklist item must be ready.')
            c.execute('UPDATE batch SET signed=?,reviewer=? WHERE id=?',(rev,actor,n));c.execute("INSERT INTO history VALUES(?,?,'signed',?)",(n,rev,actor))

    def export(self,n):
        out=StringIO(newline='');w=csv.writer(out)
        with self.db() as c:
            r=c.execute('''SELECT b.id,b.rev,count(i.key) AS total FROM batch b JOIN item i ON i.batch=b.id WHERE b.id=? AND b.signed=b.rev GROUP BY b.id,b.rev''',(n,)).fetchone()
            if not r:raise ValueError('Export blocked: the current revision is not signed.')
            w.writerow(('batch_id','signed_revision','ready_items','status'));w.writerow((r['id'],r['rev'],r['total'],'signed'))
        return out.getvalue().encode('utf-8')


def build(token,board,owners,reviewers,*,request=None,updates=None):
    owners,reviewers=frozenset(owners),frozenset(reviewers)
    if not owners or not reviewers or any(type(x) is not int or x<=0 for x in owners|reviewers):raise ValueError('Configure owner and reviewer IDs.')
    b=Application.builder().token(token).concurrent_updates(False)
    if request is not None:b=b.request(request)
    if updates is not None:b=b.get_updates_request(updates)
    app=b.build()
    async def handler(update,ctx):
        m,u=update.effective_message,update.effective_user
        if not m or not u or u.id not in owners|reviewers:return
        who=u.id;args=ctx.args;cmd=m.text.split()[0].split('@')[0].lower()
        async def say(s):await m.reply_text(s,link_preview_options=LinkPreviewOptions(is_disabled=True))
        def ensure(ok,reason):
            if not ok:raise ValueError(reason)
        def ident(v):
            ensure(re.fullmatch('[1-9][0-9]{0,8}',v),'Use a positive batch or revision number.');return int(v)
        try:
            if cmd=='/batch':
                ensure(who in owners and len(args)==2,'Owners: /batch KEY ITEM,ITEM');n=board.create(who,args[0],args[1].split(','));await say(f'Batch #{n} created at revision 1.')
            elif cmd=='/set':
                ensure(who in owners and len(args)==3,'Owners: /set ID ITEM pending|blocked|ready');v,reopened=board.change(ident(args[0]),who,args[1],args[2]);await say(f'Revision {v}. '+('Signoff cleared: batch reopened.' if reopened else f'Item set to {args[2]}.'))
            elif cmd=='/show':
                ensure(len(args)==1,'Use /show ID.');row,items=board.show(ident(args[0]),who,who in reviewers)
                await say(f"Batch #{row['id']} · revision {row['rev']} · {'signed' if row['signed'] else 'unsigned'}\n"+'\n'.join(f"{i['key']}: {i['state']}" for i in items))
            elif cmd=='/sign':
                ensure(who in reviewers and len(args)==2,'Reviewers: /sign ID REVISION');n,v=map(ident,args);board.sign(n,v,who);await say(f'Batch #{n} revision {v} signed. Nothing published.')
            elif cmd=='/export':
                ensure(who in reviewers and len(args)==1,'Reviewers: /export ID');blob=board.export(ident(args[0]));await m.reply_document(BytesIO(blob),filename='handoff-signoff.csv',caption='Redacted private export. No user IDs, batch keys or checklist text.')
        except ValueError as e:await say(str(e))
        except sqlite3.Error:await say('Handoff storage is unavailable; check the batch state before retrying.')
    for c in ('batch','set','show','sign','export'):app.add_handler(CommandHandler(c,handler,filters=filters.ChatType.PRIVATE))
    return app
