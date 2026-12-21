# Telegram Release Evidence Checklist

Use a private, typed checklist to collect the evidence needed for an internal release closeout. The configured policy assigns a reviewer to each required item type. Owners submit references, only the assigned reviewer can decide, and a different release lead locks the closeout only after every current item is approved. A new reference invalidates approval for that item, not its neighbors.

| Role | Command | What it does |
| --- | --- | --- |
| Release owner | `/release demo-web` | Open a release with the configured required items |
| Release owner | `/evidence 1 qa QA-A1` | Attach a short reference with the correct item prefix |
| Owner or assigned reviewer | `/item 1 qa` | Read a private reference and its current rejection reason, if any |
| Assigned reviewer | `/decide 1 qa 1 reject \|\| Add both test runs.` | Reject one item revision with a reason |
| Assigned reviewer | `/decide 1 qa 2 approve` | Approve a replacement only at its current revision |
| Authorized participant | `/status 1` | Check the generation and item states without references |
| Lead | `/closeout 1 3` | Lock generation 3 only if every required item is approved |
| Lead | `/export 1` | Export the redacted closed checklist |

The example accepts short internal identifiers, never URLs, tokens, attachments, or live files. A reference does not prove the evidence exists or is sufficient; the reviewer makes that decision. It is not a deployment system. CSV contains only release ID, generation, item type and approved revision. SQLite retains private references, current rejection reasons and participant IDs for the example. Do not commit the database or put real private data in a public trial.

## Reproduce the offline trial

From the feature branch with Python 3.11 or newer:

```sh
python -m pip install -e .
python -m unittest -v test_release_evidence_checklist
python test_release_evidence_checklist.py --demo ./evidence-demo
```

Open `intake.html`, `revision.html` and `closeout.html`. The trial uses real Python Telegram Bot handlers with an in-process simulated Bot API, and never sends live messages or posts a release.
