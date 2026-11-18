CREATE UNIQUE INDEX dentro_iaia_contest_opening_signed_edition
 ON public.dentro_iaia_contest_opening (
   (observation#>>'{issuer,institution_id}'),
   (ltrim(split_part(observation#>>'{opening,number}','/',1),'0')),
   (left(observation#>>'{opening,act_date}',4))
 ) WHERE review_proof_id=anchor_proof_id
