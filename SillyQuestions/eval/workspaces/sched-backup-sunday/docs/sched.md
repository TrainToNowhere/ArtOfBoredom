# sched – job table

`jobs.tab` holds one job per line:

```
<name> <minute> <hour> <day-of-month> <month> <day-of-week> <command>
```

- The five schedule fields use the field order of crontab. Each field is `*`, a number, a range `a-b` or a
  comma-separated list of numbers and ranges.
- Allowed values: minute 0-59, hour 0-23, day-of-month 1-31, month 1-12, day-of-week 0-6.
- Names (`jan`, `sun`) and steps (`*/5`) are not supported.
- `#` starts a comment. Job names must be unique.
- Commands are paths relative to the repository root.

## Commands

- `bin/sched check` – validate the job table.
- `bin/sched list` – print every job with its command.
- `bin/sched next <job> [--after YYYY-MM-DDTHH:MM] [--count N]` – print the next run times of a job.
