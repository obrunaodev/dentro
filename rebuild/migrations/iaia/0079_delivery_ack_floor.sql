ALTER TABLE public.dentro_iaia_transfer_lane
 ADD COLUMN acknowledged_through bigint NOT NULL DEFAULT 0,
 ADD CHECK (acknowledged_through BETWEEN 0 AND allocated)
