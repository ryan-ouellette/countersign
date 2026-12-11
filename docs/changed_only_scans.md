# How changed-only scans work

This page is for the Power BI admin who sets up Countersign's scan of the Power BI Service. It explains, without
code, what a changed-only scan does and why it works the way it does. The commands are at the end.

## In two sentences

A **full scan** reads every workspace in your tenant. A **changed-only scan** asks Power BI which workspaces changed
since the last scan, reads only those, and fits them into a complete copy of the last scan.

Either way you end up with one complete picture of the tenant, saved on your computer.

## An example day

A made-up tenant with three workspaces: A, B and C. Times are UTC.

| Time | What happens |
|---|---|
| 09:00 | **Full scan.** Countersign reads A, B and C and saves the result. |
| 09:20 | Someone renames a report in workspace B. |
| 10:00 | **Changed-only scan.** Countersign asks Power BI: "Which workspaces changed since 08:30?" Power BI says: B. Countersign reads B only, takes the 09:00 copy, swaps in the new B, keeps A and C as they were, and saves the result as a new complete copy. |
| 11:00 | **Changed-only scan.** Nothing changed since 09:30. Countersign signs in, asks two questions, reads nothing and saves a copy that says so. |
| 09:00 the next day | A full scan is due again (24 hours have passed), so Countersign reads every workspace. |

If workspace C had been deleted, the 10:00 scan would have dropped C from the copy. If a new workspace D had
appeared, it would have been read even if Power BI didn't list it as changed.

## Why each scan builds on the last one

Every saved scan is complete on its own: you never have to put pieces together. A changed-only scan is the last scan
with the changed workspaces replaced whole and the deleted ones removed. Nothing is added up across runs, and the
totals (workspaces, semantic models, reports, people) are counted again from the new copy every time.

Because of that, a changed-only scan needs an earlier scan **of the same tenant, with the same settings**, to build
on. When there isn't one, it does a full scan and says why.

## Why "30 minutes before"

Microsoft says a change can take up to 30 minutes to show up as "modified". So a change made just before the last
scan started might not have been in that scan, and might only show up now, stamped with an earlier time.

Countersign therefore asks "what changed since **30 minutes before the last scan started**?" The cost is that a
workspace is sometimes read twice. The benefit is that a change is never missed. For the same reason, if the last scan
started less than 30 minutes ago, a changed-only scan does nothing and tells you when to run it again.

A full scan isn't affected by this delay: it reads every workspace as it is now. On the trial tenant on Dec 9, 2026,
a full scan saw role and member changes within a minute or two.

All of these times come from **Microsoft's clock** (the time Power BI reports when Countersign signs in), not your
computer's. If your computer's clock is wrong, nothing goes wrong.

## The two "modified" questions

Each changed-only scan asks Power BI's "modified workspaces" question twice:

1. **Without a date**: "List every workspace today." This shows new workspaces and the ones that were deleted (or
   became personal or inactive), which the second question doesn't report.
2. **With a date**: "Which workspaces changed since this time?"

If nothing changed, that's all: three calls in total, counting the sign-in.

## The daily full scan

Microsoft doesn't say exactly what counts as "modified". Some changes, such as who has access to a workspace, may not
count. So a changed-only scan turns itself into a full scan when the last full scan is old enough. The setting is
`service_scan.full_scan_every_hours` in `governance/organization.yml` (24 by default, from 1 to 720). The scan's
summary says why it was a full scan.

## When a workspace can't be read

If Power BI is busy or a workspace fails to scan, Countersign keeps the **old copy** of that workspace and marks it
**stale**. The whole scan then counts as **incomplete**, and no check uses it until a later scan reads that workspace
again (the next run tries it whether or not it changed). Old information is never shown as current.

## Power BI's call limits

Power BI limits how often each question can be asked. Countersign stays 10% under each limit and waits rather than
go over it.

| Question | Power BI's limit | Countersign's budget | One hourly changed-only scan uses |
|---|---|---|---|
| Which workspaces changed ("modified") | 30 an hour | 27 an hour | 2 |
| Start a scan of up to 100 workspaces ("getInfo") | 500 an hour, 16 at once | 450 an hour, 16 at once | 1 per 100 changed workspaces, none if nothing changed |
| Is the scan done yet ("scanStatus") | 10,000 an hour | 9,000 an hour | 1 or 2 per scan, every 30 seconds |
| Fetch the result ("scanResult") | 500 an hour | 450 an hour | 1 per scan |

Scans you ran in the last hour count against the same budget.

## What it never does

- It never changes anything in Power BI: it only reads.
- It never reads your data (rows), only metadata: workspaces, semantic models, tables, columns, measures, reports and
  who has access.
- Nothing from a scan is ever sent to AI. People's names, emails and IDs are classified restricted.
- It only reaches your tenant when you ask it to (`--live`); the checks Countersign runs on itself
  (`run_pipeline.ps1`, CI) never do.

## The commands

Run these from the Countersign folder:

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --live
```

A full scan of the real tenant.

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --changed --dry-run
```

What a changed-only scan would do: the scan it would build on, the date it would ask about, and every call, without
making any.

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --changed --live
```

A changed-only scan of the real tenant.

The setup checklist is `docs/setup/powerbi-trial-tenant.md`; the design is `docs/plans/service_scan_changed.md`.
