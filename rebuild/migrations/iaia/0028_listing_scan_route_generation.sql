ALTER TABLE public.dentro_iaia_listing_scan
 ADD COLUMN route_generation integer CHECK (route_generation > 0)
