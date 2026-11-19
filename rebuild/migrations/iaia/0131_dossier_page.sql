CREATE TABLE public.dentro_iaia_dossier_page (
 content_digest char(64) REFERENCES public.dentro_iaia_dossier_body(content_digest),
 page integer CHECK (page > 0),
 text_content text,
 issue text,
 PRIMARY KEY(content_digest,page),
 CHECK ((text_content IS NULL) <> (issue IS NULL))
)
