CREATE TABLE public.dentro_iaia_catalog_result (
 contest_id varchar(96) NOT NULL, revision bigint NOT NULL CHECK (revision > 0),
 payload jsonb NOT NULL, payload_digest char(64) NOT NULL,
 provenance text NOT NULL CHECK (provenance = 'SYNTHETIC'),
 PRIMARY KEY (contest_id, revision)
)
