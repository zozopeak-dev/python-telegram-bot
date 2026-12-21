# Telegram Catalog Import Preview

Validate a small CSV batch against a supplied catalog snapshot, route it to one independent reviewer, and export approved changes as a preview. No command writes to a catalog or creates inventory. The demonstration's catalog is invented and in memory.

Open a private chat. The configured owner opens a batch for a configured reviewer:

```text
/batch spring-stock 802
```

Paste the command and CSV into **one** message, with the header on the next line:

```text
/uploadcsv 1
sku,title,stock
A-100,Amber lamp,3
A-200,Blue lamp,9
A-300,Oak table,2
```

`/preview 1` lists adds, updates, unchanged rows and blocking validation issues. Existing inventory is compared only to the supplied snapshot. Input SKUs are normalized to uppercase; exact repeated rows and conflicting values for the same key are separate blockers. Titles are checked for empty values, control characters and leading spreadsheet formula markers. Stock must be a whole number from 0 to 999999. Up to 25 rows and 3000 characters can be validated at once; a preview must contain no more than 12 rows to be approved so the reviewer can inspect every row in chat.

Only the assigned reviewer can `/approve 1 1` and then `/export 1 1`. The second number is the exact current revision. A preview with no changes needs no approval. If more than 12 rows need review, split the submission before seeking approval. A changed CSV invalidates prior approval; identical normalized output does not increment the revision. Export skips unchanged rows and includes operation, SKU, title and stock. The SQLite database carries private preview content and participant IDs. Keep it local and use synthetic values for demos.

## Reproduce the trial

With Python 3.11 or newer from the feature branch:

```sh
python -m pip install -e .
python -m unittest -v test_catalog_import_preview
python test_catalog_import_preview.py --demo ./catalog-preview-demo
```

Open the three HTML transcripts. They show actual handlers running against a simulated Bot API: duplicate and conflicting rows blocked, stale and unassigned review denied, and a clean update/add exported without posting inventory.
