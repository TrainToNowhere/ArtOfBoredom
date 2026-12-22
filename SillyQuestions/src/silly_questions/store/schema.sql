-- Schema version 1. {VECTOR_DIM} is substituted by db.py. Timestamps: ISO-8601 UTC text.

create table source (
    id text primary key,
    kind text not null,
    location text not null,
    trust text not null check (trust in ('high','medium','low','unknown')),
    retrieved_at text not null
);

create table question (
    id text primary key,
    template text not null,
    params_schema_json text not null default '{}',
    volatile integer not null default 0 check (volatile in (0, 1)),
    status text not null default 'active' check (status in ('active','merged','split')),
    merged_into text references question(id),
    why_no_existing text not null default '',
    created_at text not null
);

create table category (
    id text primary key,
    name text not null unique,
    created_at text not null
);

create table question_category (
    question_id text not null references question(id),
    category_id text not null references category(id),
    primary key (question_id, category_id)
);

create table alias (
    id text primary key,
    phrasing text not null,
    question_id text not null references question(id),
    mapped_by text not null check (mapped_by in ('exact','memory','human')),
    confidence real not null,
    created_at text not null,
    unique (phrasing, question_id)
);
create index idx_alias_phrasing on alias(phrasing);

create table memory_item (
    id text primary key,
    kind text not null check (kind in ('answer','case','lesson')),
    created_at text not null
);

create table item_category (
    item_id text not null references memory_item(id),
    category_id text not null references category(id),
    primary key (item_id, category_id)
);

create table answer (
    id text primary key references memory_item(id),
    question_id text not null,
    context_json text not null default '{}',
    content text not null,
    verification text not null check (verification in ('logic','human','self','none')),
    status text not null default 'active' check (status in ('active','refuted','invalidated')),
    source_id text references source(id),
    valid_from text,
    valid_to text,
    recorded_at text not null,
    invalidated_at text,
    supersedes text
);
create index idx_answer_question on answer(question_id);

create table task_family (
    id text primary key,
    created_at text not null
);

create table task_case (
    id text primary key references memory_item(id),
    task text not null,
    language text not null check (language in ('de','en','und')),
    success_criterion text,
    criterion_set_at text,
    verifiability text not null check (verifiability in ('logic','human','none')),
    outcome text not null check (outcome in ('success','failure','partial','open')),
    verification text not null check (verification in ('logic','human','self','none')),
    family_id text not null references task_family(id),
    run_kind text not null check (run_kind in ('real','evaluation')),
    recorded_at text not null
);
create index idx_task_case_family on task_case(family_id);

create table case_question (
    case_id text not null references task_case(id),
    question_id text not null references question(id),
    parent_question_id text references question(id),
    position integer not null,
    primary key (case_id, question_id, position)
);

create table raw_capture (
    id text primary key,
    session_id text not null,
    kind text not null check (kind in ('transcript','stop_snapshot')),
    byte_start integer not null,
    byte_end integer not null,
    content text not null,
    language text not null check (language in ('de','en','und')),
    redactions_json text not null default '[]',
    captured_at text not null
);

create table case_raw (
    case_id text not null references task_case(id),
    capture_id text not null references raw_capture(id),
    primary key (case_id, capture_id)
);

create table case_similarity (
    case_id text not null references task_case(id),
    other_case_id text not null references task_case(id),
    similarity real not null,
    primary key (case_id, other_case_id)
);

create table hypothesis (
    id text primary key,
    case_id text not null references task_case(id),
    question_id text references question(id),
    statement text not null,
    context_json text not null default '{}',
    outcome text not null check (outcome in ('confirmed','refuted','open')),
    suspected_cause text,
    recorded_at text not null
);

create table lesson (
    id text primary key references memory_item(id),
    kind text not null,
    content text not null,
    applies_to_json text not null default '[]',
    verification text not null check (verification in ('logic','human','self','none')),
    version integer not null default 1,
    recorded_at text not null
);

create table term (
    id text primary key,
    source_term text not null,
    target_term text not null,
    definition text,
    context text,
    status text not null check (status in ('proposed','accepted')),
    created_at text not null
);

create table capture_offset (
    session_id text primary key,
    byte_offset integer not null
);

create table session (
    id text primary key,
    cc_version text,
    agent_type text,
    started_at text not null,
    reminder_issued_at text,
    transcript_path text
);

create table protocol (
    id text primary key,
    at text not null,
    actor text not null check (actor in ('memory','curator','human','hook','service')),
    session_id text,
    agent_type text,
    operation text not null check (operation in ('create','change','invalidate','merge','split','promote','purge','raw_capture')),
    target_id text not null,
    version_before text,
    version_after text,
    occasion text not null,
    justification text not null,
    evidence_json text not null default '[]',
    run_kind text not null check (run_kind in ('real','evaluation'))
);

create table event (
    id text primary key,
    at text not null,
    type text not null,
    session_id text,
    item_id text,
    question_id text,
    rank integer,
    score real,
    reason text,
    payload_json text not null default '{}',
    run_kind text not null check (run_kind in ('real','evaluation'))
);
create index idx_event_item on event(item_id);
create index idx_event_question on event(question_id);
create index idx_event_type on event(type);
create index idx_event_run_kind on event(run_kind);

-- Full-text search, kept in sync by insert triggers.
create virtual table fts_question using fts5(id unindexed, text);
create virtual table fts_alias using fts5(id unindexed, text);
create virtual table fts_answer using fts5(id unindexed, text);
create virtual table fts_case using fts5(id unindexed, text);
create trigger question_fts after insert on question begin
    insert into fts_question(id, text) values (new.id, new.template); end;
create trigger alias_fts after insert on alias begin
    insert into fts_alias(id, text) values (new.id, new.phrasing); end;
create trigger answer_fts after insert on answer begin
    insert into fts_answer(id, text) values (new.id, new.content); end;
create trigger task_case_fts after insert on task_case begin
    insert into fts_case(id, text) values (new.id, new.task); end;

-- Vector tables (cosine distance).
create virtual table vec_question using vec0(key text primary key, embedding float[{VECTOR_DIM}] distance_metric=cosine);
create virtual table vec_alias using vec0(key text primary key, embedding float[{VECTOR_DIM}] distance_metric=cosine);
create virtual table vec_case using vec0(key text primary key, embedding float[{VECTOR_DIM}] distance_metric=cosine);
create virtual table vec_lesson using vec0(key text primary key, embedding float[{VECTOR_DIM}] distance_metric=cosine);

-- Quarantine (attached file, no cross-file foreign keys).
create table if not exists q.memory_item (
    id text primary key,
    kind text not null check (kind in ('answer','case','lesson')),
    created_at text not null
);
create table if not exists q.answer (
    id text primary key,
    question_id text not null,
    context_json text not null default '{}',
    content text not null,
    verification text not null check (verification in ('logic','human','self','none')),
    status text not null default 'active' check (status in ('active','refuted','invalidated')),
    source_id text,
    valid_from text,
    valid_to text,
    recorded_at text not null,
    invalidated_at text,
    supersedes text
);

-- Append-only audit data. Immutability also holds against INSERT OR REPLACE: db.py enables
-- recursive_triggers, so the implicit delete of a REPLACE fires the delete triggers.
create trigger protocol_no_update before update on protocol
begin select raise(abort, 'protocol is append-only'); end;
create trigger protocol_no_delete before delete on protocol
begin select raise(abort, 'protocol is append-only'); end;
create trigger event_no_update before update on event
begin select raise(abort, 'event is append-only'); end;
create trigger event_no_delete before delete on event
begin select raise(abort, 'event is append-only'); end;
create trigger raw_capture_no_update before update on raw_capture
begin select raise(abort, 'raw_capture is append-only'); end;
create trigger raw_capture_no_delete before delete on raw_capture
begin select raise(abort, 'raw_capture is append-only'); end;

-- Immutable content: answers may only change status and invalidated_at.
create trigger answer_immutable before update on answer
when new.id is not old.id or new.question_id is not old.question_id or new.context_json is not old.context_json or new.content is not old.content or new.verification is not old.verification or new.source_id is not old.source_id or new.valid_from is not old.valid_from or new.valid_to is not old.valid_to or new.recorded_at is not old.recorded_at or new.supersedes is not old.supersedes
begin select raise(abort, 'answer content is immutable'); end;
create trigger q.answer_immutable before update on answer
when new.id is not old.id or new.question_id is not old.question_id or new.context_json is not old.context_json or new.content is not old.content or new.verification is not old.verification or new.source_id is not old.source_id or new.valid_from is not old.valid_from or new.valid_to is not old.valid_to or new.recorded_at is not old.recorded_at or new.supersedes is not old.supersedes
begin select raise(abort, 'answer content is immutable'); end;

create trigger hypothesis_immutable before update on hypothesis
when new.id is not old.id or new.case_id is not old.case_id or new.question_id is not old.question_id or new.statement is not old.statement or new.context_json is not old.context_json or new.outcome is not old.outcome or new.suspected_cause is not old.suspected_cause or new.recorded_at is not old.recorded_at
begin select raise(abort, 'hypothesis content is immutable'); end;
create trigger lesson_immutable before update on lesson
when new.id is not old.id or new.kind is not old.kind or new.content is not old.content or new.applies_to_json is not old.applies_to_json or new.verification is not old.verification or new.version is not old.version or new.recorded_at is not old.recorded_at
begin select raise(abort, 'lesson content is immutable'); end;

-- Invalidate instead of overwrite: deleting knowledge rows is blocked as well, which also stops
-- INSERT OR REPLACE from overwriting their content. Stage 2 (curator purge, promotion from
-- quarantine) needs an explicit, protocolled path around these triggers.
create trigger answer_no_delete before delete on answer
begin select raise(abort, 'answer rows are never deleted; invalidate instead'); end;
create trigger q.answer_no_delete before delete on answer
begin select raise(abort, 'answer rows are never deleted; invalidate instead'); end;
create trigger hypothesis_no_delete before delete on hypothesis
begin select raise(abort, 'hypothesis rows are never deleted'); end;
create trigger lesson_no_delete before delete on lesson
begin select raise(abort, 'lesson rows are never deleted; invalidate instead'); end;
