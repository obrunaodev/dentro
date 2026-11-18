ALTER TABLE public.dentro_iaia_official_withdrawal
 ADD COLUMN ack jsonb,
 ADD COLUMN acknowledged_at timestamptz,
 ADD CHECK (ack IS NULL OR (jsonb_typeof(ack)='object' AND octet_length(ack::text)<=4096)) NOT VALID,
 ADD CHECK ((ack IS NULL)=(acknowledged_at IS NULL)) NOT VALID
