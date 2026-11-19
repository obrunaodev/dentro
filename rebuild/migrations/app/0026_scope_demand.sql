CREATE TABLE public.dentro_app_scope_demand (
 sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 scope text NOT NULL UNIQUE CHECK (length(scope) BETWEEN 5 AND 64)
)
