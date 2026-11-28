"""Regress the adapted runtime against frozen v1 fixtures and authenticated boundaries."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid

from rebuild.catalog import auth
from rebuild.catalog import wire

ROOT = Path(__file__).resolve().parents[2]


class WireTests(unittest.TestCase):
    def test_frozen_compatibility(self):
        spec=importlib.util.spec_from_file_location('frozen',ROOT/'docs/verification/dentro-rebuild/contracts/transfer_contract.py')
        frozen=importlib.util.module_from_spec(spec);spec.loader.exec_module(frozen)
        self.assertEqual(wire.SCHEMAS,frozen.SCHEMAS)
        self.assertEqual(wire.ENVELOPE,frozen.ENVELOPE)
        self.assertEqual(wire.ACK,frozen.ACK)
        payload=json.loads(Path(__file__).with_name('synthetic.json').read_text())['payload']
        message={'schema_version':'1.0.0','message_id':str(uuid.uuid4()),'kind':'catalog_revision','subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events','sequence':1,'payload_digest':wire.digest(payload),'payload':payload}
        for module in (wire,frozen):
            self.assertEqual(module.validate_envelope(message),message)
            self.assertEqual(module.canonical(message),wire.canonical(message))
            for mutation in ('unknown','version','digest','boolean','duplicate','oversize'):
                bad=copy.deepcopy(message)
                if mutation=='unknown': bad['extra']=1
                if mutation=='version': bad['schema_version']='1.1.0'
                if mutation=='digest': bad['payload_digest']='0'*64
                if mutation=='boolean': bad['sequence']=True
                if mutation=='duplicate':
                    with self.assertRaises(module.ContractError): module.load_wire(b'{"a":1,"a":2}')
                    continue
                if mutation=='oversize':
                    with self.assertRaises(module.ContractError): module.load_wire(b' '*65537)
                    continue
                with self.assertRaises(module.ContractError): module.validate_envelope(bad)

    def test_excessive_integer_is_a_parsing_rejection(self):
        with self.assertRaises(wire.ContractError):
            wire.load_wire(b'{"sequence":' + b'9' * 5000 + b'}')

    def test_official_signature_uses_the_exact_original_version(self):
        for version in ('2.0.0', '2.1.0'):
            with self.subTest(version=version):
                original = {'schema_version': version}
                expected = (f'7\nack\nPOST\n/transfer/v2/catalog\niaia-events\ncatalog_revision\n{version}\n100\n160\n'
                            f'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\n'
                            f'{wire.digest(original)}').encode('ascii')
                self.assertEqual(auth.assertion(b'abc', 'ack', 100, 160, 7, path=auth.OFFICIAL_PATH,
                                                original=original), expected)

    def test_authentication_epoch_operation_and_bytes(self):
        message={'subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events','kind':'catalog_revision'}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'credential'
            path.write_text(json.dumps({'epoch':1,'key':'a'*64}))
            previous=os.environ.get('TRANSFER_TOKEN_FILE')
            os.environ['TRANSFER_TOKEN_FILE']=str(path)
            try:
                signed={k.lower():v for k,v in auth.headers(b'body','deliver').items()}
                auth.verify(b'body',signed,'deliver',message)
                with self.assertRaises(wire.ContractError): auth.verify(b'other',signed,'deliver',message)
                with self.assertRaises(wire.ContractError): auth.verify(b'body',signed,'ack',message)
                path.write_text(json.dumps({'epoch':2,'key':'b'*64}))
                with self.assertRaises(wire.ContractError): auth.verify(b'body',signed,'deliver',message)
            finally:
                if previous is None: os.environ.pop('TRANSFER_TOKEN_FILE')
                else: os.environ['TRANSFER_TOKEN_FILE']=previous


if __name__=='__main__':unittest.main()
