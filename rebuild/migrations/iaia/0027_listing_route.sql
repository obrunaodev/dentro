CREATE TABLE public.dentro_iaia_listing_route (
 source_key text NOT NULL CHECK (length(source_key) BETWEEN 1 AND 120),
 listing_key text NOT NULL CHECK (length(listing_key) BETWEEN 1 AND 120),
 generation integer NOT NULL CHECK (generation > 0),
 policy jsonb NOT NULL CHECK (jsonb_typeof(policy) = 'object'),
 active_inputs jsonb,
 history jsonb NOT NULL CHECK (jsonb_typeof(history) = 'array'),
 PRIMARY KEY (source_key, listing_key)
)
