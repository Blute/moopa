---
name: moopa-queries
description: Write PostgreSQL queries in Moopa that return JSON directly from the database. Use when building cfquery blocks, load/search endpoints, or when the user asks about queries, JSON aggregation, db.select(), or fetching data.
---

# Moopa Queries - JSON-First Database Access

## Core Philosophy: Let the Database Do the Work

Moopa LOVES returning JSON directly from queries because:
- Endpoints return JSON anyway, so skip the CFML serialization step
- PostgreSQL's JSON functions are fast and handle nested data elegantly
- One query = one JSON payload, ready for the frontend

**Never do this:**
```cfml
<cfquery name="q">SELECT * FROM users</cfquery>
<cfreturn serializeJSON(q)>  <!--- BAD: extra serialization step --->
```

**Always do this:**
```cfml
<cfquery name="q">
SELECT COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset
FROM (SELECT id, name FROM users) AS data
</cfquery>
<cfreturn q.recordset>  <!--- GOOD: already JSON --->
```

**Note:** The `datasource` attribute is not required on `<cfquery>` tags. Moopa configures `this.datasource` in Application.cfc, so all queries use the default datasource automatically.

## Query Patterns

### Single Record → JSON Object
```cfml
<cfquery name="qData">
SELECT COALESCE(row_to_json(data)::text, '{}') as recordset
FROM (
    SELECT #application.lib.db.select(table_name="my_table")#
    FROM my_table
    WHERE id = <cfqueryparam cfsqltype="other" value="#arguments.id#" />
) AS data
</cfquery>
<cfreturn qData.recordset />
```

### Multiple Records → JSON Array
```cfml
<cfquery name="qData">
SELECT COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset
FROM (
    SELECT #application.lib.db.select(table_name="my_table", field_list="id,name,status")#
    FROM my_table
    WHERE active = true
    ORDER BY name
    LIMIT 100
) AS data
</cfquery>
<cfreturn qData.recordset />
```

## The db.select() Helper

Generates SQL field lists from table schema. Handles foreign keys, computed columns, and JSON aggregation for many-to-many relations.

```cfml
#application.lib.db.select(table_name="my_table")#
<!--- Returns: my_table.id as id, my_table.name as name, ... --->

#application.lib.db.select(table_name="my_table", field_list="id,name,status")#
<!--- Returns only specified fields --->

#application.lib.db.select(table_name="my_table", exclude_list="created_at,last_updated_at")#
<!--- Returns all fields except specified --->
```

**Modes** (`sql_type`, the same on `db.select()`, `db.read()` and `db.search()`):
- `condensed` (default): linked records as `{id, label}`, or `id` plus the linked table's `condensed: true` fields; a linked table's `expand_fields` lets only `id`, `label` and listed fields through
- `expanded`: linked records with every non-sensitive field, narrowed to the linked table's `expand_fields` (plus `id`, always) and condensed for a link with `expand: "condensed"`
- `simple`: Basic column references, links as plain uuids (many-to-many and relation fields are left out)

Direct fields of the table itself are the same in every mode; only links differ. `sensitive` fields are left out unless listed in `field_list` or `include_sensitive=true` is passed. See "What a link carries" in the `moopa-table-definitions` skill.

`db.search()` takes `sql_type` too, so a list that shows linked records' detail asks for `sql_type="expanded"` rather than reading each record. Its text-search ordering (score, then primary key; the table's `order_by` does not apply) is in `code/moopa/docs/search.md`.

## Dynamic WHERE Clauses

For several optional conditions use `WHERE 1=1` as base for conditional appending:

```cfml
<cfparam name="request.data.filters" default="#{}#" />

<cfquery name="qData">
SELECT COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset
FROM (
    SELECT #application.lib.db.select(table_name="orders")#
    FROM orders
    WHERE 1=1
    
    <cfif len(request.data.filters.status?:'')>
        AND status = <cfqueryparam cfsqltype="varchar" value="#request.data.filters.status#" />
    </cfif>
    
    <cfif len(request.data.filters.customer_id?:'')>
        AND customer_id = <cfqueryparam cfsqltype="other" value="#request.data.filters.customer_id#" />
    </cfif>
    
    <cfif len(request.data.filters.date_from?:'') AND len(request.data.filters.date_to?:'')>
        AND order_date BETWEEN 
            <cfqueryparam cfsqltype="date" value="#request.data.filters.date_from#" />
            AND <cfqueryparam cfsqltype="date" value="#request.data.filters.date_to#" />
    </cfif>
    
    ORDER BY order_date DESC
    LIMIT 100
) AS data
</cfquery>
```

## Nested JSON with Subqueries

For related data, use subqueries with `jsonb_agg()`:

```cfml
<cfquery name="qData">
SELECT COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset
FROM (
    SELECT 
        #application.lib.db.select(table_name="orders", field_list="id,order_date,total")#,
        
        <!--- Nested array of order items --->
        (SELECT COALESCE(jsonb_agg(items), '[]'::jsonb)
         FROM (
            SELECT #application.lib.db.select(table_name="order_items", field_list="id,product_id,quantity,price")#
            FROM order_items
            WHERE order_items.order_id = orders.id
         ) items
        ) as items,
        
        <!--- Single related object --->
        (SELECT row_to_json(c) 
         FROM (SELECT id, name, email FROM customers WHERE id = orders.customer_id) c
        ) as customer
        
    FROM orders
    WHERE orders.status = 'active'
) AS data
</cfquery>
```

## Adding Computed Columns

Add extra SELECT expressions alongside `db.select()`:

```cfml
<cfquery name="qData">
SELECT COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset
FROM (
    SELECT #application.lib.db.select(table_name="customer_order", field_list="id,order_number,status")#,
           
           <!--- Add computed columns --->
           (SELECT email FROM moo_profile WHERE moo_profile.id = customer_order.profile_id) as profile_email,
           
           <!--- Date formatting --->
           to_char(created_at, 'YYYY-MM-DD HH24:MI') as formatted_date
           
    FROM customer_order
    ORDER BY created_at DESC
) AS data
</cfquery>
```

## Using WITH Clauses for Complex Queries

```cfml
<cfquery name="qData">
WITH filtered AS (
    SELECT #application.lib.db.select(table_name="products")#
    FROM products
    WHERE 1=1
    <cfif len(request.data.filters.category?:'')>
        AND category = <cfqueryparam cfsqltype="varchar" value="#request.data.filters.category#" />
    </cfif>
),
counted AS (
    SELECT COUNT(*) as total FROM filtered
)
SELECT 
    COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset,
    (SELECT total FROM counted) as total_count
FROM (
    SELECT * FROM filtered
    ORDER BY name
    LIMIT <cfqueryparam cfsqltype="integer" value="#request.data.limit ?: 50#" />
    OFFSET <cfqueryparam cfsqltype="integer" value="#request.data.offset ?: 0#" />
) AS data
</cfquery>

<cfreturn {
    "records": deserializeJSON(qData.recordset),
    "total": qData.total_count
} />
```

## Quick Reference: PostgreSQL JSON Functions

| Function | Purpose | Example |
|----------|---------|---------|
| `row_to_json(row)` | Row → JSON object | `row_to_json(data)` |
| `array_agg(value)` | Collect into array | `array_agg(row_to_json(data))` |
| `array_to_json(array)` | Array → JSON | `array_to_json(array_agg(...))` |
| `jsonb_agg(value)` | Collect into JSONB array | `jsonb_agg(items)` |
| `json_build_object(k,v,...)` | Build object from pairs | `json_build_object('id', id, 'name', name)` |
| `COALESCE(..., '[]')` | Handle NULL (empty array) | `COALESCE(array_to_json(...), '[]')` |

## cfqueryparam Type Reference

| Data Type | cfsqltype |
|-----------|-----------|
| UUID | `other` |
| String | `varchar` |
| Integer | `integer` |
| Boolean | `boolean` |
| Date | `date` |
| Timestamp | `timestamp` |
| Array (for IN) | `other` with `list="true"` |

## JSONB Columns and db.save()

Pass native CFML structs or arrays straight to JSONB fields — **`db.save()` serializes them automatically**. The write mapper (`internal/db/write_mapper.cfc`) detects `jsonb` columns and calls `serializeJSON()` on any non-simple value; values that are already JSON strings pass through unchanged, and empty values are stored as NULL. Do not serialize values yourself.

```cfml
<!--- GOOD: native CFML array/struct — the framework serializes it once --->
<cfset myData.status_history = historyArray />
<cfset application.lib.db.save(table_name="my_table", data=myData) />

<!--- Also accepted: an existing JSON string passes through unchanged --->
<cfset myData.status_history = '[{"status":"sent"}]' />
<cfset application.lib.db.save(table_name="my_table", data=myData) />
```

**Never `serializeJSON()` a value that is already a JSON string** — double-encoding stores a quoted string in the column instead of an object/array.

**Round-trip:** `db.read(returnFormat="cfml")` deserializes the whole record — including JSONB fields — into native CFML values. Pass them back to `db.save()` as-is; the mapper re-serializes exactly once.

**db.read() FK expansion gotcha:** `db.read(returnFormat="cfml")` in default `condensed` mode expands FK fields (e.g. `sell_tender_id`) into structs `{id, label}` instead of plain UUID strings. If you then use that value in a `cfqueryparam`, you get "Can't cast Complex Object Type Struct to String". Use `sql_type="simple"` when you need plain ID values (`db.search()` takes the same argument):

```cfml
<!--- GOOD: Plain FK values --->
<cfset var record = application.lib.db.read(table_name="my_table", id=myId, sql_type="simple", returnFormat="cfml") />

<!--- BAD: FK fields come back as structs --->
<cfset var record = application.lib.db.read(table_name="my_table", id=myId, returnFormat="cfml") />
```

## Reading JSONB Columns Back via cfquery

**Symptom:** an `endpoint` reads a `jsonb` column (e.g. `property_summary`, `history`) and returns it via a plain `<cfreturn { ... }>` struct, but the client receives garbage — `null`, an opaque object, or an empty value — even though `SELECT history FROM ...` in psql shows the data is there.

**Cause:** the Lucee PostgreSQL JDBC driver returns `jsonb` columns as `org.postgresql.util.PGobject` instances, not as parsed CFML structs and not as JSON strings. When that PGobject hits `serializeJSON` (called by Moopa's framework when the endpoint returns a struct), the result is unpredictable — typically a stringified `{}` or the object's `.toString()` representation, neither of which the client can usefully parse.

**Fix:** cast to text in SQL so the driver hands back a plain string. The client-side getter then `JSON.parse`s it.

```cfml
<!--- GOOD: explicit text cast so Lucee gets a real string --->
<cfquery name="qSub">
    SELECT id,
           COALESCE(history::text, '[]') AS history,
           property_summary::text AS property_summary
    FROM sell_tender_submission
    WHERE id = <cfqueryparam cfsqltype="other" value="#arguments.id#" />
</cfquery>
<cfreturn {
    id: qSub.id,
    history: qSub.history,                  <!--- now a JSON string --->
    property_summary: qSub.property_summary
} />

<!--- BAD: jsonb returned as PGobject, doesn't serialize cleanly --->
<cfquery name="qSub">
    SELECT id, history, property_summary
    FROM sell_tender_submission
    WHERE id = <cfqueryparam cfsqltype="other" value="#arguments.id#" />
</cfquery>
<cfreturn {
    id: qSub.id,
    history: qSub.history,                  <!--- PGobject — empty on client --->
    property_summary: qSub.property_summary
} />
```

```js
// Client-side: parse on first access, accept either string or already-parsed.
get historyEntries() {
    let h = this.record.history;
    if (typeof h === 'string') { try { h = JSON.parse(h); } catch (e) { return []; } }
    return Array.isArray(h) ? h : [];
}
```

**You don't need the cast** when the entire result is wrapped in `array_to_json(array_agg(row_to_json(data)))::text` (the standard JSON-aggregation pattern earlier in this skill). That outer `::text` cast forces every nested jsonb to be embedded as proper JSON in the output string, so the client receives a nested array/object directly.

**Use the explicit `::text` cast** when an endpoint returns a struct via `<cfreturn { ... }>` rather than a JSON aggregate — i.e. single-record loads and the `load` endpoint pattern that builds a CFML struct from a row.

## Security: Always Use cfqueryparam

```cfml
<!--- GOOD: Parameterized --->
AND id = <cfqueryparam cfsqltype="other" value="#request.data.id#" />

<!--- BAD: SQL injection risk --->
AND id = '#request.data.id#'
```

For IN clauses:
```cfml
AND id IN (<cfqueryparam cfsqltype="other" list="true" value="#arrayToList(ids)#" />)
```
