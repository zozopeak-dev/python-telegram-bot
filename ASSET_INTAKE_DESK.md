# Telegram Asset Intake Desk

Register asset metadata in a private review queue. Hosts configure approved submitters and reviewer routes for video, audio, captions and images. Intake checks filename extension against declared type, rejects duplicate case-insensitive references, and stores only a simple filename, declared size and private workflow state. It never downloads, opens or uploads the named media.

```text
/intake reel-a caption intro.vtt 1830
/queue caption
/claim 1
/view 1
/approve 1
/export caption
```

An assigned reviewer can also `/reject ID REASON`; the submitter sees the reason in `/mine`. Submitters cannot claim their own intake, which is omitted from their reviewer queue. An assigned reviewer can reopen the metadata using `/view ID`. Reviewers only list, claim or export their configured types. A private export lists approved references, kinds, filenames and declared sizes for the chosen route, not reviewer or submitter IDs, notes, pending assets or actual files. Filenames and references can themselves be sensitive; use private storage for any real queue. Extension validation is not content, integrity or MIME verification. A rejected reference remains reserved. The demo has no polling entry point and needs no actual bot token.

```sh
python -m pip install -e .
python -m unittest -v asset_intake_desk_test.py
python asset_intake_desk_test.py --demo /tmp/asset-intake-demo
```

Tests drive the real Python Telegram Bot 22.8 handlers against a fake API. The three transcripts show mismatch/duplicate denial, routing and approval, and approved-only metadata export. Tests also cover competing submissions and claims. Upstream GPL-3.0 retained.
