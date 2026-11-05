"""Check that volatile control references never hide meaningful section changes."""
import unittest

from collectors.institution_section_semantics import section_semantic_digest
from collectors.listing_records import ListingTree, elements


def fixture(token='one', suffix='', duplicate=''):
    tree = ListingTree()
    tree.feed('<main><article><h2 id="h-' + token + '"><button aria-controls="p-' + token
              + '" data-target="#p-' + token + '">Concurso público</button></h2><div id="p-' + token
              + '" aria-labelledby="h-' + token + '"><a href="/edital.pdf">Edital</a>'
              + suffix + '</div></article>' + duplicate + '</main>')
    nodes = list(elements(tree.root))
    group = next(node for node in nodes if node.tag == 'article')
    binding = {name: next(node for node in nodes if node.tag == tag)
               for name, tag in [('header', 'h2'), ('control', 'button'), ('panel', 'div')]}
    return tree.root, group, binding


class InstitutionSectionSemanticTest(unittest.TestCase):
    def digest(self, token='one', suffix='', duplicate=''):
        root, group, binding = fixture(token, suffix, duplicate)
        return section_semantic_digest(group, ['Concursos', 'Servidores'], document_root=root, binding=binding)

    def test_only_verified_reciprocal_identifier_rotation_is_ignored(self):
        self.assertEqual(self.digest('one'), self.digest('random-9182'))
        root, group, binding = fixture()
        original = section_semantic_digest(group, ['Concursos'], document_root=root, binding=binding)
        binding['panel'].attrs['data-publisher'] = 'Outro órgão'
        self.assertNotEqual(section_semantic_digest(group, ['Concursos'], document_root=root, binding=binding), original)

    def test_content_after_excerpt_boundary_and_literal_links_remain_semantic(self):
        self.assertNotEqual(self.digest(suffix='x' * 7000 + 'A'), self.digest(suffix='x' * 7000 + 'B'))
        self.assertNotEqual(self.digest(suffix='<a href="/a.pdf">Anexo</a>'), self.digest(suffix='<a href="/b.pdf">Anexo</a>'))
        self.assertNotEqual(self.digest(suffix='<i id="a">X</i>'), self.digest(suffix='<i id="b">X</i>'))

    def test_duplicate_document_ids_and_broken_references_are_rejected(self):
        with self.assertRaises(ValueError):
            self.digest(duplicate='<aside id="p-one">Duplicado</aside>')
        root, group, binding = fixture()
        binding['control'].attrs['aria-controls'] = 'foreign'
        with self.assertRaises(ValueError):
            section_semantic_digest(group, ['Concursos'], document_root=root, binding=binding)

    def test_unbound_ids_are_preserved_and_external_group_is_rejected(self):
        root, group, binding = fixture()
        before = section_semantic_digest(group, ['Concursos'], document_root=root)
        binding['panel'].attrs['id'] = 'new'
        self.assertNotEqual(section_semantic_digest(group, ['Concursos'], document_root=root), before)
        other, _, _ = fixture()
        with self.assertRaises(ValueError):
            section_semantic_digest(group, ['Concursos'], document_root=other)

    def test_content_budget_is_enforced(self):
        with self.assertRaises(ValueError):
            self.digest(suffix='x' * (512 * 1024))
