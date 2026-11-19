CREATE INDEX dentro_iaia_dossier_inventory_due
 ON public.dentro_iaia_dossier_inventory_scan(next_attempt,contest_id,generation,observation)
 WHERE state='inventorying'
