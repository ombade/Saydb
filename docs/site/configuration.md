# Configuration

Settings come from three places. Later ones win:

1. `dbsay.toml` in the current folder, or the file passed as `settings_file=` (`--config` on the command line);
2. `DBSAY_*` environment variables: `DBSAY_READ_DSN`, and a double underscore for a section, `DBSAY_LLM__API_KEY`, `DBSAY_EXECUTION__ROW_CAP`;
3. a `DbSayConfig` built in code and passed to `DbSay.connect(config)`.

A missing or wrong setting raises `ConfigError` with the setting's name, never its value.

## Top level

| Setting | Default | |
| --- | --- | --- |
| `read_dsn` | required | connection string of a select-only role: `postgresql://`, `mysql://`, `mongodb://` or `mongodb+srv://` |
| `write_dsn` | none | connection string of the write role; none means writes are off |
| `embedding_model` | `BAAI/bge-small-en-v1.5` | runs locally with fastembed |
| `state_path` | `~/.dbsay` | holds `state.sqlite`: schema, descriptions, traces, write requests. No passwords. |
| `allow_insecure_read_credentials` | `false` | start even if the read role can change data |

## `[llm]`

| Setting | Default | |
| --- | --- | --- |
| `base_url` | required | any OpenAI-compatible endpoint |
| `api_key` | required | set it as `DBSAY_LLM__API_KEY` |
| `model` | required | |
| `small_model` | none | for the rewrite and completeness steps; `model` when unset |
| `temperature` | 0.0 | |
| `max_output_tokens` | 4000 | |
| `request_timeout_s` | 60 | |
| `max_retries` | 4 | on rate limits and server errors |

## `[budget]`, per question

| Setting | Default |
| --- | --- |
| `max_llm_calls_per_question` | 8 |
| `max_tool_calls_per_question` | 6 |
| `max_generation_attempts` | 3 |
| `max_tokens_per_question` | 60000 |
| `question_deadline_s` | 45 |

## `[execution]`

| Setting | Default | |
| --- | --- | --- |
| `statement_timeout_ms` | 15000 | set on the database session |
| `row_cap` | 1000 | rows returned; `Answer.truncated` says when more existed |
| `write_lock_timeout_ms` | 3000 | how long a write waits for row locks |
| `approval_ttl_s` | 600 | how long a write proposal can be approved |

## `[ingestion]`

| Setting | Default | |
| --- | --- | --- |
| `describe_tables` | true | have the model write table descriptions; off means names only |
| `describe_batch_tables` | 20 | tables per description call |
| `sample_distinct_values` | true | sample values of short text columns; never personal columns |
| `max_distinct_values` | 25 | |
| `include_schemas` | all; on MongoDB the one in `read_dsn` | for example `["public", "sales"]`; on MongoDB these are databases |
| `exclude_schemas` | system schemas | |

## `[retrieval]`

| Setting | Default | |
| --- | --- | --- |
| `top_k_tables` | 10 | tables described in full to the model |
| `max_context_tokens` | 8000 | tables past this are listed by name only |
| `methods` | `["vector", "keyword"]` | |

## `[egress]`

dbsay checks every address before it connects, so a connection string can't point it at your internal network. By default it allows only public addresses, ports 5432, 6543, 3306 and 27017, and TLS with a verified certificate.

| Setting | Default | |
| --- | --- | --- |
| `allow_cidrs` | none | private ranges you trust, for example `["10.20.0.0/16"]` |
| `allowed_ports` | 5432, 6543, 3306, 27017 | |
| `require_tls` | true | |
| `ca_file` | none | for a private CA, such as Amazon RDS |
| `enabled` | true | off allows any address; only for a program whose operator writes every connection string |

For a database on your own machine:

```toml
[egress]
allow_cidrs = ["127.0.0.1/32"]
require_tls = false
```
