# `sql`: SQL databases

Postgres, MySQL/MariaDB, SQLite, SQL Server: any database SQLAlchemy reaches asynchronously. The agent never writes
SQL: it asks for rows of an allowed table with structured filters, or for grouped figures, and the connector builds
the statement from the table's reflected columns, with every value a bound parameter. Every read runs in a read-only
transaction (Postgres: `SET TRANSACTION READ ONLY` and a statement timeout; SQLite: `query_only`) that is rolled back.

```yaml
mcp_servers:
  - name: crm
    connector: sql
    config:
      dsn_env: CRM_DATABASE_URL        # e.g. postgresql+asyncpg://reader@db:5432/crm (postgres://... works too)
      tables: [public.customers, public.invoices, reporting.*]
      hidden_columns: {public.customers: [email, phone, tax_code]}
      row_limit: 100                    # 1-1000
      timeout_seconds: 10
      queries:                          # optional: SQL you wrote, offered as tools with typed parameters
        overdue_by_city:
          description: Overdue invoices of the customers of a city, oldest first.
          sql: >
            SELECT c.name, i.number, i.due_date, i.amount FROM public.invoices i
            JOIN public.customers c ON c.id = i.customer_id
            WHERE i.status = 'overdue' AND c.city = :city ORDER BY i.due_date
          params: {city: string}        # string, integer, number, boolean, date
      writes: false                     # true adds insert_row and update_rows for write_tables
      write_tables: []
```

| Key | Meaning |
| --- | --- |
| `dsn_env` | Environment variable with the database URL. Use a database user with read rights only (and write rights on `write_tables` when `writes` is on). |
| `tables` | Allowed tables: `name`, `schema.name` or `schema.*`. Anything else is invisible. |
| `hidden_columns` | Per table, columns never read, filtered on or shown. |
| `row_limit` | Most rows any call returns (`more: true` says there were more). |
| `queries` | Named queries: one `SELECT`/`WITH` statement each, no `;`, no data-changing keywords, `:name` parameters. |
| `writes`, `write_tables` | Opt-in writes, only to these tables, each one confirmed by the user. Updates need filters. |
| `subject_columns`, `shared_tables` | Per table, the column that holds the person a row belongs to; tables every person may read whole. See [rows of one person](#rows-of-one-person). |
| `connect_timeout_seconds`, `tcp_user_timeout_seconds`, `keepalives_idle_seconds`, `keepalives_interval_seconds`, `keepalives_count` | Postgres (asyncpg) only, all off by default: a connection whose network path died fails in seconds instead of about 15 minutes. The same options as the service's own database, with the same meaning ([dead database connections](../configuration.md#dead-database-connections)); for example `10`, `15`, `30`, `10`, `3`. |

Tools: `list_tables`, `describe_table`, `query` (columns, filters with `eq ne lt le gt ge like in is_null not_null`,
`order_by`, `limit`), `aggregate` (`group_by`, metrics `count sum avg min max`), `query_<name>` per named query, and
with writes `insert_row`, `update_rows`.

TLS: put the driver's own option in the URL (asyncpg: `?ssl=require`).

## Rows of one person

The connector reads with the database user of `dsn_env`, the same for every person who talks to the agent: without
more, anyone who may use the agent can read every row of every allowed table. When rows belong to people, set
`subject_columns`:

```yaml
      tables: [public.orders, public.prices]
      subject_columns: {public.orders: customer_ref}   # the column that holds the session's subject
      shared_tables: [public.prices]                     # read whole by everyone
      queries:
        my_total:
          description: The person's total.
          sql: SELECT sum(amount) AS total FROM public.orders WHERE customer_ref = :subject
```

- Every `query`, `aggregate`, `insert_row` and `update_rows` on a table of `subject_columns` gets
  `column = <subject>`, where the subject is the one the application gave the session token. The model's own filters
  are added to it, never in its place; an insert gets the person's value, and a value for another person is refused.
- Once `subject_columns` is set, a table that has no entry and is not in `shared_tables` is neither listed nor read.
- Every named query must use `:subject`; it is bound to the person and never asked of the model.
- A call with no person (a server run or workflow with no subject) is refused on those tables.

The value is compared as written: store the subject your application uses for its session tokens (an id, not a display
name).
