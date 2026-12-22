# Telegram Shift Capacity Planner

A Python Telegram Bot example for reserving capacity units against named shifts. Unlike a handoff ledger, it tracks multiple requests and a finite unit total. The sample uses synthetic IDs, a local SQLite file and an in-process bot request fixture. It does not run a service or send messages to Telegram.

| Role | Commands |
| --- | --- |
| Coordinator | `/capacity EVE 0 3` creates a three-unit shift at r1. `/capacity EVE 4 5` sets a new cap at exact revision 4, never below approved usage. `/approve EVE 802 3` approves worker 802's pending request at revision 3. `/shift EVE` includes up to 20 pending requests. |
| Worker scoped to EVE | `/request EVE 2` requests or changes pending units. `/release EVE 4` removes the worker's own request at revision 4, returning approved units if present. `/shift EVE` shows occupancy and only that worker's own request. |
| Observer | `/shift EVE` shows capacity, occupancy and revision only. |

No automatic retries or notifications. A stale decision doesn't apply, and a fresh decision still requires enough room. Failed approvals leave the request pending. The SQLite write transaction checks revision and remaining capacity together, so two exact-revision approvals cannot overbook. Roles and shift memberships are explicit fixture inputs; keep the local database private. This is a single-process example, not a live staff deployment.

```sh
python -m pip install -e .
python -m unittest -v test_shift_capacity_planner
python test_shift_capacity_planner.py --demo ./shift-capacity-demo
```

The demo writes `reserve.html`, `release.html` and `transcript.json` from actual command replies.
