ALTER TABLE public.dentro_iaia_handoff_replacement_row
 ADD COLUMN reviewed_anchor_id char(64) REFERENCES public.dentro_iaia_handoff_replacement_row(proof_id),
 ADD COLUMN successor_scan_id char(64) REFERENCES public.dentro_iaia_listing_scan(scan_id),
 ADD UNIQUE (reviewed_anchor_id, successor_scan_id),
 ADD CHECK ((reviewed_anchor_id IS NULL)=(successor_scan_id IS NULL)
         AND (reviewed_anchor_id IS NULL OR reviewed_anchor_id<>proof_id))
