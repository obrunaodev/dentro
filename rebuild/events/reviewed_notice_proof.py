"""Identify individual event PDFs verified by the signed notice handoff."""

from rebuild.core.encoding import canonical, digest


def notice_proof_id(opening_identity, url, published_on, document_digest):
    """Bind a verified event posting and its exact bytes to one reviewed opening."""
    return digest(canonical([opening_identity, url, published_on, document_digest]))
