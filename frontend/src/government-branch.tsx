import React from 'react';
import type { CatalogItem } from './api';
import { governmentBranches } from './regions';

/** Display only a declared government power and mark unclassified records explicitly. */
export function GovernmentBranchLabel({ item }: { item: CatalogItem }) {
  const branch = item.details?.branch || item.branch;
  const confirmed = !item.branch_unconfirmed && branch !== undefined;
  return <small className={confirmed ? 'branch-label' : 'branch-label branch-unconfirmed'}>
    {confirmed ? governmentBranches.find(entry => entry.value === branch)?.label : 'Poder a confirmar'}
  </small>;
}
