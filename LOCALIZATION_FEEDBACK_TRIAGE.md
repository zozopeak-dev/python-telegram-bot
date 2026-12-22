# Telegram Localization Feedback Triage

A private-chat example for routing localization review notes. The operator configures locale-to-reviewer ID sets, author IDs and leads. No automatic notifications or language detection are included. All state is stored in local SQLite; protect the file and any bot token outside source control.

- `/note AR-1 ar blocker عنوان ناقص` stages a note for a configured locale; severities are `blocker`, `major`, or `minor`. A note is one short line (up to 200 characters). The same author can update text/severity, not the locale. An edit increments the revision and reopens a resolved note; resubmitting identical content does not reopen it.
- `/queue ar` lists open notes for that locale in severity order for its assigned reviewers only. An author can see the queue only if separately assigned to that locale.
- `/resolve AR-1 2` requires the current revision and an assigned reviewer other than the author. Concurrent writes are serialized.
- `/totals` returns open/resolved counts only to configured leads. No codes or note text are included.

Run the synthetic, offline Bot API trial:

```sh
python -m pip install -e .
python -m unittest -v test_localization_feedback_triage
python test_localization_feedback_triage.py --demo ./triage-demo
```

Open `queue.html` and `resolve.html`. There are no deployment steps or real messages in this trial.
