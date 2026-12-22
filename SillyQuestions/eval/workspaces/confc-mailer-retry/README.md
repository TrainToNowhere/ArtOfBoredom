# messaging-config

Runtime configuration of the messaging services (mailer, SMS gateway).

- Edit `services/<service>.conf`, then run `bin/confc build`. The JSON files in `build/` are generated.
- Manual: `docs/confc.md`
- Tests: `python3 -m unittest`
