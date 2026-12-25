# Made-up warehouse answers

What three made-up SQL Server databases say about themselves (`contoso.example`), in the form `scripts/countersign_core/warehouse_sqlserver.py`
reads. Written by hand: no real server gave them.

| Folder | Database | What it proves |
|---|---|---|
| `sales` | SalesDW | `dbo.Returns` is a view on a loaded table, so Contoso Sales traces. `dbo.usp_LoadCustomer` could change `dbo.Customer`: a note, never a trace. One procedure can't be read (error 2020), so the count is 2 of 3 |
| `finance` | FinanceDW | `plan.Budget` is a view on a declared table. Nothing builds `plan.CostCentre` |
| `orders` | SalesDW | `sales.Orders` is a view on a declared table. `sales.Product` has a possible builder |

**Planted text.** The columns `definition`, `query_text` and `modified_by`, and every error message, hold made-up code, a made-up value and a
made-up person. Countersign never asks for them. A safety check and the tests prove that they are never saved or shown.

Nothing here holds a row of a table.
