# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, role-scoped Telegram defect retests backed by SQLite."""
from contextlib import contextmanager
import csv
from io import StringIO
import re
import sqlite3

from telegram import InputFile, LinkPreviewOptions
from telegram.ext import ApplicationBuilder, CommandHandler, filters

SEVERITIES = ('critical', 'major', 'minor')
REFERENCE = re.compile(r'[A-Za-z][A-Za-z0-9_-]{2,47}\Z')
USAGE = {'report':'severity title', 'route':'case fixer_id', 'fixed':'case next_round fix_ref',
         'assign':'case round tester_id', 'verify':'case round pass|fail retest_ref',
         'status':'case', 'queue':'', 'export':''}


class Queue:
    def __init__(self, path):
        self.path = path
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS defect(
                id INTEGER PRIMARY KEY, severity TEXT NOT NULL, title TEXT NOT NULL, reporter INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'new', fixer INTEGER, tester INTEGER, round INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS trail(id INTEGER PRIMARY KEY, defect INTEGER NOT NULL REFERENCES defect(id),
                round INTEGER NOT NULL, actor INTEGER NOT NULL, action TEXT NOT NULL, reference TEXT);''')

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def trail(db, case, round_, actor, action, reference=None):
        db.execute('INSERT INTO trail(defect,round,actor,action,reference) VALUES(?,?,?,?,?)',
                   (case, round_, actor, action, reference))

    def report(self, actor, severity, title):
        if severity not in SEVERITIES or not 5 <= len(title) <= 120 or not title.isprintable():
            raise ValueError('Use critical, major, or minor and a title of 5 to 120 printable characters.')
        with self.db(True) as db:
            n = db.execute('INSERT INTO defect(severity,title,reporter) VALUES(?,?,?)', (severity,title,actor)).lastrowid
            self.trail(db,n,0,actor,'reported')
        return n

    def move(self, case, actor, action, *, leads, fixers, testers, person=None, round_=None, reference=None, verdict=None):
        unavailable = 'Not available for your role or the current case state.'
        if action in ('fixed','verify') and not (reference and REFERENCE.fullmatch(reference)):
            raise ValueError('Use an internal evidence reference, e.g. QA-123. No links or attachments.')
        with self.db(True) as db:
            row = db.execute('SELECT * FROM defect WHERE id=?', (case,)).fetchone()
            if row is None:
                raise ValueError(unavailable)
            state,fixer,tester,rev = (row[k] for k in ('state','fixer','tester','round'))
            if action=='route' and actor in leads and state=='new' and person in fixers:
                state,fixer = 'fixing',person
            elif action=='fixed' and actor in fixers and state in ('fixing','reopened') and actor==fixer and round_==rev+1:
                state,rev,tester = 'awaiting tester',rev+1,None
            elif action=='assign' and actor in leads and state=='awaiting tester' and person in testers and person not in (row['reporter'],fixer) and round_==rev:
                state,tester = 'retesting',person
            elif action=='verify' and actor in testers and state=='retesting' and actor==tester and round_==rev and verdict in ('pass','fail'):
                state = 'closed' if verdict=='pass' else 'reopened'
            else:
                raise ValueError(unavailable)
            db.execute('UPDATE defect SET state=?,fixer=?,tester=?,round=? WHERE id=?',(state,fixer,tester,rev,case))
            self.trail(db,case,rev,actor,verdict or action,reference)
        return state,rev

    def status(self,case,actor,leads):
        with self.db() as db:
            row=db.execute('SELECT * FROM defect WHERE id=?',(case,)).fetchone()
            if row is None or actor not in leads and actor not in (row['reporter'],row['fixer'],row['tester']):
                raise ValueError('Case is not available.')
            evidence = ''
            if row['state']=='retesting' and (actor in leads or actor==row['tester']):
                item=db.execute("SELECT reference FROM trail WHERE defect=? AND round=? AND action='fixed'",(case,row['round'])).fetchone()
                if item: evidence = f"\nFix evidence: {item['reference']}"
            elif row['state']=='reopened' and (actor in leads or actor==row['fixer']):
                item=db.execute("SELECT reference FROM trail WHERE defect=? AND round=? AND action='fail'",(case,row['round'])).fetchone()
                if item: evidence = f"\nFailed retest evidence: {item['reference']}"
            return f"Case #{case} · {row['severity']} · {row['state']} · round {row['round']}\n{row['title']}{evidence}"

    def pending(self,actor,leads):
        with self.db() as db:
            rows=db.execute('''SELECT id,severity,state,round FROM defect WHERE state!='closed'
                AND (? OR reporter=? OR fixer=? OR (tester=? AND state='retesting'))
                ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'major' THEN 1 ELSE 2 END,id LIMIT 20''',
                (actor in leads,actor,actor,actor)).fetchall()
        return '\n'.join(f"#{r['id']} · {r['severity']} · {r['state']} · round {r['round']}" for r in rows) or 'No open cases in your queue.'

    def closed_csv(self):
        out=StringIO(newline='')
        writer=csv.writer(out)
        writer.writerow(('case_id','severity','retest_rounds'))
        with self.db() as db:
            writer.writerows(db.execute("SELECT id,severity,round FROM defect WHERE state='closed' ORDER BY id"))
        return out.getvalue().encode()


def build(token,queue,reporters,leads,fixers,testers,*,request=None,updates=None):
    reporters,leads,fixers,testers=map(frozenset,(reporters,leads,fixers,testers))
    b=ApplicationBuilder().token(token)
    if request is not None: b.request(request)
    if updates is not None: b.get_updates_request(updates)
    app=b.build()

    def number(text, user=False):
        if not re.fullmatch(r'[1-9][0-9]{0,15}' if user else r'[1-9][0-9]{0,8}',text) or int(text) >= 2**52:
            raise ValueError('Use a valid positive number.')
        return int(text)

    async def handle(update,ctx):
        m=update.effective_message
        who=update.effective_user.id
        cmd=m.text.split()[0].split('@')[0][1:].lower()
        args=ctx.args
        async def reply(text):
            await m.reply_text(text,link_preview_options=LinkPreviewOptions(is_disabled=True))
        try:
            size=len(USAGE[cmd].split())
            if (cmd=='report' and len(args)<size) or (cmd!='report' and len(args)!=size):
                raise ValueError(f'Use /{cmd} {USAGE[cmd]}'.rstrip())
            if cmd=='report':
                if who not in reporters: raise ValueError('Reporter role required.')
                n=queue.report(who,args[0],' '.join(args[1:]))
                await reply(f'Defect #{n} opened as {args[0]}.')
                return
            if cmd=='queue':
                await reply(queue.pending(who,leads));return
            if cmd=='export':
                if who not in leads: raise ValueError('Lead role required for export.')
                await m.reply_document(InputFile(queue.closed_csv(),filename='qa-closeout.csv'),caption='Closed cases only. Titles, user IDs and evidence omitted.')
                return
            n=number(args[0])
            if cmd=='status':
                await reply(queue.status(n,who,leads));return
            options={'leads':leads,'fixers':fixers,'testers':testers}
            if cmd=='route': options['person']=number(args[1],user=True)
            elif cmd=='assign': options.update(round_=number(args[1]),person=number(args[2],user=True))
            elif cmd=='fixed': options.update(round_=number(args[1]),reference=args[2])
            elif cmd=='verify': options.update(round_=number(args[1]),verdict=args[2],reference=args[3])
            state,rev=queue.move(n,who,cmd,**options)
            await reply(f'Case #{n} · {state} · round {rev}.')
        except ValueError as error:
            await reply(str(error))

    roles=reporters|leads|fixers|testers
    app.add_handler(CommandHandler(list(USAGE),handle,filters=filters.ChatType.PRIVATE & filters.User(user_id=roles)))
    return app
