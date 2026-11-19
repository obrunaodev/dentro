CREATE TABLE public.dentro_iaia_dossier_body (
 content_digest char(64) PRIMARY KEY,
 byte_count integer NOT NULL CHECK (byte_count > 0)
)
