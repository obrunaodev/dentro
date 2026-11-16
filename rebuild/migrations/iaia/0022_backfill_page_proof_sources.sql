UPDATE public.dentro_iaia_municipal_page_proof p
 SET source_digest = a.source_digest
 FROM public.dentro_iaia_municipal_act_reader a
 WHERE p.observation_id = a.observation_id AND p.source_digest IS NULL
