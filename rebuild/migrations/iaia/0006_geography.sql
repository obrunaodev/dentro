CREATE TABLE public.dentro_iaia_geography (
 geography_id text PRIMARY KEY,
 level text NOT NULL CHECK (level IN ('region', 'uf', 'locality')),
 ibge_code text NOT NULL CHECK (ibge_code ~ '^[0-9]+$'),
 name text NOT NULL CHECK (length(name) BETWEEN 1 AND 240),
 abbreviation text,
 kind text NOT NULL,
 parent_id text REFERENCES public.dentro_iaia_geography(geography_id),
 first_snapshot char(64) NOT NULL REFERENCES public.dentro_iaia_geography_snapshot(snapshot_digest),
 last_snapshot char(64) NOT NULL REFERENCES public.dentro_iaia_geography_snapshot(snapshot_digest),
 UNIQUE (level, ibge_code),
 CHECK (geography_id = 'ibge:' || level || ':' || ibge_code),
 CHECK (
  (level = 'region' AND kind = 'region' AND parent_id IS NULL AND length(ibge_code) = 1)
  OR (level = 'uf' AND kind IN ('state', 'federal_district') AND parent_id IS NOT NULL AND parent_id LIKE 'ibge:region:%' AND length(ibge_code) = 2)
  OR (level = 'locality' AND kind IN ('municipality', 'federal_district_locality', 'state_district') AND parent_id IS NOT NULL AND parent_id = 'ibge:uf:' || left(ibge_code, 2) AND length(ibge_code) = 7)
 )
)
