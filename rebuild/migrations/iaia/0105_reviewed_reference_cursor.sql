CREATE TABLE public.dentro_iaia_reviewed_reference_cursor (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 after_created_at timestamptz NOT NULL DEFAULT '-infinity',
 after_association char(64) NOT NULL DEFAULT repeat('0',64) CHECK (after_association ~ '^[0-9a-f]{64}$'),
 until_created_at timestamptz CHECK (until_created_at >= after_created_at),
 next_cycle_at timestamptz NOT NULL DEFAULT '-infinity'
)
