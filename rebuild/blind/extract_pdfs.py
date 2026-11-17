"""Decode acquired edition PDFs and extract complete page text with macOS PDFKit."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess


def extract(directory):
    records = [json.loads(line) for line in (directory / 'requests.jsonl').read_text().splitlines()]
    by_url = {row['url']: row for row in records}
    decoded = directory / 'decoded'
    decoded.mkdir(exist_ok=True)
    paths = []
    for record in records:
        if record.get('method') == 'POST' or record.get('status') != 200 or not record.get('sha256'):
            continue
        path = directory / 'blobs' / record['sha256']
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != record['sha256']:
            raise ValueError('Response digest mismatch')
        url = record['url']
        if 'ObterEdicaoPorDataPublicacao?' in url or '/Jornal/ObterEdicaoPorId/' in url:
            edition = json.loads(data)['dados']
            if not edition:
                continue
            archive = edition['arquivoCadernoPrincipal']
            date = edition['dataPublicacao'][:10]
            identity = next(item['id'] for item in edition['cadernos']
                            if item['descricao'] == archive['descricaoCaderno'])
            name = f'mg-{date}.pdf' if 'ObterEdicaoPorDataPublicacao?' in url else f'mg-{date}-{identity}.pdf'
            signed = base64.b64decode(archive['arquivo'], validate=True)
            offset = signed.find(b'%PDF')
            if offset < 0:
                raise ValueError('Publisher archive contains no PDF header')
            destination = decoded / name
            destination.write_bytes(signed[offset:])
            paths.append(destination)
        elif 'buscarpublicacaopordata?' in url:
            for edition in json.loads(data)['data']:
                document = edition['documento_jornal']
                document_url = (f"https://api-dom.pbh.gov.br/api/v1/documentos/{document['nome_minio']}"
                                f"?prefix={document['prefix']}")
                response = by_url.get(document_url)
                if not response or response.get('status') != 200:
                    continue
                destination = decoded / f"bh-{edition['dt_publicacao']}-{edition['id']}.pdf"
                destination.write_bytes((directory / 'blobs' / response['sha256']).read_bytes())
                paths.append(destination)
    subprocess.run(['swift', str(Path(__file__).with_name('pdftext.swift'))]
                   + [str(path) for path in sorted(set(paths))], check=True)
    print(f'Extracted {len(set(paths))} complete edition PDFs.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    extract(parser.parse_args().directory)
