# Review Quorum Desk

Offline Python Telegram Bot example. Each item has an owner and disjoint reviewer categories, each with its own threshold. A reviewer can only record their own decision for the current revision. An absence never reduces the threshold; changing an approval to absent may revoke quorum. Starting a new revision leaves prior vote records behind and starts at zero. Quorum is a view of these review records, not release authorization.

```text
/quorum BUILD-7
/vote BUILD-7 1 approve
/vote BUILD-7 1 absent
/revise BUILD-7 1 BUILD-NEW
/quorumtotals
```

The test sends synthetic updates to the real command handlers through fake Bot API adapters. The observer gets aggregate counts only. Nothing connects to Telegram. Scope configuration is a fixed fixture, not editable through bot commands; for production, review identity enrollment and persistence separately.

```sh
python -m pip install -e .
python -m unittest -v test_review_quorum_desk
python test_review_quorum_desk.py --demo /tmp/quorum-demo
```
