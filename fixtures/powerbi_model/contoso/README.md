# The made-up Power BI model (Connectors C5)

`Contoso Sales.SemanticModel` is a small Power BI semantic model saved the way Power BI Desktop saves a PBIP project in
the TMDL format, written by hand. Every name, address and person in it is made up (`contoso.example`). It holds no data:
there is no `.pbi/` folder. Tests and safety checks plant `.pbi/cache.abf` and `.pbi/localSettings.json` in throwaway
copies to prove the reader never opens them.

`governance/organization.yml` lists it in `model_source.folders`, and every test project starts on it
(`tests/support.py`). Read it with:

```powershell
.\.venv\Scripts\python.exe scripts\scan_model.py --read
```

## What each part is there to prove

| Part | What it proves |
|---|---|
| `definition.pbism`, `.platform` | the format version and the model's `logicalId` are read |
| `diagramLayout.json` | a file off the allow-list is left alone, never opened |
| `definition/database.tmdl`, `model.tmdl` | bare objects with nested settings (`database`, `dataAccessOptions`), annotations and `ref` lines |
| `definition/expressions.tmdl` | two Power Query parameters. `DataFolder` holds a made-up user folder (`C:\Users\jordan.sample\...`): restricted (`windows_user_folder`) |
| `definition/relationships.tmdl` | four relationships, one inactive; used later to recognise ID columns |
| `tables/Sales.tmdl` | native SQL (`Value.NativeQuery`, with `#(lf)` line breaks) reading `dbo.Orders` and `dbo.Returns`; `CustomerID` (int64) set to Sum; `OrderID` set to none; `Amount` described only as "Amount"; a calculated column; measures with and without a description, in the `Revenue` and `Helpers` folders, one hidden; `Notes Link` holds a made-up OneDrive address (`onedrive_personal`): restricted |
| `tables/Customers.tmdl` | a database table by navigation (`dbo.Customer`, server from a parameter); the table has no description; a hidden key `CustomerKey` set to none; `CustomerCode`, a text ID column with no summarize setting; described and undescribed columns |
| `tables/Targets.tmdl` | a CSV file read through `DataFolder`, so its path holds a person: traced as a file, restricted |
| `tables/Date.tmdl` | a calculated table (DAX), described only as "Dates"; a numeric `Year` column set to Sum, a year column in the demo's settings |
| `tables/Regions.tmdl` | entered data (rows inside the model): recognised, never decoded; a hidden table |
| `tables/Legacy Orders.tmdl` | a stored procedure (`EXEC`): couldn't check |
| `tables/Partner Feed.tmdl` | an unknown connector (`Contoso.Feed`): couldn't check; described only as "TBD" |
| `tables/Returns.tmdl` | another query (`Sales`), followed to its native SQL; `OrderID` (int64) with no summarize setting |
| `tables/Time Intelligence.tmdl` | a calculation group |
| `tables/Metrics.tmdl` | a hidden calculated table (`DATATABLE`, no data file) with a hidden `METRIC_ID` column: the metric table the catalog checks look for (R-061, C8a commit 3). Countersign never reads its rows |
| `Countersign_MetricLink` annotations in `tables/Sales.tmdl` | hand-written, unsigned links from `Net Revenue` and `Margin %` to MET-0101 and from `Order Count` to MET-0109 in the made-up catalog (`fixtures/catalog/contoso/`), for the catalog checks; read by the model reader, in no fingerprint |
| `roles/Region Managers.tmdl` | an RLS filter naming a made-up person by email: filter text is always restricted |
| `cultures/en-US.tmdl` | synonyms in the linguistic metadata: 9 chosen terms; the item's own name and generated or suggested terms aren't counted |
| `Copilot/` | AI instructions, an AI data schema and one verified answer, in the folder layout a community write-up describes (to be confirmed on a real model) |

## What the reader finds

21 files read, 0 not read. 10 tables (6 Power Query, 2 calculated, 1 entered data, 1 calculation group), 24 columns
(18 visible, 6 hidden; 13 described), 5 measures (3 described; 4 in display folders), 4 relationships, 2 parameters,
9 synonyms, 1 role. Tables by source: database table 1, native SQL 2, file 1, calculated table 3 (the two calculated tables
and the calculation group), entered data 1, couldn't check 2. Values with a person inside text: 4 (expression
`DataFolder`, measure `Sales[Notes Link]`, partition `Targets`, role `Region Managers`). The content fingerprint is
pinned in `tests/test_pbip_model.py`.

## What the checks find

`scan_model.py --checks` on this model, with the demo's settings: 29 passed, 15 failed, 3 not checked, 14 nothing to
check. `expected_checks.json` holds every result; the pipeline and CI run the checks with `--expect-fixture`, and any
difference fails. Among them: three tables and seven columns without a good description (`Partner Feed` is only "TBD",
`Sales[Amount]` only repeats its name), two business measures without one, `Sales[CustomerID]` (an ID column) and
`Date[Year]` (a year column) set to Sum, `Returns[OrderID]` not checked because its summarize setting isn't in the file,
`Targets` read from personal storage, and `Legacy Orders` and `Partner Feed` whose sources couldn't be checked.
