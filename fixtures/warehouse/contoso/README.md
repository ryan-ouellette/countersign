# Made-up warehouse answers

What three made-up SQL Server databases and one made-up Snowflake account say about themselves (`contoso.example`), in the forms
`scripts/countersign_core/warehouse_sqlserver.py` and `warehouse_snowflake.py` read. Written by hand: no real server gave them.

| Folder | Database | What it proves |
|---|---|---|
| `sales` | SalesDW | `dbo.Returns` is a view on a loaded table, so Contoso Sales traces. `dbo.usp_LoadCustomer` could change `dbo.Customer`: a note, never a trace. One procedure can't be read (error 2020), so the count is 2 of 3 |
| `finance` | FinanceDW | `plan.Budget` is a view on a declared table. Nothing builds `plan.CostCentre` |
| `orders` | SalesDW | `sales.Orders` is a view on a declared table. `sales.Product` has a possible builder |
| `stores` | a Snowflake account | read by Contoso Stores: a dbt model on a table loaded from a stage, a table written by a procedure from one that Snowpipe loads, a view with one good source and one that nothing fills, a table written from nobody knows where, one from a user's own stage, one older than the history, and two shares (one declared) |

**Planted text.** In `stores`, the extra columns (`query_text`, `user_name`, `file_name`, `comment` and others) and the user in a stage's name are
planted the same way. In the SQL Server answers, the columns `definition`, `query_text` and `modified_by`, and every error message, hold made-up code, a made-up value and a
made-up person. Countersign never asks for them. A safety check and the tests prove that they are never saved or shown.

Nothing here holds a row of a table.
