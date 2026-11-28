from datetime import date
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings.municipal_archive_referrals import SEEDS, _targets, qualify, seeds
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from tools.build_municipal_archive_leads import build


def pdf(lines):
    # Minimal real PDF for native extraction on the worker, using only its base font.
    stream = "BT /F 10 Tf 20 760 Td 14 TL " + " T* ".join("(" + s + ") Tj" for s in lines) + " ET"
    parts = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F 4 0 R >> >> /Contents 5 0 R >>",
             "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
             f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, obj in enumerate(parts, 1):
        offsets.append(len(data))
        data.extend(f"{n} 0 obj\n{obj}\nendobj\n".encode())
    xref = len(data)
    data.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    return bytes(data) + f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()


class MunicipalReferralTests(TestCase):
    def test_seed_capture_reproduces_and_never_crosses_powers(self):
        capture = SEEDS.with_name("municipal-archive-input.json.gz")
        catalog = build(gzip.decompress(capture.read_bytes()))
        self.assertEqual(catalog, json.loads(gzip.decompress(SEEDS.read_bytes())))
        first = next(iter(catalog["by_ibge"]))
        self.assertTrue(seeds(f"municipal:executive:{first[:2]}:{first}"))
        self.assertFalse(seeds(f"municipal:legislative:{first[:2]}:{first}"))

    def test_external_directory_nomination_needs_direct_official_referral(self):
        portal, archive = "https://city.example.gov.br/", "https://external.example.org/diario"
        self.assertEqual(_targets([], portal, [archive]), [])
        self.assertEqual(_targets([("diario oficial da uniao", archive)], portal, []), [])
        self.assertEqual(_targets([("diario oficial", archive)], portal, []), [(archive, "official_portal_referral")])

    def test_printed_authority_and_date_must_both_match_the_scoped_edition(self):
        scope = "municipal:executive:31:3106200"
        portal, root = "https://city.example.gov.br/", "https://diario.example.org/"
        original = root + "edicao.pdf"
        listing = b'<a href="edicao.pdf">Edicao de 24/11/2026</a>'
        with TemporaryDirectory() as tmp:
            bodies = Path(tmp)
            proof = {"root": portal, "root_sha256": retain(bodies, f'<a href="{root}">Diario oficial</a>'.encode()),
                     "authority": "Prefeitura Municipal de Exemplo"}
            for owner, day, expected in [(proof["authority"], "24/11/2026", True),
                                         (proof["authority"] + " do Sul", "24/11/2026", False),
                                         (proof["authority"], "23/11/2026", False)]:
                def fetch(url, deadline):
                    if url == root:
                        return Response(root, listing, 200, {"content-type": "text/html"})
                    self.assertEqual(url, original)
                    return Response(original, pdf(["Diario oficial", owner, day]), 200, {})
                routes, _ = qualify(scope, proof, date(2026, 11, 25), bodies, monotonic()+20, fetch, [])
                self.assertEqual(bool(routes), expected)
                if expected:
                    self.assertEqual(routes[0][2], [scope])
                    self.assertTrue((bodies / routes[0][3]["original_sha256"]).is_file())
