-- generate.py writes this file; it loads data.sql itself before adding foreign keys.
\set ON_ERROR_STOP on
\i /scale/schema.sql
