# SPDX-License-Identifier: GPL-3.0-or-later
"""Register asset metadata for review. This bot handles no file uploads or URLs."""
from contextlib import closing,contextmanager
import csv,re,sqlite3
from io import StringIO,BytesIO
from pathlib import PurePosixPath
from telegram import LinkPreviewOptions
from telegram.ext import Application,CommandHandler,filters

EXT={'video':{'.mp4','.mov'},'audio':{'.wav','.flac'},'caption':{'.srt','.vtt'},'image':{'.png','.jpg','.webp'}}
KEY=re.compile('[a-z0-9][a-z0-9-]{0,31}')
FILE=re.compile('[A-Za-z0-9][A-Za-z0-9_.-]{0,95}')

class Desk:
    def __init__(self,path):
        self.path=path
        with self.db() as c:c.execute('''CREATE TABLE IF NOT EXISTS asset (id INTEGER PRIMARY KEY, reference TEXT UNIQUE NOT NULL, filename TEXT NOT NULL, kind TEXT NOT NULL, bytes INTEGER NOT NULL, author INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'queued', reviewer INTEGER, note TEXT)''')
    @contextmanager
    def db(self,write=False):
        with closing(sqlite3.connect(self.path,timeout=5)) as c,c:
            c.row_factory=sqlite3.Row
            if write:c.execute('BEGIN IMMEDIATE')
            yield c
    def submit(self,who,ref,kind,name,size):
        ref=ref.lower()
        if not KEY.fullmatch(ref):raise ValueError('Use a reference with 1–32 letters, digits or hyphens.')
        if kind not in EXT or not FILE.fullmatch(name) or PurePosixPath(name).suffix.lower() not in EXT[kind]:raise ValueError('The filename extension does not match this asset type, or the filename is invalid.')
        if not re.fullmatch('[1-9][0-9]{0,9}',size) or int(size)>2_000_000_000:raise ValueError('Size must be a positive integer up to 2,000,000,000 bytes.')
        with self.db(True) as c:
            if c.execute('SELECT count(*) FROM asset').fetchone()[0]>=3000:raise ValueError('Desk capacity reached.')
            try:return c.execute('INSERT INTO asset(reference,filename,kind,bytes,author) VALUES(?,?,?,?,?)',(ref,name,kind,int(size),who)).lastrowid
            except sqlite3.IntegrityError as e:raise ValueError('That asset reference is already registered.') from e
    def queue(self,kind,who):
        with self.db() as c:return c.execute("SELECT id,kind,state FROM asset WHERE kind=? AND author<>? AND (state='queued' OR (state='review' AND reviewer=?)) ORDER BY id LIMIT 20",(kind,who,who)).fetchall()
    def mine(self,who):
        with self.db() as c:return c.execute('SELECT id,reference,filename,kind,state,note FROM asset WHERE author=? ORDER BY id LIMIT 20',(who,)).fetchall()
    def claim(self,n,who,routes):
        with self.db(True) as c:
            row=c.execute('SELECT kind,author,state FROM asset WHERE id=?',(n,)).fetchone()
            if not row or row['kind'] not in routes or row['state']!='queued' or row['author']==who:return None
            c.execute("UPDATE asset SET reviewer=?,state='review' WHERE id=?",(who,n));return c.execute('SELECT reference,filename,kind,bytes FROM asset WHERE id=?',(n,)).fetchone()
    def view(self,n,who,routes):
        with self.db() as c:
            row=c.execute('SELECT reference,filename,kind,bytes,state FROM asset WHERE id=? AND reviewer=?',(n,who)).fetchone()
            return row if row and row['kind'] in routes else None
    def decide(self,n,who,routes,state,note=None):
        if state not in ('approved','rejected'):raise ValueError('Decision must be approve or reject.')
        if state=='rejected' and (not note or not re.fullmatch(r'[A-Za-z0-9 .,:;_-]{1,100}',note)):raise ValueError('Rejection needs a short single-line reason.')
        with self.db(True) as c:
            row=c.execute("SELECT kind FROM asset WHERE id=? AND reviewer=? AND state='review'",(n,who)).fetchone()
            if not row or row['kind'] not in routes:raise ValueError('Only the assigned reviewer can decide this queued asset.')
            c.execute('UPDATE asset SET state=?,note=? WHERE id=?',(state,note,n))
    def export(self,kind):
        buffer=StringIO(newline='');w=csv.writer(buffer);w.writerow(('reference','kind','filename','declared_bytes'))
        with self.db() as c:
            for r in c.execute("SELECT reference,kind,filename,bytes FROM asset WHERE kind=? AND state='approved' ORDER BY id",(kind,)):w.writerow(tuple(r))
        return buffer.getvalue().encode('utf8')


def build(token,desk,submitters,reviewers,*,request=None,updates=None):
    submitters=frozenset(submitters);reviewers={k:frozenset(v) for k,v in reviewers.items()}
    if not submitters or not reviewers or any(type(x) is not int or x<=0 for x in submitters|reviewers.keys()) or any(not v or not v<=EXT.keys() for v in reviewers.values()):raise ValueError('Configure submitter IDs and reviewer type routes.')
    b=Application.builder().token(token).concurrent_updates(False)
    if request is not None:b=b.request(request)
    if updates is not None:b=b.get_updates_request(updates)
    app=b.build()
    async def h(update,ctx):
        m,u=update.effective_message,update.effective_user
        if not m or not u or u.id not in submitters|reviewers.keys():return
        uid=u.id;routes=reviewers.get(uid,());args=ctx.args;cmd=m.text.split()[0].split('@')[0].lower()
        async def say(s):await m.reply_text(s,link_preview_options=LinkPreviewOptions(is_disabled=True))
        def need(ok,msg):
            if not ok:raise ValueError(msg)
        def number(v):need(re.fullmatch('[1-9][0-9]{0,8}',v),'Use a valid asset number.');return int(v)
        try:
            if cmd=='/intake':
                need(uid in submitters and len(args)==4,'Submitters: /intake REF TYPE FILENAME BYTES');n=desk.submit(uid,*args);await say(f'Asset #{n} queued for {args[1]} metadata review. No file uploaded.')
            elif cmd=='/mine':
                need(uid in submitters,'This command is for submitters.');rs=desk.mine(uid);await say('\n'.join(f"#{r['id']} {r['reference']} · {r['state']}"+(f" · {r['note']}" if r['note'] else '') for r in rs) or 'No submitted assets.')
            elif cmd in ('/queue','/export'):
                need(len(args)==1 and args[0] in routes,'That asset type is not in your review route.');kind=args[0]
                if cmd=='/queue':
                    rs=desk.queue(kind,uid);await say('\n'.join(f"#{r['id']} · {r['kind']} · {r['state']}" for r in rs) or 'No assets awaiting review in this route.')
                else:await m.reply_document(BytesIO(desk.export(kind)),filename='approved-assets.csv',caption='Approved metadata only. No asset files, account IDs or review notes.')
            elif cmd=='/claim':
                need(routes and len(args)==1,'Reviewers: /claim ID');r=desk.claim(number(args[0]),uid,routes);await say(f"Claimed {r['kind']} metadata: {r['reference']} · {r['filename']} · {r['bytes']:,} declared bytes." if r else 'Asset is not available in your route, is already claimed or is yours.')
            elif cmd=='/view':
                need(routes and len(args)==1,'Reviewers: /view ID');row=desk.view(number(args[0]),uid,routes)
                await say(f"{row['reference']} · {row['filename']} · {row['bytes']:,} declared bytes · {row['state']}" if row else 'Asset is not available in your review assignments.')
            elif cmd in ('/approve','/reject'):
                need(routes and (len(args)==1 if cmd=='/approve' else len(args)>=2),'Reviewers: /approve ID or /reject ID REASON');n=number(args[0]);status='approved' if cmd=='/approve' else 'rejected';desk.decide(n,uid,routes,status,' '.join(args[1:]) if status=='rejected' else None);await say(f'Asset #{n} metadata {status}.')
        except ValueError as e:await say(str(e))
        except sqlite3.Error:await say('The intake store is unavailable. Check asset state before retrying.')
    for cmd in ('intake','mine','queue','claim','view','approve','reject','export'):app.add_handler(CommandHandler(cmd,h,filters=filters.ChatType.PRIVATE))
    return app
