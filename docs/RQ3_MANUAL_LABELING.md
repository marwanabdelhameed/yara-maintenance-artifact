# Manual commit-intent labeling (RQ4)

Table VII and Sections III-F and IV-D use **manual** thematic coding of each commit (message first, diff when the message is insufficient), not automated classifiers.

## Sample

100 rule-touching commits drawn at random (seed 0, at most 10 per repository) from a 1,442-commit
frame across 15 repositories. Sample: `data/annotations/round2/validation_task_100.jsonl`
(100 rows: commit_sha, repo, message, example_rule, date, rules_touched) and
`validation_task_100.frame.json` (the sampling frame's per-repository counts). Drawn by
`scripts/annotation/sample_commits.py`; that script's frame input (an automation census) is not shipped, so the sampling result above, not a re-run, is
what a replicator uses.

## Labels

| Label | Use when |
|---|---|
| Malware Evolution | adds or updates detection for new samples, variants or families; broadens what the rule catches |
| False Positive Suppression | removes or narrows strings or conditions so the rule stops matching clean files |
| Optimization | changes made for scan speed or engine efficiency |
| Refactoring | rename, reorder, cleanup, metadata, references, comments, formatting; what the rule catches is unchanged |
| Unknown | neither the message nor the diff says |

## Protocol

- **Workbook**: two blind copies of the same 100-row sheet, one per coder —
  `data/annotations/round2/intent-annotation-100-commits-coder-a.xlsx` and `...-coder-b.xlsx`,
  built by `scripts/annotation/build_intent_sheet.py`. Each row names its diff file in `commits/`
  (100 `.diff` files, one per sampled commit, fetched by `scripts/annotation/fetch_commit_diffs.py`)
  and the Instructions sheet carries the five labels above plus a decision tree: read the commit
  message first, fall back to reading the diff, and for a large diff read the first three changed
  rules. See `data/annotations/round2/README.md` for the coder-facing instructions.
- **Decision tree**: message keywords first ("false positive"/"FP"/"whitelist" -> False Positive
  Suppression; "new sample"/"variant"/"family"/"coverage" -> Malware Evolution; "performance"/
  "speed"/"optimize" -> Optimization; "rename"/"reorder"/"cleanup"/"metadata" -> Refactoring); if
  the message says nothing useful, read the diff (meta/comments only -> Refactoring; strings or
  conditions narrowed -> False Positive Suppression; strings or conditions broadened -> Malware
  Evolution; logic rearranged with the same catches -> Refactoring; regex replaced by literals or a
  cheap check moved earlier -> Optimization; still unclear after two minutes -> Unknown).
- **Scorer**: `scripts/annotation/score_intent_sheets.py` computes Cohen's kappa between the two
  coders on the primary intent, per-label kappa, exact label-set agreement, and lists disagreements
  for adjudication.

## Final labels and adjudication

Two coders independently labeled the 100 commits, one primary intent and an optional secondary
intent per commit (`data/annotations/round2/coder-A.xlsx`, `coder-B.xlsx`; the codebook the
Instructions sheet carries is also shipped as `data/annotations/round2/codebook.md`). Agreement on
the primary intent: Cohen's kappa 0.525 (moderate), PABAK 0.360, computed by
`scripts/rerun/human_kappa.py`:

```
python scripts/rerun/human_kappa.py --a data/annotations/round2/coder-A.xlsx \
    --b data/annotations/round2/coder-B.xlsx --out outputs/rerun/human-kappa.md
```

The 32 disagreements were adjudicated against the codebook; the 68 agreed commits keep their
shared label. The adjudicated labels are shipped as `data/annotations/round2/adjudicated.xlsx`
(same layout as the coder workbooks), and every RQ4 number the paper reports uses them.

Re-derive the paper's numbers from the adjudicated labels (commit grain, then record grain):

```
python scripts/rerun/rq3_100.py --labels data/annotations/round2/adjudicated.xlsx \
    --out-stem rerun-rq3-100-adjudicated
python scripts/rerun/rq3_100_records.py --labels data/annotations/round2/adjudicated.xlsx \
    --out-stem rq3-100-records-adjudicated
```

Both scripts also need `data/processed/rule_revision_index_dedup.jsonl` and
`rules_metrics_deltas_fixed.jsonl`; `rq3_100_records.py` additionally needs
`rules_dataset_evolution.jsonl` for the Refactoring-subtype join. None of the three is shipped as a raw file in
this repository; two restore from `data/large/` and the index is rebuilt (see `DATA.md`); with them in place, the two commands reproduce
`outputs/rerun/rerun-rq3-100-adjudicated.md/.json` and `outputs/rerun/rq3-100-records-adjudicated.md/.json`,
both shipped.

## Refactoring subtypes

`scripts/analysis/rq2_refactoring_subtypes.py` splits the records tagged Refactoring in `data/processed/rq2_intent_classification.jsonl` into subtypes. No table or number in the paper uses it.
