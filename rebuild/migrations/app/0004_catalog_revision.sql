CREATE TABLE public.dentro_app_catalog_revision (
 contest_id varchar(96) NOT NULL, revision bigint NOT NULL CHECK (revision > 0),
 payload_digest char(64) NOT NULL, PRIMARY KEY (contest_id, revision)
)
