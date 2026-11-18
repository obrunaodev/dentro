CREATE TABLE public.dentro_iaia_catalog_recheck_cursor (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 after_sequence bigint NOT NULL DEFAULT 0 CHECK (after_sequence >= 0),
 after_reviewed_at timestamptz NOT NULL DEFAULT '-infinity',
 after_proof char(64) NOT NULL DEFAULT repeat('0',64) CHECK (after_proof ~ '^[0-9a-f]{64}$'),
 until_sequence bigint CHECK (until_sequence >= after_sequence),
 until_reviewed_at timestamptz,
 next_cycle_at timestamptz NOT NULL DEFAULT '-infinity',
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK ((until_sequence IS NULL)=(until_reviewed_at IS NULL))
);
