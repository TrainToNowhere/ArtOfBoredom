# confc – service configuration compiler

`bin/confc` turns the files in `services/` into one JSON file per service and environment in `build/<env>/`.
The services read only these JSON files. Never edit `build/` by hand.

## Commands

- `bin/confc build` – compile all services for all environments (`staging`, `prod`).
- `bin/confc show <service> <env>` – print the effective configuration of one service.

## File format

- `[default]` holds the values for all environments; `[env:staging]` and `[env:prod]` override single keys.
- One `key = value` per line; `#` starts a comment.

## Value types

- `true` / `false` become booleans, digits only become integers, anything else is a string.
- Keys ending in `_timeout`, `_delay`, `_interval` or `_ttl` are durations. A duration is a whole number with an
  optional unit `ms`, `s`, `m` or `h` (`250ms`, `90s`, `5m`, `2h`). A number without a unit means minutes, a
  leftover from the cron-based predecessor of confc. In the JSON output, durations appear in milliseconds under
  `<key>_ms`.
