CREATE INDEX dentro_iaia_daily_dou_work ON public.dentro_iaia_daily_dou_intake (next_attempt, publication_id)
 WHERE state IN ('discovered','approved') AND conflict_at IS NULL
