-- An act is linked to at most one portal publication.
CREATE UNIQUE INDEX dentro_iaia_inlabs_link_act ON public.dentro_iaia_inlabs_link (publication_day, section, id_materia)
    WHERE state = 'linked'
