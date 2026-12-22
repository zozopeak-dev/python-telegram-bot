# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline python-telegram-bot example for exact-version localization QA."""
from collections import Counter
from contextlib import contextmanager
import json
import re
import sqlite3
from string import Formatter

from telegram.ext import ApplicationBuilder, CommandHandler, filters

FIELDS={'title':Counter({'name':1}),'body':Counter({'name':1,'date':1})}
SYNTHETIC={'en':{'name':'Example team','date':'15 Jan'},'ar':{'name':'الفريق التجريبي','date':'15 يناير'},
           'fr':{'name':'Équipe fictive','date':'15 janvier'}}


def validate(copy):
    if not isinstance(copy,dict) or set(copy)!=set(FIELDS):
        return ['Expected exactly title and body.']
    issues=[]
    for key,expected in FIELDS.items():
        text=copy[key]
        if not isinstance(text,str) or not text.strip() or len(text)>(125 if key=='title' else 600):
            issues.append(f'{key}: empty, wrong type or too long.')
            continue
        try:
            found=Counter()
            for _,name,fmt,convert in Formatter().parse(text):
                if name is None:continue
                if not re.fullmatch(r'[a-z]+',name) or fmt or convert:
                    issues.append(f'{key}: unsupported placeholder.')
                    break
                found[name]+=1
            else:
                if found!=expected:issues.append(f'{key}: placeholder names or counts do not match.')
        except ValueError:
            issues.append(f'{key}: malformed braces.')
    return issues


class Rollout:
    def __init__(self,path,reviewers):
        self.path=path
        self.reviewers={k:frozenset(ids) for k,ids in reviewers.items()}
        if not self.reviewers or any(k not in SYNTHETIC or not ids for k,ids in self.reviewers.items()):
            raise ValueError('Use supported locales with at least one reviewer each.')
        with self.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS copies(locale TEXT PRIMARY KEY,rev INTEGER,payload TEXT,issues TEXT)')
            c.execute('CREATE TABLE IF NOT EXISTS acknowledgments(locale TEXT,rev INTEGER,reviewer INTEGER,PRIMARY KEY(locale,rev,reviewer))')

    @contextmanager
    def db(self,write=False):
        c=sqlite3.connect(self.path,timeout=10)
        try:
            c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield c
            c.commit()
        except BaseException:
            c.rollback();raise
        finally:c.close()

    def stage(self,locale,revision,copy):
        if locale not in self.reviewers:raise ValueError('Unknown locale.')
        if not isinstance(copy,dict):raise ValueError('Copy must be a JSON object.')
        issues=validate(copy)
        payload=json.dumps(copy,ensure_ascii=False,sort_keys=True,allow_nan=False)
        if len(payload)>3500:raise ValueError('Copy is too large.')
        with self.db(True) as c:
            old=c.execute('SELECT rev,payload FROM copies WHERE locale=?',(locale,)).fetchone()
            current=old[0] if old else 0
            if current!=revision:raise ValueError('Stale locale revision.')
            if old and old[1]==payload:return f'{locale} r{revision} unchanged.'
            c.execute('INSERT OR REPLACE INTO copies VALUES(?,?,?,?)',(locale,revision+1,payload,json.dumps(issues)))
        state='blocked: '+' '.join(issues) if issues else 'placeholder checks passed; review pending.'
        return f'{locale} r{revision+1} staged · {state}'

    def _access(self,user,locale):
        if user not in self.reviewers.get(locale,()):raise ValueError('No access to this locale.')

    def preview(self,user,locale):
        self._access(user,locale)
        with self.db() as c:
            row=c.execute('SELECT rev,payload,issues FROM copies WHERE locale=?',(locale,)).fetchone()
            if not row:return 'No version staged.'
            rev,payload,issues=row;messages=json.loads(issues)
            if messages:return f'{locale} r{rev} blocked: '+ ' '.join(messages)
            copy=json.loads(payload); sample=SYNTHETIC[locale]
            return f'{locale} r{rev} · synthetic preview\n'+copy['title'].format_map(sample)+'\n'+copy['body'].format_map(sample)

    def ack(self,user,locale,revision):
        self._access(user,locale)
        with self.db(True) as c:
            row=c.execute('SELECT rev,issues FROM copies WHERE locale=?',(locale,)).fetchone()
            if not row or row[0]!=revision:raise ValueError('Stale locale revision.')
            if json.loads(row[1]):raise ValueError('Placeholder checks still block this version.')
            inserted=c.execute('INSERT OR IGNORE INTO acknowledgments VALUES(?,?,?)',(locale,revision,user)).rowcount
            present={row[0] for row in c.execute('SELECT reviewer FROM acknowledgments WHERE locale=? AND rev=?',(locale,revision))}
            denominator=len(self.reviewers[locale]);count=len(present & self.reviewers[locale])
        return f'{locale} r{revision} · {"acknowledged" if inserted else "already acknowledged"} · {count}/{denominator}'

    def status(self):
        tally=Counter()
        with self.db() as c:
            for locale,reviewers in self.reviewers.items():
                current=c.execute('SELECT rev,issues FROM copies WHERE locale=?',(locale,)).fetchone()
                if not current:tally['missing']+=1;continue
                if json.loads(current[1]):tally['blocked']+=1;continue
                present={row[0] for row in c.execute('SELECT reviewer FROM acknowledgments WHERE locale=? AND rev=?',(locale,current[0]))}
                tally['ready' if reviewers<=present else 'pending']+=1
        total=len(self.reviewers)
        return f'Locale rollout: {tally["ready"]}/{total} ready\nPending: {tally["pending"]} · Blocked: {tally["blocked"]} · Not staged: {tally["missing"]}'


def build(board,coordinators,observers,request,updates_request):
    reviewers=set().union(*board.reviewers.values())
    if coordinators & observers or reviewers & (coordinators|observers):raise ValueError('Demo roles must be disjoint.')
    app=ApplicationBuilder().token('000000:local-synthetic-rollout').request(request).get_updates_request(updates_request).build()

    def handler(command,allowed,nargs):
        async def run(update,context):
            user=update.effective_user.id
            if user not in allowed:return
            m=update.effective_message
            try:
                args=m.text.split(maxsplit=3)[1:] if command=='stage' else (context.args or [])
                if len(args)!=nargs:raise ValueError(f'Invalid arguments for /{command}.')
                if command=='stage':
                    def reject_constant(_):raise ValueError('Copy JSON requires finite numbers.')
                    def unique_pairs(items):
                        result={}
                        for key,value in items:
                            if key in result:raise ValueError('Copy JSON repeats a key.')
                            result[key]=value
                        return result
                    copy=json.loads(args[2],parse_constant=reject_constant,object_pairs_hook=unique_pairs)
                    message=board.stage(args[0],int(args[1]),copy)
                elif command=='preview':message=board.preview(user,args[0])
                elif command=='ack':message=board.ack(user,args[0],int(args[1]))
                else:message=board.status()
            except (ValueError,OverflowError) as err:
                message='Cannot apply: '+str(err)
            await m.reply_text(message)
        app.add_handler(CommandHandler(command,run,filters=filters.ChatType.PRIVATE))
    handler('stage',coordinators,3);handler('preview',reviewers,1);handler('ack',reviewers,2);handler('status',coordinators|observers,0)
    return app
