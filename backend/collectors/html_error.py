"""Detect publisher error pages that can masquerade as successful HTML."""
import re
from html.parser import HTMLParser

from .banks import normalized
from .html_encoding import strict_html


class _ErrorPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.section, self.parts, self.messages, self.visible, self.hidden = None, [], [], [], 0
        self.challenge, self.widget, self.has_markup = False, False, False

    def handle_starttag(self, tag, attrs):
        self.has_markup = True
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag in ('title', 'h1', 'h2') and not self.hidden:
            self.section, self.parts = tag, []
        values = dict(attrs)
        marker = (values.get('id', '') or '') + ' ' + (values.get('class', '') or '')
        self.challenge |= bool(re.search(r'\bcf-chl-[\w-]*\b', marker, re.I))
        self.widget |= bool(re.search(r'\b(?:g-recaptcha|cf-turnstile)\b', marker, re.I))

    def handle_data(self, data):
        if self.section and not self.hidden:
            self.parts.append(data)
        if not self.hidden and self.section != 'title':
            self.visible.append(data)

    def handle_endtag(self, tag):
        if tag == self.section:
            self.messages.append(normalized(' '.join(''.join(self.parts).split())))
            self.section, self.parts = None, []
        if tag in ('script', 'style') and self.hidden:
            self.hidden -= 1


def is_error_page(body):
    """Identify common access, challenge, and server-error HTML responses."""
    parser = _ErrorPage()
    parser.feed(strict_html(body)[:131072])
    pattern = (r'(?:ocorreu um erro|erro interno|internal server error|server error|access denied|acesso negado|'
               r'forbidden|unauthorized|not found|pagina nao encontrada|service unavailable|servico indisponivel|'
               r'too many requests|bad gateway|gateway timeout|temporarily unavailable|just a moment|(?:http )?[45]\d\d)(?:[\s:!.,–—-]+.*)?')
    generic_error = r'(?:error|erro)(?:\s*[:!.-]?\s*(?:[45]\d\d|internal|interno|no servidor|na solicitacao|ao processar|occurred|processing|server)(?:\b.*)?)?'
    visible = normalized(' '.join(' '.join(parser.visible).split()))
    return (not parser.has_markup or parser.challenge or parser.widget and len(visible) < 60
            or any(re.fullmatch(pattern, message) or re.fullmatch(generic_error, message) for message in parser.messages)
            or len(visible) <= 200 and bool(re.fullmatch(pattern, visible) or re.fullmatch(generic_error, visible)))

