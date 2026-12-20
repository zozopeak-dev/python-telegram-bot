# Telegram Handoff Signoff

A private checklist and versioned review example for Python Telegram Bot. A configured owner creates a delivery batch and sets each checklist item to `pending`, `blocked` or `ready`; an independent reviewer signs the exact ready revision. Updates after signing reopen the batch and invalidate export until a new signoff. A repeated status update is a no-op. Shared batch keys cannot be duplicated. There is no polling entry point or publication channel.

```text
/batch film audio,captions
/set 1 audio ready
/set 1 captions ready
/show 1
/sign 1 3
/export 1
```

The bot accepts configured owners and reviewers in private chats only. Reviewers can inspect all batches, owners their own. `/export` sends a redacted CSV to the requesting reviewer only, and only if the current revision is signed. It contains the generated batch ID, signed revision, item count and status, without checklist labels, batch keys or user IDs. It cannot revoke copies previously exported. Keep the local SQLite store private; it retains actor IDs and a revision history. Checklist keys are labels, not evidence of media correctness. This example does not upload media or send a channel post.

```sh
python -m pip install -e .
python -m unittest -v handoff_signoff_test.py
python handoff_signoff_test.py --demo /tmp/handoff-signoff-demo
```

The three HTML transcripts come from real PTB handlers with a mock API: blocked item, successful signoff and export, and reopened export denial. The tests also check duplicate keys and simultaneous sign attempts. Tested with Python Telegram Bot 22.8. The upstream GPL-3.0 license is retained.
