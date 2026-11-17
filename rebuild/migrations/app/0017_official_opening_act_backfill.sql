INSERT INTO public.dentro_app_official_opening_act (act_id, contest_id)
SELECT DISTINCT (payload#>>'{effective_scope,act_id}')::uuid, contest_id
FROM public.dentro_app_official_catalog_revision
WHERE payload->>'variant'='reference' AND payload#>>'{opening,kind}'='opening'
