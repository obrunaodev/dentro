import unittest

from app.model_setup import checked_template


class ModelTemplateTest(unittest.TestCase):
    def test_alias_closes_reasoning_only_when_explicitly_disabled(self):
        template = '{{- if .Messages }}<think>\n{{ end }}\n{{- end }}'
        result = checked_template(template)
        self.assertIn('if and $.IsThinkSet (not $.Think)', result)
        self.assertIn('</think>', result)
        self.assertEqual(template, '{{- if .Messages }}<think>\n{{ end }}\n{{- end }}')

    def test_unknown_templates_are_not_blindly_modified(self):
        for value in ('{{ .Prompt }}', None, '<think>\n{{ end }}\n{{- end }}' * 2):
            with self.subTest(value=value), self.assertRaises(ValueError):
                checked_template(value)
