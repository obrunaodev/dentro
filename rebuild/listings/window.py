"""Explicit bounded daily observations, independent of publisher routes."""
from datetime import date, timedelta
from rebuild.listings.protocol import validate_inputs


def daily_inputs(*, observation, day, earliest, latest, lookback_days, url_template,
                 adapter, revision=1):
    """Build an inclusive recent-date window clipped to explicit archive bounds."""
    if not isinstance(observation, str) or not 1 <= len(observation) <= 120:
        raise ValueError('Bounded observation identity required')
    if type(lookback_days) is not int or not 1 <= lookback_days <= 366:
        raise ValueError('Lookback must be between 1 and 366 days')
    if any(type(value) is not str for value in (day, earliest, latest)):
        raise ValueError('ISO calendar dates required')
    observed, lower, upper = [date.fromisoformat(value) for value in (day, earliest, latest)]
    if [value.isoformat() for value in (observed, lower, upper)] != [day, earliest, latest]:
        raise ValueError('Canonical ISO calendar dates required')
    if not lower <= upper <= observed:
        raise ValueError('Archive bounds must end on or before observation day')
    if not isinstance(url_template, str) or url_template.count('{date}') != 1:
        raise ValueError('One explicit date placeholder required')
    start = max(lower, observed - timedelta(days=lookback_days - 1))
    if start > upper:
        raise ValueError('Observation window does not intersect archive bounds')
    dates = [(start + timedelta(days=index)).isoformat() for index in range((upper-start).days+1)]
    inputs = {'adapter': adapter, 'revision': revision,
              'pages': [url_template.replace('{date}', value) for value in dates],
              'observation': {'key': observation, 'day': day, 'earliest': earliest,
                              'latest': latest, 'lookback_days': lookback_days, 'url_template': url_template}}
    validate_inputs(inputs)
    return inputs
