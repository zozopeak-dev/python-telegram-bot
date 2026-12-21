# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only Telegram intake SLA reports from an operator-maintained local CSV."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import re

from telegram.ext import ApplicationBuilder, CommandHandler, filters

WINDOW = {'urgent': 60, 'standard': 240}
HEADER = ('ticket', 'received_at', 'priority', 'owner_id', 'state')
STATES = ('waiting', 'done')


def timestamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError('Every timestamp needs a UTC offset.')
    return result.astimezone(timezone.utc)


def check_user(raw):
    if not re.fullmatch(r'[1-9][0-9]{0,15}', raw) or int(raw) >= 2**52:
        raise ValueError('Invalid Telegram user ID.')
    return int(raw)


def read_snapshot(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.reader(stream, strict=True)
        if next(rows, []) != list(HEADER):
            raise ValueError('Unexpected CSV header.')
        data = []; seen = set()
        for row in rows:
            if len(row) != 5 or len(data) >= 10000:
                raise ValueError('Wrong field count or snapshot row cap exceeded.')
            ticket, raw, pr, owner, state = row
            if not re.fullmatch(r'[A-Z][A-Z0-9-]{0,23}', ticket) or ticket in seen or pr not in WINDOW or state not in STATES:
                raise ValueError('Invalid or duplicate intake row.')
            seen.add(ticket)
            data.append((ticket, timestamp(raw), pr, check_user(owner) if owner else None, state))
        return data


def evaluate(rows, now):
    if now.utcoffset() is None:
        raise ValueError('Clock must be timezone-aware.')
    waiting = []; done = 0
    for ticket, received, priority, owner, state in rows:
        if received > now:
            raise ValueError('Snapshot includes a future receipt.')
        if state == 'done':
            done += 1; continue
        due = received + timedelta(minutes=WINDOW[priority])
        remaining = due - now
        status = 'overdue' if remaining.total_seconds() < 0 else 'due soon' if remaining <= timedelta(minutes=15) else 'on track'
        waiting.append(dict(ticket=ticket, priority=priority, owner=owner, due=due,status=status))
    return sorted(waiting,key=lambda row:(row['due'],row['ticket'])), done


def render(waiting, done, mode, uid):
    if mode == 'report':
        counters = Counter(x['status'] for x in waiting)
        owned = sum(x['owner'] is not None for x in waiting)
        return (f'Intake SLA summary\nWaiting: {len(waiting)} · done: {done}\n'
                f'Owned: {owned} · unowned: {len(waiting)-owned}\n'
                f"Overdue: {counters['overdue']} · due soon: {counters['due soon']} · on track: {counters['on track']}")
    view = [x for x in waiting if (x['owner'] is None if mode == 'unowned' else x['owner'] == uid)]
    lines = [f'{"Unowned intake" if mode == "unowned" else "My intake"} · {len(view)} waiting']
    lines.extend(f"{x['ticket']} · {x['priority']} · {x['status']} · due {x['due']:%Y-%m-%d %H:%M UTC}" for x in view[:20])
    if len(view)>20:lines.append(f'{len(view)-20} more, oldest deadlines shown first.')
    return '\n'.join(lines)


def build(token, path, staff, leads, clock, *, request=None, updates=None):
    allowed, leads = set(staff)|set(leads),set(leads)
    builder=ApplicationBuilder().token(token)
    if request is not None:builder.request(request)
    if updates is not None:builder.get_updates_request(updates)
    app=builder.build()
    def handler(mode):
        async def act(update, context):
            uid=update.effective_user.id
            if uid not in allowed:return
            message=update.effective_message
            if mode=='unowned' and uid not in leads:
                await message.reply_text('Unowned intake is lead-only.');return
            try:
                waiting, done = evaluate(read_snapshot(path), clock())
            except (OSError, ValueError, OverflowError, csv.Error):
                await message.reply_text('Intake snapshot unavailable. Ask the queue owner to check it.');return
            await message.reply_text(render(waiting,done,mode,uid))
        return act
    for mode in ('report','mine','unowned'):
        app.add_handler(CommandHandler(mode,handler(mode),filters=filters.ChatType.PRIVATE))
    return app


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('snapshot',type=Path);p.add_argument('--staff',type=check_user,required=True,action='append');p.add_argument('--lead',type=check_user,required=True,action='append');a=p.parse_args()
    token=os.environ.get('BOT_TOKEN')
    if not token:p.error('Set BOT_TOKEN in your own environment.')
    build(token,a.snapshot,a.staff,a.lead,lambda:datetime.now(timezone.utc)).run_polling(allowed_updates=['message'])


if __name__=='__main__':main()
