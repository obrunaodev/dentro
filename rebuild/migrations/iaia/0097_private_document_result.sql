CREATE TABLE public.dentro_iaia_private_document_result (
 command_id uuid PRIMARY KEY REFERENCES public.dentro_iaia_private_ingest_intent(command_id),
 event_id uuid NOT NULL UNIQUE REFERENCES public.dentro_iaia_transfer_outbox(message_id),
 state text NOT NULL CHECK (state IN ('ready','failed','purged')),
 finished_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
