# Telegram QA Retest Queue

An example for `python-telegram-bot` that records severity, routes fixes through a lead, assigns an independent retester, and closes a defect only when the assigned tester passes the current round. Failed tests reopen the issue. A previous round's decision cannot close a later round. The queue orders critical, major and minor cases in that order.

## Run the offline trial

From the repository root with Python 3.11 or newer:

```sh
python -m pip install -e .
python -m unittest -v test_qa_retest_queue
python test_qa_retest_queue.py --demo ./qa-retest-demo
```

Open `private.html`, `retest.html` and `closeout.html` in that directory. The trial injects fake Bot API transports into real Telegram handlers: no token, bot account or live messages. The trial database is temporary.

| Role | Commands | Purpose |
| --- | --- | --- |
| Reporter | `/report critical Example defect` | Create a case requiring a routed fix |
| Lead | `/route 1 503`, `/assign 1 1 504` | Route to a fixer, then assign a tester other than the reporter or fixer |
| Fixer | `/fixed 1 1 PATCH-A` | Submit an evidence reference for the next round |
| Assigned tester | `/verify 1 1 fail QA-FAIL` | Record a failure and reopen; `pass` closes the current round |
| Authorized participants | `/status 1`, `/queue` | View only cases within their role and participation; queue shows up to 20 |
| Lead | `/export` | Download closed case IDs, severity and round count only |

Internal evidence references are short identifiers, not URLs or attachments. The store holds private titles, role IDs and reference history; keep the database local and access restricted. CSV excludes those fields and open cases. The example sends no outbound assignment notifications and includes no live deployment or role provisioning. The demonstration uses deliberately synthetic names and IDs.
