CREATE TABLE public.dentro_iaia_native_copy_span_decision (
 decision_id char(64) PRIMARY KEY CHECK (decision_id ~ '^[a-f0-9]{64}$'),
 qualification_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_copy_qualification(qualification_id),
 native_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 ocr_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_ocr_candidate(candidate_id),
 start_word integer NOT NULL CHECK (start_word BETWEEN 0 AND 99999),
 end_word integer NOT NULL CHECK (end_word>start_word AND end_word<=100000 AND end_word-start_word<=64),
 native_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 verification_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_pixel_verification_policy(revision),
 decision jsonb NOT NULL CHECK (jsonb_typeof(decision)='object' AND octet_length(decision::text)<=131072),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(native_candidate_id,ocr_candidate_id,native_policy_revision,verification_policy_revision,start_word,end_word,decision_id)
)
