"""Build public search and lifecycle metadata from collected official evidence."""
import re

from .lifecycle import lifecycle_for_observation, refresh_lifecycle
from .official_context import official_documents


def institution_aliases(institution):
    """Expose common institution names without inventing contest facts."""
    if not isinstance(institution, str):
        raise ValueError('Invalid institution name')
    # Only an acronym literally supplied with the official name is a supported alias.
    return list(dict.fromkeys(re.findall(r'(?<!\w)[A-ZÁÉÍÓÚÂÊÔÃÕÇ]{2,12}(?!\w)', institution)))


def public_lifecycle(item, observations):
    """Combine the selected notice with its identity-matched official annexes and later acts."""
    if not isinstance(item, dict) or not isinstance(observations, list):
        raise ValueError('Invalid public lifecycle evidence')
    # Comparative exams can share edital numbers with a different institution's contest.
    documents = [document for document in official_documents(observations)
                 if document.get('relationship') != 'similar'
                 and (item['source_url'] in (document['url'], document.get('act_url'))
                      or document.get('media_type') == 'application/pdf'
                      or document.get('kind') == 'gazette_act')]
    selected = next((document for document in documents
                     if item['source_url'] in (document['url'], document.get('act_url'))
                     and document.get('pages')), None)
    if selected is None:
        return refresh_lifecycle(item)
    return lifecycle_for_observation({'documents': documents}, selected, item['status'],
                                     item.get('registration_deadline'))
