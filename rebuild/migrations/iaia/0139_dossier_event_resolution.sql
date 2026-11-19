CREATE TABLE public.dentro_iaia_dossier_event_resolution (
 contest_id uuid NOT NULL,
 generation bigint NOT NULL,
 attempt smallint NOT NULL CHECK (attempt BETWEEN 1 AND 3),
 proof jsonb NOT NULL CHECK (jsonb_typeof(proof) = 'object'),
 proof_digest char(64) NOT NULL CHECK (proof_digest ~ '^[a-f0-9]{64}$'),
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (contest_id,generation,attempt),
 FOREIGN KEY (contest_id,generation)
   REFERENCES public.dentro_iaia_dossier_evidence_generation(contest_id,generation),
 CHECK (proof->>'state' IS NOT NULL AND proof->>'state' IN ('resolved','pending')),
 CHECK ((proof->>'state' = 'resolved' AND proof ? 'event' AND NOT proof ? 'issue')
     OR (proof->>'state' = 'pending' AND proof ? 'issue' AND NOT proof ? 'event'))
)
