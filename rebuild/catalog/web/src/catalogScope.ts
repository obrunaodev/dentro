/** Propagate an explicit national view only to links into the public catalog and its reader. */
export function publicScopeLink(path: string): string {
  if (new URLSearchParams(location.search).get('abrangencia') !== 'brasil') return path;
  const url = new URL(path, location.origin);
  url.searchParams.set('abrangencia', 'brasil');
  return url.pathname + url.search;
}

/** Keep compatible national filters when crossing between active and closed contests. */
export function catalogNavigation(path: string): string {
  const current = new URLSearchParams(location.search);
  if (current.get('abrangencia') !== 'brasil') return path;
  const dest = new URL(publicScopeLink(path),location.origin);
  for (const key of ['area','q','ti','ordem','lotacao']) {
    const value = current.get(key);
    if (value) dest.searchParams.set(key,value);
  }
  return dest.pathname + dest.search;
}
