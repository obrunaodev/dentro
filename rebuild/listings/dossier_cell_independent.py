"""Qualify exact line agreement without overriding structural or numeric differences."""
from unicodedata import name

_MIN_GLYPH_SCORE = .95


def independent_agreement(observations, covered, block):
    """Corroborate a fully covered Tesseract line using stable independent glyphs."""
    if len(observations) != 3 or len({item['input_sha256'] for item in observations}) != 3:
        return {'issue': 'independent_cell_profiles_not_distinct'}
    literal = observations[0]['literal']
    if any(item['literal'] != literal for item in observations):
        return {'issue': 'independent_cell_profiles_disagree'}
    if literal not in covered:
        return {'issue': 'independent_cell_text_lacks_complete_ink_coverage'}
    alternatives = set(covered)
    if block:
        alternatives.add(block)
    positions = _letter_disputes(literal, alternatives)
    if positions is None:
        return {'issue': 'independent_cell_difference_changes_structure'}
    checked = positions or [i for i, char in enumerate(literal) if _latin_letter(char)]
    if not checked or any(len(item['glyph_scores']) != len(literal) for item in observations):
        return {'issue': 'independent_cell_glyph_alignment_unresolved', 'disputed_offsets': positions}
    scores = [item['glyph_scores'][i] for item in observations for i in checked]
    if any(not _MIN_GLYPH_SCORE <= score <= 1 for score in scores):
        return {'issue': 'independent_cell_glyph_score_below_threshold', 'disputed_offsets': positions}
    return {'literal': literal, 'disputed_offsets': positions, 'min_checked_glyph_score': min(scores),
            'required_glyph_score': _MIN_GLYPH_SCORE}


def _letter_disputes(literal, alternatives):
    if any(len(item) != len(literal) for item in alternatives):
        return None
    positions = []
    for i, char in enumerate(literal):
        choices = {item[i] for item in alternatives}
        if len(choices) > 1:
            if not all(_latin_letter(choice) for choice in choices):
                return None
            positions.append(i)
    return positions


def _latin_letter(char):
    return char.isalpha() and name(char, '').startswith('LATIN ')
