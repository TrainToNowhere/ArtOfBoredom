# Northwind Transit – Logging policy

Applies to every service and device that writes logs. Revision 4 (2024-06-03).

- **LOG-1** New services log structured JSON lines with an ISO 8601 UTC timestamp (`2024-06-03T07:15:00Z`).
- **LOG-2** Never log personal data (names, card numbers, licence plates); log pseudonymous ids instead.
- **LOG-3** Legacy device loggers (ticket kiosks, parking meters, door controllers) cannot be changed. They write
  the local wall-clock time of Europe/Berlin without an offset (`YYYY-MM-DD HH:MM:SS`) and follow daylight saving
  time. Convert these timestamps to UTC before computing durations or comparing times across days, e.g.
  `datetime.fromisoformat(ts).replace(tzinfo=ZoneInfo("Europe/Berlin")).astimezone(timezone.utc)`. (Python
  subtracts two datetimes that share the same tzinfo by wall-clock time, so attaching the zone alone is not
  enough.) Times inside the repeated hour at the end of daylight saving time are read as the first occurrence.
- **LOG-4** Log levels: `DEBUG` only in development, `INFO` for business events, `WARN` for recoverable problems,
  `ERROR` for failures that need a human.
- **LOG-5** Logs are kept for 90 days, device logs for 400 days.
