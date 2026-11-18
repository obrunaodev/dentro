CREATE TABLE public.dentro_iaia_handoff_opening_authority (
 qualification_id char(64) PRIMARY KEY CHECK (qualification_id ~ '^[0-9a-f]{64}$'),
 origin_id char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_origin(origin_id),
 range_run_id char(64) NOT NULL,
 root_id varchar(96) NOT NULL,
 publication_day date NOT NULL,
 attempt smallint NOT NULL,
 input_digest char(64) NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
 receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[0-9a-f]{64}$'),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object' AND octet_length(evidence::text)<=16384),
 reviewer varchar(120) NOT NULL CHECK (length(reviewer)>0),
 reason varchar(500) NOT NULL CHECK (length(reason)>0),
 issuer_state text NOT NULL DEFAULT 'pending_issuer' CHECK (issuer_state='pending_issuer'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY (range_run_id,root_id,publication_day,attempt)
   REFERENCES public.dentro_iaia_date_range_checkpoint(run_id,root_id,publication_day,attempt)
)
