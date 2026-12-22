# ops-jobs

Scheduled jobs of the shop backend. The runner on `ops-1` reads `jobs.tab` every minute and starts each job whose
schedule matches.

- Job table: `jobs.tab`, scripts in `scripts/`
- Manual: `docs/sched.md`
- Tests: `python3 -m unittest`
