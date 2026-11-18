ALTER TABLE public.dentro_app_command_outbox
 ADD COLUMN ack jsonb,
 ADD COLUMN acknowledged_at timestamptz,
 ADD CONSTRAINT private_command_ack_pair CHECK ((ack IS NULL) = (acknowledged_at IS NULL))
