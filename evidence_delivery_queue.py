# SPDX-License-Identifier: GPL-3.0-or-later
"""An offline-only queue for approving and simulating evidence delivery."""
import re
import sqlite3
from contextlib import contextmanager

from telegram.ext import Application, CommandHandler

TOKEN = re.compile(r'[A-Z][A-Z0-9_-]{0,23}\Z', re.ASCII)


class Queue:
    def __init__(self, path):
        self.path = path
        with self.write() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS packages(
                code TEXT PRIMARY KEY, rev INTEGER NOT NULL, label TEXT NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL)''')

    @contextmanager
    def write(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        finally:
            db.close()

    def stage(self, code, label):
        if not TOKEN.fullmatch(code) or not TOKEN.fullmatch(label):
            raise ValueError('Use short synthetic uppercase IDs.')
        with self.write() as db:
            row = db.execute('SELECT rev,label,state FROM packages WHERE code=?', (code,)).fetchone()
            if row and row[1] == label:
                return f'{code} r{row[0]} unchanged · {row[2]}.'
            if row and row[2] in {'receipt-pending', 'received'}:
                raise ValueError('Use a new package ID after a simulated handoff.')
            rev = row[0]+1 if row else 1
            db.execute('INSERT OR REPLACE INTO packages VALUES (?,?,?,?,?)', (code,rev,label,'staged',0))
            return f'{code} r{rev} staged · label {label}.'

    def step(self, action, code, rev, outcome=None):
        with self.write() as db:
            row = db.execute('SELECT rev,state,attempts FROM packages WHERE code=?', (code,)).fetchone()
            if not row or row[0] != rev:
                raise ValueError('Unknown package or stale revision.')
            _,state,attempts = row
            ref = f'{code}-R{rev}'
            if action == 'approve' and state == 'staged':
                state = 'approved'
            elif action == 'dispatch' and state in {'approved','retryable'} and outcome in {'retry','accepted'}:
                if attempts >= 3:
                    raise ValueError('Three attempts used; review the simulation before starting a new package.')
                attempts += 1
                state = 'retryable' if outcome == 'retry' else 'receipt-pending'
            elif action == 'dispatch' and state in {'receipt-pending','received'} and outcome in {'retry','accepted'}:
                return f'{ref} · {state} · already handed off; no new attempt.'
            elif action == 'receipt' and state in {'receipt-pending','received'}:
                state = 'received'
            else:
                raise ValueError(f'Transition is not allowed from {state}.')
            db.execute('UPDATE packages SET state=?, attempts=? WHERE code=?', (state,attempts,code))
            return f'{ref} · {state} · attempts {attempts}.'

    def review(self, code):
        with self.write() as db:
            row = db.execute('SELECT rev,label,state,attempts FROM packages WHERE code=?', (code,)).fetchone()
        if row is None:
            raise ValueError('Unknown package.')
        return f'{code} r{row[0]} · {row[1]} · {row[2]} · attempts {row[3]}.'

    def totals(self):
        with self.write() as db:
            counts = dict(db.execute('SELECT state,COUNT(*) FROM packages GROUP BY state').fetchall())
        return 'Queue totals\n' + '\n'.join(f'{state}: {counts.get(state,0)}' for state in
            ('staged','approved','retryable','receipt-pending','received'))


def build(queue, *, senders, reviewers, recipients, leads, request, updates):
    """Build only with caller-injected transports. The example provides in-process fakes."""
    audiences = [set(ids) for ids in (senders, reviewers, recipients, leads)]
    if any(a & b for i,a in enumerate(audiences) for b in audiences[i+1:]):
        raise ValueError('Use separate synthetic roles.')
    senders, reviewers, recipients, leads = audiences
    allowed = {'stage':senders,'review':senders|reviewers,'approve':reviewers,
               'dispatch':senders,'receipt':recipients,'totals':leads}
    app = Application.builder().token('111:OFFLINE_ONLY').request(request).get_updates_request(updates).build()

    def handler(action):
        async def act(update, context):
            if not update.effective_chat or update.effective_chat.type != 'private':
                return
            if not update.effective_user or update.effective_user.id not in allowed[action]:
                return
            args = context.args
            try:
                arity = {'stage':2,'review':1,'approve':2,'dispatch':3,'receipt':2,'totals':0}[action]
                if len(args) != arity:
                    raise ValueError('Wrong number of arguments; see guide.')
                if action == 'stage':
                    reply = queue.stage(*args)
                elif action == 'review':
                    reply = queue.review(*args)
                elif action == 'totals':
                    reply = queue.totals()
                else:
                    if not args[1].isascii() or not args[1].isdecimal() or len(args[1]) > 9:
                        raise ValueError('Use a whole revision number.')
                    reply = queue.step(action,args[0],int(args[1]),*args[2:])
            except ValueError as err:
                reply = str(err)
            await update.message.reply_text(reply)
        return act

    for action in allowed:
        app.add_handler(CommandHandler(action, handler(action)))
    return app
