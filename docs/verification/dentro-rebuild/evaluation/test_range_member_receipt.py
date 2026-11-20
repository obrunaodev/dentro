"""Check independent member assessment against locally generated evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from range_member_receipt import assess_members
from range_receipt import canonical, digest


WINDOW = ['2026-11-02', '2026-11-08']
DIRECTORY = 'https://directory.example.gov.br/roster'
MEMBER = 'https://shared.example.gov.br/agency'
ARCHIVE = MEMBER + '/concursos'
TARGET = ARCHIVE + '/edital'
OTHER = 'https://shared.example.gov.br/other/concursos'
PROFILES = {'directory': {'directory': {'scope': 'Roster', 'navigation': [], 'container': 'div#members',
                                      'member_row': 'p', 'members': 'a', 'url_pattern': r'https://[^ ]+'},
                          'member_discovery': {'official_suffixes': ['gov.br'],
                                               'shared_hosts': ['shared.example.gov.br']}}}
ROOTS = {'directory': DIRECTORY}
ROSTER = f'<div id="members"><p><a href="{MEMBER}">Agency</a></p></div>'.encode()
HOME = f'<h1>Agency</h1><a href="{ARCHIVE}">Concursos</a><a href="{OTHER}">Concursos</a>'.encode()
COLLECTION = '<h1>Concursos Públicos | Agency</h1>'.encode()
TRF5_TITLE = 'Portal TRF5 - Concursos e Seleções'
LEAD = {'url': TARGET, 'listing_url': ARCHIVE, 'date': '2026-11-04', 'title': 'Concurso atual',
        'kind': 'institution_archive_lead', 'date_origin': 'component_publication_time'}
ROW = b'<div class="paragraph"><a href="edital">Concurso atual</a><time itemprop="datePublished" datetime="2026-11-04"></time></div>'
ROW = ROW.replace(b'href="edital"', f'href="{TARGET}"'.encode())


class MemberReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        (self.work / 'bodies').mkdir()
        self.rosters = self.work / 'rosters.jsonl'
        self.members = self.work / 'members.jsonl'
        self.roster({'url': MEMBER, 'name': 'Agency'}, ROSTER)

    def request(self, url, raw, parent=None):
        key = digest(raw)
        (self.work / 'bodies' / key).write_bytes(raw)
        return {'url': url, 'status': 200, 'method': 'GET', 'cached': False,
                'parent': parent, 'sha256': key, 'bytes': len(raw)}

    def checkpoint(self, path, result):
        receipt = digest(canonical(result))
        path.write_bytes(canonical({'receipt_digest': receipt, 'result': result}) + b'\n')
        return receipt

    def roster(self, claimed, raw):
        request = self.request(DIRECTORY, raw)
        coverage = {'scope': 'Roster', 'url': DIRECTORY, 'sha256': request['sha256'], 'members': [claimed]}
        receipt = self.checkpoint(self.rosters, {'root': {'id': 'directory'}, 'root_url': DIRECTORY,
                                                'window': WINDOW, 'day': WINDOW[0],
                                                'directory_coverage': coverage, 'requests': [request]})
        self.source = {'directory_root': 'directory', 'directory_url': DIRECTORY,
                       'directory_sha256': request['sha256'], 'directory_receipt': receipt,
                       'member_url': MEMBER, 'member_name': 'Agency'}

    def member(self, *, home=HOME, page=COLLECTION, archive=ARCHIVE, leads=(), collections=None, index=None):
        requests = [self.request(MEMBER, home), self.request(archive, page, MEMBER)]
        key = 'member-' + digest(canonical(['directory', MEMBER]))
        coverage = {'kind': 'member_archive_discovery', 'scope': MEMBER,
                    'pages': [{'url': entry['url'], 'sha256': entry['sha256']} for entry in requests],
                    'archive_urls': [archive] if collections is None else collections}
        if index is not None:
            coverage['publication_indexes'] = [index]
        self.checkpoint(self.members, {'root': {'id': key}, 'root_url': MEMBER, 'window': WINDOW, 'day': WINDOW[0],
                                       'member_source': self.source, 'requests': requests, 'publications': leads,
                                       'archive_coverage': [coverage], 'editions': [], 'state': 'partial',
                                       'gaps': [{'reason': 'member_archive_window_unqualified'}]})

    def assess(self, roots=ROOTS, profiles=PROFILES):
        return assess_members(self.rosters, [self.members], roots, profiles)

    def test_recognizes_exact_member_owned_collection_and_dated_lead(self):
        self.member(page=COLLECTION + ROW, leads=[LEAD])
        report = self.assess()
        self.assertEqual(report['members'], 1)
        self.assertEqual(report['groups'], {'directory': {'archive_found': 1, 'dated_leads': 1}})

    def test_rejects_omitted_roster_member_and_relabels(self):
        updated = ROSTER.replace(b'</div>', b'<p><a href="/other">Second Agency</a></p></div>')
        for raw, name in ((updated, 'Agency'), (ROSTER, 'Invented')):
            with self.subTest(name=name, raw=raw):
                self.roster({'url': MEMBER, 'name': name}, raw)
                self.member()
                with self.assertRaisesRegex(ValueError, 'Claimed roster differs'):
                    self.assess()

    def test_rejects_missing_configured_directory(self):
        self.member()
        profiles = {**PROFILES, 'missing': PROFILES['directory']}
        with self.assertRaisesRegex(ValueError, 'Missing official roster'):
            self.assess(profiles=profiles)

    def test_rejects_page_without_member_owned_navigation(self):
        for home, archive in ((HOME, OTHER), (b'<h1>Agency</h1>', ARCHIVE)):
            self.member(home=home, archive=archive)
            with self.subTest(home=home, archive=archive), self.assertRaisesRegex(ValueError, 'in-scope'):
                self.assess()

    def test_rejects_article_mislabeled_as_archive(self):
        self.member(page=b'<h1>Concurso atual</h1>')
        with self.assertRaisesRegex(ValueError, 'verified collection headings'):
            self.assess()

    def test_recognizes_collection_titles_on_exact_routes(self):
        cases = (
            ('/index.php/concursos-e-selecoes', TRF5_TITLE),
            ('/index.php/concursos-selecoes', TRF5_TITLE),
            ('/concursos/', 'Concursos e Seleções – TRF5'),
            ('/concursos', 'TRF5 | Área institucional | Portal Concursos e Seleções'),
            ('?page_id=483', 'Concursos e Seleções — TRF5'),
        )
        for suffix, title in cases:
            with self.subTest(suffix=suffix, title=title):
                archive = MEMBER + suffix
                self.member(archive=archive, home=f'<a href="{archive}">Concursos</a>'.encode(),
                            page=(f'<html><head><title>{title}</title></head>'
                                  '<body><div>Concursos e Seleções</div></body></html>').encode())
                self.assertEqual(self.assess()['groups'], {'directory': {'archive_found': 1, 'dated_leads': 0}})

    def test_rejects_titles_without_collection_route_or_document_head(self):
        title = f'<title>{TRF5_TITLE}</title>'
        head_title = f'<head>{title}</head>'
        cases = (
            ('/index.php/concursos-selecoes/certidao-aprovacao-concurso', head_title),
            ('/concursos-selecoes-2026', head_title),
            ('?page_id=0', head_title),
            ('?page_id=0483', head_title),
            ('?page_id=483&amp;redirect=1', head_title),
            ('/concursos-selecoes', f'<head></head><body><svg>{title}</svg></body>'),
            ('/concursos-selecoes', '<head><title>TRF5 | Concursos e Seleções | Área institucional</title></head>'),
        )
        for suffix, page in cases:
            with self.subTest(suffix=suffix, page=page):
                archive = MEMBER + suffix.replace('&amp;', '&')
                home = f'<a href="{MEMBER + suffix}">Concursos</a>'.encode()
                self.member(archive=archive, home=home, page=('<html>' + page + '</html>').encode())
                with self.assertRaisesRegex(ValueError, 'verified collection headings'):
                    self.assess()

    def test_rejects_undated_navigation_or_modified_time(self):
        variants = (ROW.replace(b'datePublished', b'dateModified'), b'<nav>' + ROW + b'</nav>')
        for page in variants:
            self.member(page=COLLECTION + page, leads=[LEAD])
            with self.subTest(page=page), self.assertRaisesRegex(ValueError, 'matching title and publication date'):
                self.assess()

    def test_rejects_conflicting_publication_date_or_title(self):
        for lead in ({**LEAD, 'date': '2026-11-05'}, {**LEAD, 'title': 'Invented'}):
            self.member(page=COLLECTION + ROW, leads=[lead])
            with self.subTest(lead=lead), self.assertRaisesRegex(ValueError, 'matching title and publication date'):
                self.assess()

    def test_replays_reviewed_index_and_rejects_gap_or_lead_tampering(self):
        rule = {'container': 'ul', 'rows': 'li', 'date': 'span', 'link': 'a[href]', 'title': 'a[href]',
                'date_style': 'display', 'publication_scope': ARCHIVE}
        discovery = {**PROFILES['directory']['member_discovery'], 'publication_indexes': {ARCHIVE: rule}}
        profiles = {'directory': {**PROFILES['directory'], 'member_discovery': discovery}}
        rows = (f'<ul><li><span>09/11/2026</span><a href="{ARCHIVE}/late">Late</a></li>'
                f'<li><span>04/11/2026</span><a href="{TARGET}">Concurso atual</a></li>'
                f'<li><span>01/11/2026</span><a href="{ARCHIVE}/early">Early</a></li></ul>').encode()
        indexed_lead = {**LEAD, 'date_origin': 'reviewed_member_index'}
        proof = {'url': ARCHIVE, 'date_bounds': ['2026-11-01', '2026-11-09'], 'state': 'qualified', 'rows': 3}
        self.member(page=rows, leads=[indexed_lead], index=proof)
        self.assertEqual(self.assess(profiles=profiles)['groups'],
                         {'directory': {'dated_index_qualified': 1, 'dated_leads': 1}})
        self.member(page=rows, leads=[indexed_lead], index={**proof, 'rows': 2})
        with self.assertRaisesRegex(ValueError, 'date window differs'):
            self.assess(profiles=profiles)
        self.member(page=rows, leads=[], index=proof)
        with self.assertRaisesRegex(ValueError, 'leads differ'):
            self.assess(profiles=profiles)
