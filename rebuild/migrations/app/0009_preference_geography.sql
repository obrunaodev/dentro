CREATE TABLE public.dentro_app_preference_geography (
 geography_id varchar(40) PRIMARY KEY, level text NOT NULL CHECK (level IN ('uf','locality')),
 ibge_code varchar(7) NOT NULL, name varchar(240) NOT NULL, abbreviation varchar(2),
 kind text NOT NULL CHECK (kind IN ('state','federal_district','municipality','federal_district_locality','state_district')),
 parent_id varchar(40), snapshot_digest char(64) NOT NULL CHECK (snapshot_digest ~ '^[a-f0-9]{64}$'),
 source_checked_at timestamptz NOT NULL, source_url text NOT NULL,
 UNIQUE (level, ibge_code),
 CHECK ((level='uf' AND kind IN ('state','federal_district') AND length(ibge_code)=2 AND abbreviation IS NOT NULL AND parent_id IS NULL)
 OR (level='locality' AND kind IN ('municipality','federal_district_locality','state_district') AND length(ibge_code)=7 AND abbreviation IS NULL AND parent_id IS NOT NULL))
)
