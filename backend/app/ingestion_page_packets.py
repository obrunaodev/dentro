"""Validate complete streamed page packets and keep explicit CPU dependency failures."""
import json

from .pdf_text import ExtractionError


def decode_page_packets(output, complete):
    """Keep complete lines after termination while rejecting malformed successful output."""
    if not isinstance(output, str) or type(complete) is not bool or len(output.encode()) > 10 * 1024 * 1024:
        raise ExtractionError('CPU page output exceeds its validated boundary')
    lines = output.splitlines(keepends=True)
    if complete and lines and not lines[-1].endswith('\n'):
        raise ExtractionError('Successful CPU turn returned an incomplete packet')
    try:
        packets = [json.loads(line) for line in lines if line.endswith('\n')]
    except (ValueError, UnicodeError) as error:
        raise ExtractionError('CPU turn returned invalid page packets') from error
    stage_error = packets.pop()['error'] if packets and isinstance(packets[-1], dict) and 'error' in packets[-1] else None
    if stage_error is not None and (not isinstance(stage_error, dict)
            or stage_error.get('code') not in ('cpu_dependency_unavailable', 'cpu_file_or_model_unavailable', 'cpu_extraction_failed', 'cpu_stage_failed')
            or not isinstance(stage_error.get('exception'), str) or not 1 <= len(stage_error['exception']) <= 128):
        raise ExtractionError('CPU turn returned an invalid failure receipt')
    if not packets:
        detail = stage_error['code'] + ': ' + stage_error['exception'] if stage_error is not None else 'no physical page count'
        raise ExtractionError('CPU stage failed: ' + detail)
    if stage_error is not None and len(packets) == 1:
        raise ExtractionError('CPU stage failed: ' + stage_error['code'] + ': ' + stage_error['exception'])
    return packets
