CREATE INDEX dentro_iaia_directory_scope_checks
 ON public.dentro_iaia_directory_check (scope_key, retrieved_at DESC, check_id DESC)
