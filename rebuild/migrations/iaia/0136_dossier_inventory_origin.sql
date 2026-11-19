CREATE TABLE public.dentro_iaia_dossier_inventory_origin (
 contest_id uuid,
 generation bigint CHECK (generation > 0),
 attempt smallint CHECK (attempt BETWEEN 1 AND 3),
 source_url text,
 content_digest char(64) REFERENCES public.dentro_iaia_dossier_body(content_digest),
 FOREIGN KEY (contest_id,generation) REFERENCES public.dentro_iaia_dossier_evidence_generation(contest_id,generation),
 PRIMARY KEY (contest_id,generation,attempt,source_url,content_digest)
)
