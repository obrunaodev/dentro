CREATE TABLE public.dentro_iaia_original_component (
    contest_id uuid NOT NULL,
    source_url text NOT NULL,
    signed_digest char(64) NOT NULL,
    proof_id char(64) NOT NULL CHECK (proof_id ~ '^[0-9a-f]{64}$'),
    component_role text NOT NULL CHECK (component_role IN ('gazette_article','opening_pdf')),
    component_url text NOT NULL,
    content_digest char(64) NOT NULL,
    PRIMARY KEY (contest_id,source_url,signed_digest,proof_id,component_role),
    FOREIGN KEY (contest_id,source_url,signed_digest)
        REFERENCES public.dentro_iaia_original_acquisition(contest_id,source_url,content_digest),
    FOREIGN KEY (contest_id,component_url,content_digest)
        REFERENCES public.dentro_iaia_original_acquisition(contest_id,source_url,content_digest)
)
