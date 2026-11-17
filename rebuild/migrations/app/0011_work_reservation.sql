CREATE TABLE public.dentro_app_work_reservation (
 owner_id uuid NOT NULL REFERENCES public.dentro_app_account(owner_id),
 request_id uuid NOT NULL,
 handle uuid,
 alias_handle uuid,
 kind text CHECK (kind IN ('refresh','history','upload')),
 scope_id varchar(96) CHECK (scope_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]*$'),
 scope_revision bigint CHECK (scope_revision BETWEEN 1 AND 9007199254740991),
 max_bytes integer CHECK (max_bytes BETWEEN 0 AND 26214400),
 settled_bytes integer,
 state text CHECK (state IN ('reserved','expired','dispatched','completed','failed','cancelled')),
 expires_at timestamptz,
 dispatch_id uuid,
 PRIMARY KEY (owner_id, request_id),
 UNIQUE (owner_id, handle),
 UNIQUE (owner_id, dispatch_id),
 FOREIGN KEY (owner_id, alias_handle) REFERENCES public.dentro_app_work_reservation(owner_id, handle),
 CHECK (
   (handle IS NULL AND alias_handle IS NOT NULL AND kind IS NULL AND scope_id IS NULL
    AND scope_revision IS NULL AND max_bytes IS NULL AND settled_bytes IS NULL
    AND state IS NULL AND expires_at IS NULL AND dispatch_id IS NULL)
   OR
   (handle IS NOT NULL AND alias_handle IS NULL AND kind IS NOT NULL AND scope_id IS NOT NULL
    AND scope_revision IS NOT NULL AND max_bytes IS NOT NULL AND state IS NOT NULL
    AND expires_at IS NOT NULL AND (kind = 'upload') = (max_bytes > 0)
    AND ((state IN ('reserved','expired')) = (dispatch_id IS NULL))
    AND ((state = 'completed') = (settled_bytes IS NOT NULL))
    AND (settled_bytes IS NULL OR settled_bytes BETWEEN (kind = 'upload')::integer AND max_bytes))
 )
)
