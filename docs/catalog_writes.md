# Writing signed text into the catalog

You sign what a metric's fields should say, and Countersign writes exactly that into the catalog. Nothing else gets in: AI can't
sign or write, and Countersign never sets a status, never renames a metric and never deletes one.

This works for a public catalog and public Power BI models for now, because signed text is kept in git. The plan is
`docs/plans/catalog_writes.md`.

## What can be signed

One **catalog entry** per metric, holding one or more of these fields:

| Field | Where the text can come from |
|---|---|
| `description` | a signed dbt metric, a signed Power BI measure's description, or typed by you |
| `numerator`, `denominator`, `data_source` | a signed dbt metric, or typed by you |
| `exclusion_rules` | typed by you |

Who may sign: an owner of a Power BI model (in `model_source.folders`) that the catalog lists for the metric. If there is no such model,
nobody can sign for that metric yet.

## The steps

**1. Read the catalog.** Everything below compares with the newest read, and a read older than a day isn't used.

```powershell
python scripts\scan_catalog.py --read --live
```

**2. Prepare an entry.** This copies signed text into a file in `drafts/catalog/`, which git ignores.

```powershell
python scripts\review_catalog.py prepare MET-0003 --field description --from-dbt candidates_targeted
```

Use `--from-measure "<item ID>"` for a measure's description. Use `--typed` to write it yourself: the file starts with what the catalog
holds now. If you change copied text, set its `from:` to `typed`. To add a field, run `prepare` again; the fields already there stay.

**3. Look at it** beside what the catalog holds now.

```powershell
python scripts\review_catalog.py review MET-0003
```

After editing the file, run `check` in place of `review`. To turn an entry down, run `reject MET-0003 --reason "why"`; the file is kept in a
`rejected` folder.

**4. Sign it.**

```powershell
python scripts\sign.py sign --catalog MET-0003 --signer <your signer ID>
```

For many at once, use `sign --batch --kind catalog-entry --signer <your signer ID>`. A batch leaves out anything that needs a closer look,
such as a typed text that states a figure, or a retired metric. Add one back with `--include MET-0003`.

**5. See what would be written.** This is a dry run: nothing is sent, and no token is needed.

```powershell
python scripts\apply_catalog.py
```

**6. Write it.** Set up the writer bot first (`docs/setup/openmetadata-local.md`, step 12). The command shows the changes again and asks you
to type the number of metrics.

```powershell
python scripts\apply_catalog.py --write
```

**7. Read the catalog again** (step 1). Until then the entries show "not checked", because the newest read is older than the write.

## What happens during a write

Each metric is handled on its own: read it, compare, save the old values, write, read it again, log it.

| What you see | Meaning |
|---|---|
| written | the catalog now holds exactly what you signed |
| refused | the metric changed since the changes were shown to you. It is left alone and the others go on. Read the catalog again |
| not written | the catalog said no, or couldn't be reached. Nothing changed there, and the run stops |
| not known | no answer came and the metric couldn't be read back. The run stops. Read the catalog to find out |
| written, but not as signed | the catalog stored something else. The run stops. Look at the metric there |

A write is never sent twice. What was done before a stop stays done.

**The status.** If the catalog changes a metric's status by itself after a write, Countersign says so. Submitting a metric for
approval is yours to do, in the catalog.

## Is it signed, and is it there?

```powershell
python scripts\sign.py status --kind catalog
```

| Status | Meaning | What to do |
|---|---|---|
| `SIGNED, IN CATALOG` | the catalog holds every signed value | nothing |
| `SIGNED, NOT IN CATALOG YET` | signed, and not written, or undone since | run `apply_catalog.py` |
| `CHANGED IN CATALOG` | someone changed it there after Countersign wrote it | sign the new text, or put yours back with `--include` |
| `REVOKED` | you withdrew it. The text stays in the catalog | change it there if it is wrong |
| `NOT CHECKED` | Countersign can't tell, and says why | do what the reason says |

Only `SIGNED, IN CATALOG` counts. If the text's source changes later (the dbt metric, say), the entry stays signed and shows a note.
The same result is in `scan_catalog.py --checks` as `catalog.entry.held`, and in counts on the Status screen.

## Undo

```powershell
python scripts\apply_catalog.py --backups
```

```powershell
python scripts\apply_catalog.py --undo <backup ID>
```

The second is a dry run. Add `--write` to do it, and `--item MET-0004` for one metric only. An undo needs a catalog read made after the
write. It puts back the old values, and empties a field that was empty before. A field someone has changed since is left alone.

An undo doesn't touch your signature. The entry shows "not in the catalog yet", and isn't written again unless you name it with
`--include MET-0004`.

## What is kept

| Where | What | In git? |
|---|---|---|
| `governance/signoffs.jsonl`, `governance/signed/` | your signature and the signed text | yes |
| `governance/catalog_writes.jsonl` | each write: when, which metric IDs, your signer ID, and hashes of the old and new values. Never a text or a name | yes |
| `backups/catalog/` | the old values, for undo. The newest 20 are kept (`catalog.writeback.keep_backups`) | no |

## When nothing is written

Every write stops before it starts when:

- `catalog.writeback.enabled` is false, or Countersign runs in CI or offline;
- the read is missing, old, incomplete or of the made-up catalog;
- the catalog isn't public;
- the ledger has a problem, or changed while you were reading;
- the writer bot has more or fewer rights than step 12 of the setup lists.

One metric is left out, with the reason, when its signature was revoked, its text no longer passes the rules, the rubric changed since it
was signed, or you neither signed it nor own its model.
