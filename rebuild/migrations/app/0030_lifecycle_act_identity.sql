CREATE INDEX dentro_app_lifecycle_act_identity
 ON public.dentro_app_official_lifecycle_revision USING gin ((payload->'acts') jsonb_path_ops)
