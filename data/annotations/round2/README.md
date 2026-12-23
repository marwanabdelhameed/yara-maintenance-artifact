# Intent annotation: 100 commits, two coders

1. Open your workbook: `intent-annotation-100-commits-coder-a.xlsx` or
   `intent-annotation-100-commits-coder-b.xlsx`.
2. Read the Instructions sheet. It has the five labels and a decision tree: message first, then the diff.
3. Commits sheet, each of the 100 rows: read the message (column E); open the diff named in column J
   (folder `commits/`, one `.diff` per row, colored in VS Code); pick one primary intent in column H.
   Column I: a second intent only if clearly present. Column K: free note.
4. Save. Send the file back.

Time: about two minutes per row, 3.5 hours in total. Do it in sittings; rows are independent.

What the 100 are: a random sample of rule-touching commits drawn at random (seed 0, at most 10 per
repository) from a 1,442-commit frame across 15 repositories. Frame and
per-repository counts: `validation_task_100.frame.json`. Drawn by
`scripts/annotation/sample_commits.py` (that script's frame input is an external input listed in
`DATA.md` rather than shipped in this package; see its module docstring — the sampling RESULT
below is what a replicator needs).

| Label | Use when |
|---|---|
| Malware Evolution | adds or updates detection for new samples, variants, families; broadens what is caught |
| False Positive Suppression | removes or narrows strings or conditions so the rule stops matching clean files |
| Optimization | scan speed or engine efficiency |
| Refactoring | rename, reorder, cleanup, metadata, references, formatting; what is caught is unchanged |
| Unknown | neither the message nor the diff says |

Scoring, after both files are back (from the package root):

```
python scripts/annotation/score_intent_sheets.py \
    --a data/annotations/round2/intent-annotation-100-commits-coder-a.xlsx \
    --b data/annotations/round2/intent-annotation-100-commits-coder-b.xlsx
```

Prints kappa between the two coders on the primary intent, per-label kappa, and the disagreements to
adjudicate together.
