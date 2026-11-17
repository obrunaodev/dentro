ALTER TABLE public.dentro_app_official_catalog_projection
 ADD CONSTRAINT official_projection_opening_act
 FOREIGN KEY (act_id, contest_id) REFERENCES public.dentro_app_official_opening_act(act_id, contest_id)
