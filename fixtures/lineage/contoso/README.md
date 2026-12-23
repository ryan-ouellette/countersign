# Contoso lineage records (made up)

What `scripts/scan_lineage.py` reads beside the made-up Power BI models (`contoso.example`; every name and value is invented).

| File | What it proves |
|---|---|
| `manifest.json` | a small dbt manifest: `dbo.Orders` and the `mart` tables are built; `dbo.Returns` and `dbo.Customer` aren't, so they end broken chains |
| `load_log.jsonl` | which file was loaded into each `landing` table |
| `Contoso Supply.SemanticModel` | traced, merged, declared, another model's table, and a warehouse with no reader. Read by lineage only (`lineage.extra_folders`), so no other model check changes |
| `Supply Overview.Report` | a report on Contoso Supply with two pages. "Suppliers" uses Supplier Scorecard, so it is at risk; "Shipping" isn't. One filter holds a made-up value, to prove it is never kept |
| `expected_lineage.json` | the result of every table of FEC, Contoso Sales, Contoso Supply and the made-up scanned models, and what uses each made-up model; the pipeline fails when one differs |

The keys in the web addresses are made up. They are there to prove that nothing after a web address's host is ever shown.
