CREATE TABLE public.dentro_iaia_private_document_page (
 command_id uuid NOT NULL REFERENCES public.dentro_iaia_private_document_result(command_id),
 page_number integer NOT NULL CHECK (page_number BETWEEN 1 AND 300),
 text_content text NOT NULL CHECK (octet_length(text_content) BETWEEN 1 AND 20000),
 search_document tsvector GENERATED ALWAYS AS (to_tsvector('simple',text_content)) STORED,
 PRIMARY KEY (command_id,page_number)
)
