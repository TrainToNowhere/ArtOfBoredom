# ADR 0002: Dates as ISO 8601 strings

Status: accepted (2023-01-19)

## Decision

Dates cross API boundaries as `YYYY-MM-DD` strings; timestamps as ISO 8601 with offset. Parse them at the edge with
`datetime.date.fromisoformat` / `datetime.datetime.fromisoformat`.
