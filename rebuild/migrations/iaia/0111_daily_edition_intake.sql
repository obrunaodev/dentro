CREATE TABLE public.dentro_iaia_daily_edition_intake (
 candidate_id char(64) PRIMARY KEY CHECK (candidate_id ~ '^[a-f0-9]{64}$'),
 source_kind text NOT NULL CHECK (source_kind IN ('dou','mg','bh')),
 publication_day date NOT NULL,
 run_id char(64) NOT NULL,
 root_id text NOT NULL,
 checkpoint_attempt smallint NOT NULL,
 receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[a-f0-9]{64}$'),
 candidate jsonb NOT NULL CHECK (jsonb_typeof(candidate)='object' AND octet_length(candidate::text)<=65536),
 state text NOT NULL DEFAULT 'discovered' CHECK (state IN ('discovered','captured','approved','queued','existing','held')),
 next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
 attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
 lease uuid,
 leased_until timestamptz,
 conflict_at timestamptz,
 manifest jsonb CHECK (jsonb_typeof(manifest)='object' AND octet_length(manifest::text)<=131072),
 approval jsonb CHECK (jsonb_typeof(approval)='object' AND octet_length(approval::text)<=16384),
 issue text,
 FOREIGN KEY (run_id,root_id,publication_day,checkpoint_attempt)
  REFERENCES public.dentro_iaia_date_range_checkpoint(run_id,root_id,publication_day,attempt),
 CHECK ((lease IS NULL)=(leased_until IS NULL)),
 CHECK (state NOT IN ('captured','approved','queued','existing') OR manifest IS NOT NULL),
 CHECK (state NOT IN ('approved','queued','existing') OR approval IS NOT NULL)
)
