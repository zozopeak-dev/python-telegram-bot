# Telegram Localized Release Review

Gate a release on an entire required locale matrix, rather than signing off one text at a time. Each lane has a configured primary and backup reviewer. The lead can hand a pending lane to its backup; the previous reviewer then loses that lane's review and copy access. Leads and the author can view the full matrix. Reviewers see only their currently assigned lanes. Roles must be configured before use, and each release snapshots its routes when opened.

## Offline walkthrough

From the repository root with Python 3.11 or newer:

```sh
python -m pip install -e .
python -m unittest -v test_localized_release_review
python test_localized_release_review.py --demo ./localized-release-demo
```

Open `coverage.html`, `revision.html` and `freeze.html`. The trial drives real Python Telegram Bot handlers using a simulated Bot API and invented Arabic/French copy, without a token, login, or live Telegram messages.

| Role | Example | Effect |
| --- | --- | --- |
| Author | `/release spring-demo ar fr` | Open a release requiring both locales |
| Author | `/copy 1 ar \|\| شاهد معاينة الإصدار.` | Submit a new Arabic revision |
| Assigned reviewer | `/view 1 ar` | Read the current copy and any private feedback |
| Lead | `/handoff 1 ar` | Route a pending decision to the locale's backup |
| Assigned reviewer | `/review 1 ar 1 reject \|\| Use a clearer action.` | Request changes with a reason |
| Assigned reviewer | `/review 1 ar 2 approve` | Approve only revision 2 |
| Participant | `/matrix 1` | Show current revision, approval and routing status in the participant's scope |
| Lead | `/freeze 1 3` | Freeze matrix version 3 only if every required current revision is approved |
| Lead | `/export 1` | Download release ID, matrix version, locale and approved revision only |

A revised locale invalidates just its own approval. It does not disturb other locales, and no copy can change after the release has been frozen. Freeze does not publish anything; start a new release for later changes. The CSV omits copy, rejection reasons and Telegram IDs. The SQLite database contains those private fields and should not be committed, shared or used for production data in this example.
