-- Everything dbsay remembers about a database (LLD 14.1). Version 1.
create table schema_versions (
  id text primary key,
  connection_id text not null,
  status text not null check (status in ('building', 'active', 'retired')),
  created_at text not null
);
create unique index one_active_version on schema_versions (connection_id) where status = 'active';
create table tables (
  version_id text not null references schema_versions on delete cascade,
  ref text not null,
  struct_hash text not null,
  record text not null,
  primary key (version_id, ref)
);
create table relationships (
  version_id text not null references schema_versions on delete cascade,
  record text not null
);
create index relationships_by_version on relationships (version_id);
create table chunks (
  row integer primary key autoincrement,
  version_id text not null references schema_versions on delete cascade,
  id text not null,
  kind text not null,
  ref text not null,
  text text not null,
  model text not null,
  embedding blob not null,
  unique (version_id, id)
);
create index chunks_by_text on chunks (text, model);
create virtual table chunks_fts using fts5 (text, tokenize = 'porter unicode61');
create trigger chunks_added after insert on chunks
begin insert into chunks_fts (rowid, text) values (new.row, new.text); end;
create trigger chunks_removed after delete on chunks
begin delete from chunks_fts where rowid = old.row; end;

create table jobs (
  id text primary key,
  connection_id text not null,
  created_at text not null,
  record text not null
);
create index jobs_by_connection on jobs (connection_id, created_at);

create table glossary_terms (
  connection_id text not null,
  name text not null,  -- the term in lower case, so it can't be added twice
  record text not null,
  primary key (connection_id, name)
);
create table verified_queries (
  id text primary key,
  connection_id text not null,
  record text not null
);
create index verified_queries_by_connection on verified_queries (connection_id);

create table write_requests (
  id text primary key,
  connection_id text not null,
  requested_by text not null,
  approved_by text,
  approval_kind text,
  state text not null,
  sql text not null,
  sql_hash text not null,
  preview text not null,
  ids_hash text not null,
  idempotency_key text not null unique,
  expires_at text not null,
  outcome text,
  created_at text not null,
  updated_at text not null
);
create table audit_log (
  id integer primary key autoincrement,
  at text not null,
  actor text not null,
  action text not null,
  request_id text not null,
  details text not null
);
create trigger audit_log_no_update before update on audit_log
begin select raise(abort, 'the audit log is append-only'); end;
create trigger audit_log_no_delete before delete on audit_log
begin select raise(abort, 'the audit log is append-only'); end;

create table turns (
  id integer primary key autoincrement,
  connection_id text not null,
  conversation_id text not null,
  record text not null
);
create index turns_by_conversation on turns (connection_id, conversation_id, id);
create table traces (
  id text primary key,
  connection_id text not null,
  created_at text not null,
  record text not null
);
create index traces_by_time on traces (connection_id, created_at);
