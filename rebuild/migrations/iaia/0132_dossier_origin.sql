CREATE TABLE public.dentro_iaia_dossier_origin (
 candidate_id char(64) REFERENCES public.dentro_iaia_contest_dossier(candidate_id),
 source_url text,
 content_digest char(64) NOT NULL REFERENCES public.dentro_iaia_dossier_body(content_digest),
 PRIMARY KEY(candidate_id,source_url,content_digest)
)
