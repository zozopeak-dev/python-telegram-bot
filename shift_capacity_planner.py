# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline Telegram example: capacity reservations by synthetic shift code."""
from contextlib import closing, contextmanager
import re
import sqlite3

from telegram.ext import Application, CommandHandler, filters


class CapacityError(ValueError):
    pass


def integer(text, low, high):
    if not re.fullmatch(r'[0-9]{1,9}', text) or not low <= int(text) <= high:
        raise CapacityError(f'Expected a whole number from {low} through {high}.')
    return int(text)


class Planner:
    def __init__(self, path, members):
        self.path = path
        self.members = {k: frozenset(v) for k, v in members.items()}
        with closing(sqlite3.connect(path)) as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS shifts (
                code TEXT PRIMARY KEY, capacity INTEGER NOT NULL, rev INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS requests (
                code TEXT NOT NULL, worker INTEGER NOT NULL, units INTEGER NOT NULL,
                approved INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(code,worker));''')

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    def scope(self, code, worker=None):
        if code not in self.members or (worker is not None and worker not in self.members[code]):
            raise CapacityError('No access to this shift.')

    @staticmethod
    def used(db, code):
        return db.execute('SELECT COALESCE(SUM(units),0) FROM requests WHERE code=? AND approved=1', (code,)).fetchone()[0]

    @staticmethod
    def shift(db, code, expected=None):
        row = db.execute('SELECT capacity,rev FROM shifts WHERE code=?', (code,)).fetchone()
        if expected is not None and expected != (row[1] if row else 0):
            raise CapacityError('Stale shift revision; check the latest status.')
        return row

    def set_capacity(self, code, expected, capacity):
        self.scope(code)
        if type(capacity) is not int or not 1 <= capacity <= 50:
            raise CapacityError('Capacity must be between 1 and 50.')
        with self.transaction() as db:
            row = self.shift(db, code, expected)
            if self.used(db, code) > capacity:
                raise CapacityError('Capacity cannot drop below approved units.')
            if row and row[0] == capacity:
                return f'Capacity unchanged · r{expected}.'
            db.execute('INSERT INTO shifts VALUES(?,?,?) ON CONFLICT(code) DO UPDATE SET capacity=excluded.capacity, rev=excluded.rev', (code, capacity, expected + 1))
            return f'Shift {code} · capacity {capacity} · r{expected + 1}.'

    def request(self, code, worker, units):
        self.scope(code, worker)
        if type(units) is not int or not 1 <= units <= 50:
            raise CapacityError('Requested units must be between 1 and 50.')
        with self.transaction() as db:
            row = self.shift(db, code)
            if not row:
                raise CapacityError('Shift is not set up.')
            capacity, rev = row
            prior = db.execute('SELECT units,approved FROM requests WHERE code=? AND worker=?', (code, worker)).fetchone()
            if prior and prior[1]:
                raise CapacityError('Already approved; release it before changing units.')
            if units > capacity:
                raise CapacityError('Request exceeds total shift capacity.')
            if prior and prior[0] == units:
                return f'Request unchanged · r{rev}.'
            db.execute('INSERT INTO requests(code,worker,units) VALUES(?,?,?) ON CONFLICT(code,worker) DO UPDATE SET units=excluded.units', (code, worker, units))
            db.execute('UPDATE shifts SET rev=rev+1 WHERE code=?', (code,))
            return f'Pending request: {units} units · r{rev + 1}.'

    def approve(self, code, worker, expected):
        self.scope(code, worker)
        with self.transaction() as db:
            row = self.shift(db, code, expected)
            if not row:
                raise CapacityError('Shift is not set up.')
            capacity, rev = row
            req = db.execute('SELECT units,approved FROM requests WHERE code=? AND worker=?', (code, worker)).fetchone()
            if not req:
                raise CapacityError('No pending request.')
            used = self.used(db, code)
            if req[1]:
                return f'Already approved · {used}/{capacity} units · r{rev}.'
            if used + req[0] > capacity:
                raise CapacityError('Not enough room; the request stays pending.')
            db.execute('UPDATE requests SET approved=1 WHERE code=? AND worker=?', (code, worker))
            db.execute('UPDATE shifts SET rev=rev+1 WHERE code=?', (code,))
            return f'Approved · {used + req[0]}/{capacity} units · r{rev + 1}.'

    def release(self, code, worker, expected):
        self.scope(code, worker)
        with self.transaction() as db:
            row = self.shift(db, code, expected)
            if not row or db.execute('DELETE FROM requests WHERE code=? AND worker=?', (code, worker)).rowcount != 1:
                raise CapacityError('No request to release.')
            db.execute('UPDATE shifts SET rev=rev+1 WHERE code=?', (code,))
            return f'Request released · {self.used(db, code)}/{row[0]} units · r{row[1] + 1}.'

    def status(self, code, worker=None, *, coordinator=False):
        self.scope(code, worker)
        with self.transaction() as db:
            row = self.shift(db, code)
            if not row:
                return 'Shift is not set up.'
            capacity, rev = row
            summary = f'Shift {code} · {self.used(db, code)}/{capacity} units · r{rev}'
            if coordinator:
                pending = db.execute('SELECT worker,units FROM requests WHERE code=? AND approved=0 ORDER BY worker', (code,)).fetchall()
                return summary + '\nPending: ' + (', '.join(f'{w}:{n}' for w,n in pending[:20]) if pending else 'none') + (f' (+{len(pending)-20} more)' if len(pending)>20 else '')
            own = db.execute('SELECT units,approved FROM requests WHERE code=? AND worker=?', (code,worker)).fetchone()
            if own:
                return summary + f"\nYour request: {own[0]} units {'approved' if own[1] else 'pending'}."
            return summary


def build(planner, coordinators, observers, request, updates_request):
    app = Application.builder().token('123456:offline-shift-capacity').request(request).get_updates_request(updates_request).build()
    staff = set().union(*planner.members.values())

    async def use(update, context):
        user = update.effective_user.id
        if user not in staff | coordinators | observers:
            return
        cmd = update.effective_message.text.split(maxsplit=1)[0][1:].split('@')[0].casefold()
        args = context.args
        role = user in coordinators
        if cmd in {'capacity','approve'} and not role or cmd in {'request','release'} and user not in staff:
            return
        n = {'capacity':3,'approve':3,'request':2,'release':2,'shift':1}[cmd]
        try:
            if len(args) != n:
                raise CapacityError(f'/{cmd} expects {n} arguments; see the example guide.')
            code = args[0].upper()
            if cmd == 'capacity':
                msg = planner.set_capacity(code, integer(args[1],0,999999999), integer(args[2],1,50))
            elif cmd == 'approve':
                msg = planner.approve(code, integer(args[1],1,999999999), integer(args[2],1,999999999))
            elif cmd == 'request':
                msg = planner.request(code,user,integer(args[1],1,50))
            elif cmd == 'release':
                msg = planner.release(code,user,integer(args[1],1,999999999))
            else:
                msg = planner.status(code,None if role or user in observers else user,coordinator=role)
        except CapacityError as e:
            msg = f'Cannot apply: {e}'
        await update.effective_message.reply_text(msg)

    app.add_handler(CommandHandler(['capacity','approve','request','release','shift'], use, filters=filters.ChatType.PRIVATE))
    return app
