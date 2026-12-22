# Localization rollout checklist

Offline python-telegram-bot example: stages synthetic translated copy, validates placeholder names and counts, previews allowed locales, and records distinct exact-version acknowledgments in SQLite. This does not translate, send actual Telegram messages, or release anything.

```sh
pip install python-telegram-bot
python -m unittest -v test_localization_rollout_checklist
python test_localization_rollout_checklist.py --demo ./rollout-trial
```

The coordinator stages an exact expected revision: `/stage ar 0 {"title":"مرحباً {name}","body":"يبدأ إطلاق {name} في {date}."}`. Revision 0 means unstaged. Each real change creates a new version; identical copy does not. The title needs one `{name}` and the body one `{name}` and one `{date}`. Escaped braces are allowed, but attributes, conversions, format specs and malformed/duplicate JSON cannot be used to change validation. Invalid copy is visible only as validation issues and cannot be acknowledged. This checks placeholders, not the quality or meaning of a translation.

An authorized locale reviewer uses `/preview ar` for a fixed synthetic preview and `/ack ar 1` for an exact current version. A duplicate never increases progress. An edit makes old acknowledgments ineligible and stale commands are refused. `/status` is observer/coordinator aggregate only and includes no locale names, translations or users. Demo allowlists use distinct roles; group chats and unlisted users receive no response. The test transport is local and the demo token is not a credential.
