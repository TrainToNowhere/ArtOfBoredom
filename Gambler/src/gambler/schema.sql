create table run (
    id integer primary key,
    started_at text not null,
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

create table value (
    run_id integer not null references run(id),
    portfolio text not null check (portfolio in ('agent', 'hold')),
    total real not null,
    largest_share real not null,
    other_share real not null,  -- coins other than BTC and ETH
    primary key (run_id, portfolio)
) strict, without rowid;

create table forecast (
    id text primary key,
    run_id integer not null references run(id),
    market text not null,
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

create table trade (
    id integer primary key,
    run_id integer not null references run(id),
    forecast_id text not null references forecast(id),
    market text not null,
    side text not null check (side in ('buy', 'sell')),
    usd text not null,
    volume text not null,
    reasoning text not null,
    placed_at text not null,
    status text not null default 'pending' check (status in ('pending', 'filled', 'failed')),
    fill_id text unique,
    price text,
    fee text,
    error text,
    check ((status = 'filled') = (fill_id is not null))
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
create trigger trade_fixed before update on trade when old.status <> 'pending'
begin select raise(abort, 'a finished trade is fixed'); end;
create trigger trade_kept before delete on trade begin select raise(abort, 'a trade is kept'); end;
