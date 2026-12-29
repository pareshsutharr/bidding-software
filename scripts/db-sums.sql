-- One line for each table of schema "gem": its rows and a checksum of all their values. Two copies are the
-- same if these lines are the same.
\pset format unaligned
\pset tuples_only on
SET timezone = 'UTC';
SET extra_float_digits = 1;
SELECT format('SELECT %L || '' '' || count(*) || '' '' || coalesce(md5(string_agg(md5(t::text), '''' ORDER BY md5(t::text) COLLATE "C")), ''-'') FROM gem.%I t', tablename, tablename)
FROM pg_tables WHERE schemaname = 'gem' ORDER BY tablename COLLATE "C" \gexec
SELECT 'indexes ' || count(*) FROM pg_indexes WHERE schemaname = 'gem';
SELECT 'constraints ' || contype::text || ' ' || count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid = connamespace
WHERE nspname = 'gem' AND contype::text <> 'n' GROUP BY contype::text ORDER BY contype::text COLLATE "C";
SELECT 'triggers ' || count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = tgrelid JOIN pg_namespace n ON n.oid = relnamespace
WHERE nspname = 'gem' AND NOT tgisinternal;
SELECT 'sequences ' || string_agg(sequencename || '=' || coalesce(last_value::text, '-'), ',' ORDER BY sequencename COLLATE "C")
FROM pg_sequences WHERE schemaname = 'gem';
