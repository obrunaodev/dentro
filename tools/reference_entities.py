"""Map declared publisher entities to official locality identities using explicit metadata rules."""
import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urlencode


def identity(text):
    return re.sub(r'[^a-z0-9]', '', ''.join(char for char in unicodedata.normalize('NFKD', text.casefold())
                                          if not unicodedata.combining(char)))


class EntityOptions(HTMLParser):
    def __init__(self, field):
        super().__init__()
        self.field, self.selected, self.value, self.parts, self.items = field, False, None, [], []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'select':
            self.selected = attrs.get('name') == self.field
        if tag == 'option' and self.selected:
            self.value, self.parts = attrs.get('value'), []

    def handle_data(self, text):
        if self.selected and self.value:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag == 'option' and self.selected and self.value:
            self.items.append((self.value, ''.join(self.parts).strip()))
            self.value = None
        if tag == 'select':
            self.selected = False


def entity_sources(cache, policy, cities, make_source):
    entries = []
    city_index = {(city['state'], identity(city['name'])): city for city in cities.values()}
    for provider in policy['providers']:
        parser = EntityOptions(policy['entity_field'])
        parser.feed((cache / provider['file']).read_text())
        for entity_id, label in parser.items:
            for rule in policy['prefix_rules']:
                if not identity(label).startswith(identity(rule['prefix'])):
                    continue
                city_name = identity(label)[len(identity(rule['prefix'])):]
                city = city_index.get((provider['state'], city_name))
                if city is None:
                    continue
                url = provider['url'] + '?' + urlencode({policy['entity_field']: entity_id})
                query = {**policy['query'], policy['entity_field']: entity_id}
                entries.append(make_source('Diário · ' + label, url, 'municipal', rule['branch'],
                    city['state'], city['id'], provider['url'], 'gazette', entity_id=entity_id,
                    protocol={**policy['protocol'], 'request': {'url': provider['url'], 'query': query}}))
                break
    return entries
