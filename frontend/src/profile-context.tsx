import React from 'react';

/** Offer personal context only while the selected contest remains eligible. */
export function ProfileContext({ allowed, checked, onChange }: {
  allowed: boolean; checked: boolean; onChange: (checked: boolean) => void;
}) {
  if (!allowed) return <p className="detail-note">Inscrições encerradas ou concurso homologado: a conversa usa os documentos e dados oficiais, sem análise do seu perfil.</p>;
  return <label className="check"><input type="checkbox" checked={checked} onChange={event => onChange(event.target.checked)} /> Incluir meu perfil</label>;
}
