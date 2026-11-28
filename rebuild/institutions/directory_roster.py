"""Read the CNJ's section of federal regional court profiles."""
import re
from urllib.parse import urljoin


def regional_courts(root, policy):
    """Enumerate every profile in the selected heading's line-separated list."""
    # The dispatcher registers this adapter while loading directory_html.
    from rebuild.institutions.directory_html import ListingError, Node, elements, one, require

    require(isinstance(root, Node) and isinstance(policy, dict), 'Directory root and policy required')
    widget = one(elements(root))
    require(widget.tag == 'div' and 'elementor-widget-container' in widget.attrs.get('class', '').split(),
            'Missing CNJ directory widget')
    parts = elements(widget)
    require([part.tag for part in parts] == ['h4', 'div'], 'Unexpected CNJ section structure')
    heading, column = parts
    require(heading.text() == policy['section_title'] and 'col-sm-12' in column.attrs.get('class', '').split(),
            'Unexpected CNJ court section')
    paragraph = one(elements(column))
    require(paragraph.tag == 'p', 'Missing court list paragraph')
    for node in (root, widget, column, paragraph):
        require(all(isinstance(child, Node) or not child.strip() for child in node.children),
                'Unaccounted text in court list')

    members = []
    rows = elements(paragraph)
    for start in range(0, len(rows), 3):
        row = rows[start:start + 3]
        expected = ['a', 'span', 'br'] if start + 3 < len(rows) else ['a', 'span']
        require([part.tag for part in row] == expected, 'Incomplete or unexpected court row')
        anchor, note = row[:2]
        name, href = anchor.text(), anchor.attrs.get('href')
        require(isinstance(href, str) and href and name and not elements(anchor) and not elements(note)
                and re.fullmatch(r'\([A-Z]{2}(?:(?:, | e )[A-Z]{2})*\)', note.text()),
                'Invalid court profile or geographic annotation')
        try:
            profile = urljoin(policy['url'], href)
        except ValueError as error:
            raise ListingError('Invalid court profile URL') from error
        require(profile.startswith(policy['url']) and re.fullmatch(policy['profile_path_pattern'],
                profile.removeprefix(policy['url'])), 'Court link outside the reviewed CNJ profile directory')
        members.append((anchor, name))
    yield heading.text(), members, []
