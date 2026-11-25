CREATE TABLE public.dentro_iaia_archive_listing_page (
    run_id char(64) NOT NULL CHECK (run_id ~ '^[0-9a-f]{64}$'),
    root_id varchar(96) NOT NULL CHECK (length(root_id) > 0),
    publication_day date NOT NULL,
    page_number integer NOT NULL CHECK (page_number >= 1),
    terminal boolean NOT NULL,
    receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (run_id, root_id, publication_day, page_number)
)
