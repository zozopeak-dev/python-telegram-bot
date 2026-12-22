# Release Readiness Board (offline)

This python-telegram-bot example connects its actual command handlers to a fake Bot API in process. It does not deploy releases, poll Telegram, or send real messages. The SQLite board stores one release's check IDs, synthetic owners, dependency edges, check results and exact-revision sign-off.

```sh
pip install python-telegram-bot
python -m unittest -v test_release_readiness_board
python test_release_readiness_board.py --demo ./readiness-trial
```

The coordinator uses `/define QA TEAM-A` and `/define DOC TEAM-B QA`. Define prerequisites first. A cycle is refused without changing the board. Owners use `/mine` and `/check QA 2 pass` or `/check QA 2 open`; results on the wrong revision or owner are refused. A passing check can still be blocked by a prerequisite. The coordinator can change assignment or dependency edges; that check returns to open. Every actual change advances the board revision and clears sign-off. Identical actions do not create revisions.

A separate reviewer uses `/signoff 4` after all checks are ready. `/deps` gives reviewers, coordinators and observers the counts of ready/open/blocked checks and sign-off status without check IDs, dependency names or assignees. Owners see only their own checks and inferred readiness; private synthetic roles are disjoint and no one gets a response in group chats. This is a local demo rather than a production access model or release-control system.
