# Training Checklist Queue (offline)

This python-telegram-bot example runs with in-process fake requests and invented cohorts. It does not connect to Telegram or send anything to real trainees. The SQLite app tracks one current plan per cohort, exactly two configured trainees per cohort, per-trainee module progress, and separate acknowledgement after all modules are done.

```sh
pip install python-telegram-bot
python -m unittest -v test_training_checklist_queue
python test_training_checklist_queue.py --demo ./training-trial
```

* Coordinator publishes `/publish FIELD SAFETY TOOLS`.
* An assigned trainee sees only their own `/mine FIELD`, records `/done FIELD 1 SAFETY`, and uses `/ack FIELD 1` after every module is complete.
* A distinct lead sees aggregate waiting/completed counts using `/totals`, without cohort IDs, module names or attendee data.

A changed module set starts a new revision with no reused progress. A reordered identical set does not reset progress. Acknowledgements are unique to each trainee and exact revision. Duplicate recording does not inflate counts; old revision commands cannot affect a new checklist. Outside-cohort commands reveal no checklist contents, and group chats get no response. Configure fixed in-process rosters for each synthetic trial; this is not a production training system or proof anyone attended a training.
