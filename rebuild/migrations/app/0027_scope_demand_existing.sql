INSERT INTO public.dentro_app_scope_demand (scope)
SELECT DISTINCT
 CASE s.value->>'level'
  WHEN 'federal' THEN 'federal:'||p.power||':-:-'
  WHEN 'state' THEN 'state:'||p.power||':'||(g.value->>'uf')||':-'
  WHEN 'municipal' THEN 'municipal:'||p.power||':'||(g.value->>'uf')||':'||c.city
 END
FROM public.dentro_app_account a
CROSS JOIN LATERAL jsonb_array_elements(a.preferences->'scopes') s(value)
CROSS JOIN LATERAL jsonb_array_elements_text(s.value->'powers') p(power)
LEFT JOIN LATERAL jsonb_array_elements(a.preferences->'states') g(value) ON s.value->>'level'<>'federal'
LEFT JOIN LATERAL jsonb_array_elements_text(g.value->'cities') c(city) ON s.value->>'level'='municipal'
WHERE s.value->>'level'='federal'
   OR (s.value->>'level'='state' AND g.value IS NOT NULL)
   OR (s.value->>'level'='municipal' AND c.city IS NOT NULL)
ON CONFLICT (scope) DO NOTHING
