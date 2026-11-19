"""Project saved preferences into shared, anonymous discovery demand."""


def demands(preferences):
    """Enumerate independent government scopes without a user or career identifier."""
    states = preferences['states']
    for scope in preferences['scopes']:
        level = scope['level']
        if level == 'federal':
            # Federal journals are nationwide. Workplace stays a catalog filter.
            places = [(None, None)]
        elif level == 'state':
            places = [(state['uf'], None) for state in states]
        else:
            places = [(state['uf'], city) for state in states for city in state['cities']]
        for power in sorted(scope['powers']):
            for uf, city in sorted(places):
                yield f'{level}:{power}:{uf or "-"}:{city or "-"}'


def remember(connection, preferences):
    """Store each shared request once, in delivery visibility order."""
    keys = list(demands(preferences))
    if not keys:
        return
    # Sequence allocation alone does not guarantee transaction commit order.
    connection.execute('SELECT pg_advisory_xact_lock(1313091)')
    connection.execute('''INSERT INTO public.dentro_app_scope_demand (scope)
        SELECT unnest(%s::text[]) ON CONFLICT (scope) DO NOTHING''', (keys,))
