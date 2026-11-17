CREATE TABLE public.dentro_iaia_pixel_character_state (
 native_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 ocr_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_ocr_candidate(candidate_id),
 native_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 verification_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_pixel_verification_policy(revision),
 word integer NOT NULL CHECK (word BETWEEN 0 AND 99999),
 character integer NOT NULL CHECK (character BETWEEN 0 AND 4095),
 support_seen boolean NOT NULL,
 dispute_seen boolean NOT NULL,
 pending_seen boolean NOT NULL,
 CHECK (support_seen OR dispute_seen OR pending_seen),
 PRIMARY KEY(native_candidate_id,ocr_candidate_id,native_policy_revision,verification_policy_revision,word,character)
)
