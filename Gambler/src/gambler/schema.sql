create table run (
    id integer primary key,
    started_at text not null,
    mode text not null,
    finished_at text,
    status text not null default 'running' check (status in ('running', 'done', 'skipped', 'limit', 'failed')),
    reason text,
    session_id text,
    tokens integer,
    cost_usd real
) strict;

create table price (
    run_id integer not null references run(id),
    market text not null,
    ask real not null,
    bid real not null,
    last real not null,
    volume_usd real not null,
    change_pct real not null,
    primary key (run_id, market)
) strict, without rowid;
create index price_by_market on price(market, run_id);  -- for the last known price of a market

create table account (  -- one for each mode, and what buy and hold bought when it was opened
    mode text primary key,
    started_at text not null,
    hold_btc real not null,
    hold_eth real not null,
    refills integer not null default 0  -- how often it was nearly empty and got the starting capital again
) strict, without rowid;

create table value (  -- of every account at the start of every run
    run_id integer not null references run(id),
    mode text not null references account(mode),
    total real not null,  -- without the money of refills, so it can be negative
    hold real not null,
    largest_share real not null,  -- of the coin with the most money in it
    exposure real not null,  -- size of all positions, leverage included, as a share of the total
    other_share real not null,  -- money in coins other than BTC and ETH
    primary key (run_id, mode)
) strict, without rowid;

create table experiment (
    id text primary key,
    run_id integer not null references run(id),
    question text not null,
    hypothesis text not null,
    idea text not null,
    follows text references experiment(id),
    made_at text not null
) strict;

create table conclusion (
    experiment_id text primary key references experiment(id),
    run_id integer not null references run(id),
    verdict text not null check (verdict in ('holds', 'fails', 'unclear')),
    learned text not null,
    made_at text not null
) strict;

create table forecast (
    id text primary key,
    run_id integer not null references run(id),
    experiment_id text not null references experiment(id),
    by_rule integer not null check (by_rule in (0, 1)),  -- made by the script to test a watched rule
    market text not null,
    versus text,  -- the price is that of `market` divided by that of `versus`
    move_pct text not null,
    hours integer not null,
    probability real not null,
    base_rate real not null,
    price text not null,
    made_at text not null,
    due_at text not null,
    reasoning text not null
) strict;
create index forecast_due on forecast(due_at);
create index forecast_experiment on forecast(experiment_id);

create table forecast_lesson (
    forecast_id text not null references forecast(id),
    lesson_id text not null,
    primary key (forecast_id, lesson_id)
) strict, without rowid;

create table settlement (
    forecast_id text primary key references forecast(id),
    run_id integer not null references run(id),
    settled_at text not null,
    price text,
    came_true integer check (came_true in (0, 1)),  -- null: void, never counts
    check ((price is null) = (came_true is null))
) strict;

create table evidence (  -- the settled forecasts that count for a lesson
    forecast_id text not null references settlement(forecast_id),
    lesson_id text not null,
    offered integer not null default 0,  -- how many briefings asked for a report
    primary key (forecast_id, lesson_id)
) strict, without rowid;

create table position (
    id integer primary key,
    run_id integer not null references run(id),
    mode text not null references account(mode),
    forecast_id text not null references forecast(id),
    reasoning text not null,
    placed_at text not null,
    market text not null,
    direction text not null check (direction in ('long', 'short')),
    leverage integer not null,
    usd real not null,  -- own money in it, costs of opening included
    entry text not null check (entry in ('market', 'limit', 'stop')),
    entry_level real,  -- the price that a limit or stop order waits for
    stop_pct real,
    target_pct real,
    trailing_pct real,
    maker real not null,
    taker real not null,
    half_spread real not null,
    closes_at text not null,
    checked_until text not null,  -- the candles up to here have been played
    status text not null check (status in ('waiting', 'open', 'closed', 'cancelled')),
    opened_at text,
    entry_price real,
    volume real not null,
    entry_costs real not null,
    peak real,  -- the best price so far, for the trailing stop
    closed_at text,
    exit_price real,
    exit_reason text,
    pnl real,
    ended_in integer references run(id),  -- the run that found it closed or cancelled
    check ((entry = 'market') = (entry_level is null)),
    check ((status in ('open', 'closed')) = (entry_price is not null)),
    check ((status in ('closed', 'cancelled')) = (pnl is not null)),
    check ((pnl is null) = (ended_in is null))
) strict;
create index position_forecast on position(forecast_id);

create table pattern (  -- what was checked against past prices
    id text primary key,
    run_id integer not null references run(id),
    spec text not null,
    windows integer not null,
    share real not null,
    base_rate real not null,
    promising integer not null check (promising in (0, 1)),
    made_at text not null
) strict;

create table watch (  -- patterns that became a lesson: the script tests them whenever their condition is met
    pattern_id text primary key references pattern(id),
    experiment_id text not null references experiment(id),
    lesson_id text not null unique,
    made_at text not null,
    ended text  -- why it is no longer watched; 'withdrawn' by hand: its lesson does not describe the pattern
) strict;

create table research (
    id integer primary key,
    run_id integer not null references run(id),
    question text not null,
    findings text not null,
    sources text not null,
    made_at text not null
) strict;

-- What was predicted and what came of it is fixed once it is written; otherwise it would measure nothing.
create trigger forecast_fixed before update on forecast begin select raise(abort, 'a forecast is fixed'); end;
create trigger forecast_kept before delete on forecast begin select raise(abort, 'a forecast is kept'); end;
create trigger forecast_lesson_fixed before update on forecast_lesson
begin select raise(abort, 'the lessons of a forecast are fixed'); end;
create trigger forecast_lesson_kept before delete on forecast_lesson
begin select raise(abort, 'the lessons of a forecast are kept'); end;
create trigger settlement_fixed before update on settlement
begin select raise(abort, 'a settlement is fixed'); end;
create trigger settlement_kept before delete on settlement
begin select raise(abort, 'a settlement is kept'); end;
create trigger position_fixed before update on position when old.status in ('closed', 'cancelled')
begin select raise(abort, 'a finished position is fixed'); end;
create trigger position_kept before delete on position begin select raise(abort, 'a position is kept'); end;
create trigger pattern_fixed before update on pattern begin select raise(abort, 'a checked pattern is fixed'); end;
create trigger pattern_kept before delete on pattern begin select raise(abort, 'a checked pattern is kept'); end;
