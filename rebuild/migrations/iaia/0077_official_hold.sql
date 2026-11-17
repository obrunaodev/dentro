CREATE TABLE public.dentro_iaia_official_hold (
 cause_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 kind text NOT NULL CHECK (kind IN ('review_withdrawn','route_revoked','route_replaced')),
 review_proof_id char(64) REFERENCES public.dentro_iaia_act_scope(proof_id),
 source_key text,
 listing_key text,
 route_generation integer CHECK (route_generation > 0),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (
   (kind='review_withdrawn' AND review_proof_id IS NOT NULL
       AND source_key IS NULL AND listing_key IS NULL AND route_generation IS NULL)
   OR
   (kind IN ('route_revoked','route_replaced') AND review_proof_id IS NULL
       AND source_key IS NOT NULL AND listing_key IS NOT NULL AND route_generation IS NOT NULL)
 ),
 UNIQUE (review_proof_id),
 UNIQUE (source_key,listing_key,route_generation),
 -- Official outbox dependencies retain their route. Disposable test routes can still be cleaned up.
 FOREIGN KEY (source_key,listing_key) REFERENCES public.dentro_iaia_listing_route(source_key,listing_key) ON DELETE CASCADE
)
