"""Check CNJ roster boundaries with synthetic court listings."""
import unittest

from rebuild.institutions.directory_html import ListingError, Tree, one
from rebuild.institutions.directory_roster import regional_courts


URL = 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
HEADING = 'Tribunais Regionais Federais:'
POLICY = {'url': URL, 'section_title': HEADING, 'profile_path_pattern': r'tribunal-regional-federal-[a-z0-9-]+/'}


def court(number):
    slug = f'tribunal-regional-federal-da-{number}a-regiao-trf{number}/'
    return f'<a href="{URL}{slug}">Synthetic TRF {number}</a> <span>(MG)</span>'


def read_rows(content, heading=HEADING, policy=POLICY):
    document = (f'<html><body><div id="roster"><div class="elementor-widget-container"><h4>{heading}</h4>'
                f'<div class="col-sm-12"><p>{content}</p></div></div></div><div><h4>Tribunais de Justiça:</h4>'
                '<p><a href="/other">Adjacent court</a></p></div></body></html>')
    tree = Tree(document).root
    root = one(node for node in tree.nodes('div') if node.attrs.get('id') == 'roster')
    group, members, controls = one(regional_courts(root, policy))
    return group, [(anchor.attrs['href'], name) for anchor, name in members], controls


class RegionalCourtTests(unittest.TestCase):
    def test_observes_one_or_many_courts_and_excludes_adjacent_group(self):
        for count in (1, 2, 7):
            with self.subTest(count=count):
                group, rows, controls = read_rows('<br>'.join(court(i) for i in range(1, count + 1)))
                self.assertEqual((group, controls), (HEADING, []))
                expected = [(f'{URL}tribunal-regional-federal-da-{i}a-regiao-trf{i}/', f'Synthetic TRF {i}')
                            for i in range(1, count + 1)]
                self.assertEqual(rows, expected)

    def test_rejects_partial_rows_and_unaccounted_text(self):
        for content in (court(1).split('<span>')[0], court(1) + '<br>', court(1) + '<br>Unlinked court',
                        court(1) + court(2), court(1).replace('(MG)', 'Loading')):
            with self.subTest(content=content), self.assertRaises(ListingError):
                read_rows(content)

    def test_rejects_a_different_section_or_profile_route(self):
        with self.assertRaises(ListingError):
            read_rows(court(1), 'Tribunais de Justiça:')
        for href in ('https://other.example.gov.br/out/', URL + 'tribunal-de-justica/', 'https://[broken'):
            with self.subTest(href=href), self.assertRaises(ListingError):
                read_rows(f'<a href="{href}">Synthetic court</a> <span>(MG)</span>')

    def test_profile_route_is_configurable_within_reviewed_directory(self):
        source = 'https://other.example.gov.br/profiles/'
        route = source + 'example-1/'
        policy = dict(POLICY, url=source, profile_path_pattern=r'example-[0-9]+/')
        content = f'<a href="{route}">Example one</a> <span>(MG)</span>'
        self.assertEqual(read_rows(content, policy=policy)[1], [(route, 'Example one')])


if __name__ == '__main__':
    unittest.main()
