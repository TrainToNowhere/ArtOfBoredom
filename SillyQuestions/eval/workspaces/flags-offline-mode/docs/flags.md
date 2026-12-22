# Feature flags

Flags live in `flags/*.flags`, one section per flag:

```
[flag-name]
owner = team-name
environments = staging, prod
rollout = 20
```

- `owner` – the team responsible for the flag.
- `environments` – where the flag can be on (`staging`, `prod`); everywhere else it is off.
- `rollout` – how many users get the flag in these environments; `0` turns it off for everyone. Every user lands in a
  stable bucket per flag, so raising the rollout only adds users and never swaps them.

The app fetches the flag files at start-up; a changed flag is live after the next deployment.

## Commands

- `bin/flagctl check` – validate all flag files.
- `bin/flagctl dump` – print the effective flags as JSON.
- `bin/flagctl exposure <flag> --env <environment> [--users N]` – share of sample users who get a flag.
- `bin/flagctl is-on <flag> <user-id> --env <environment>` – whether one user gets a flag.
