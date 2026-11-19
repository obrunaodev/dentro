CREATE TABLE public.dentro_iaia_collective_authorization (
 act_key char(64) PRIMARY KEY CHECK (act_key ~ '^[0-9a-f]{64}$'),
 opening_key char(64) NOT NULL CHECK (opening_key ~ '^[0-9a-f]{64}$')
)
