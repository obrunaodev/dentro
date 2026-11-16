import argparse
import base64
import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import subprocess
import threading
import unittest
from unittest.mock import patch

import backup
import recovery
import verify


def checkpoint():
    body = b"bounded fixture" * 10000
    digest = hashlib.sha256(body).hexdigest()
    row = {"scope": "owner-a", "bucket": verify.BUCKETS["owner-a"], "key": "fixtures/" + digest,
           "bytes": len(body), "sha256": digest, "etag": '"synthetic"', "listed_modified": "2026-11-16T17:00:00Z",
           "last_modified": "Mon, 16 Nov 2026 17:00:00 GMT", "headers": {"content-type": "application/octet-stream"}}
    return {"format": 1, "objects": [row], "blobs": {digest: base64.b64encode(body).decode()},
            "buckets": {b: {"location": "", "versioning": "disabled", "uploads": 0,
                             "absent": dict(recovery.ABSENT_CONFIG)} for b in verify.BUCKETS.values()}}


class ManifestTests(unittest.TestCase):
    def test_large_fixture_and_content_addressed_blob(self):
        payload = checkpoint()
        decoded = recovery.validate(payload)
        self.assertEqual(len(next(iter(decoded.values()))), 150000)
        self.assertGreater(payload["objects"][0]["bytes"], 65536)

    def test_rejects_blob_corruption_before_network(self):
        payload = checkpoint()
        digest = payload["objects"][0]["sha256"]
        payload["blobs"][digest] = base64.b64encode(b"wrong").decode()
        with patch.object(recovery.http.client, "HTTPConnection") as connection:
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                recovery.restore(payload)
            connection.assert_not_called()

    def test_rejects_scope_duplicate_size_metadata_and_bucket_changes(self):
        original = checkpoint()
        mutations = [lambda p: p["objects"][0].update(scope="public"),
                     lambda p: p["objects"].append(copy.deepcopy(p["objects"][0])),
                     lambda p: p["objects"][0].update(bytes=1),
                     lambda p: p["objects"][0]["headers"].update({"x-amz-acl": "public-read"}),
                     lambda p: p["objects"][0]["headers"].update({"content-type": "x\r\ninjected: y"}),
                     lambda p: p["objects"][0]["headers"].update({"x-amz-meta-review\r\ninvalid": "value"}),
                     lambda p: p["objects"][0]["headers"].update({"x-amz-meta-review": "invalid\x00"}),
                     lambda p: p["buckets"][verify.BUCKETS["owner-a"]].update(versioning="enabled")]
        for mutate in mutations:
            payload = copy.deepcopy(original)
            mutate(payload)
            with self.subTest(payload=payload["objects"][0]["scope"]), self.assertRaises(ValueError):
                recovery.validate(payload)

    def test_rejects_unsafe_keys_and_extra_blobs(self):
        for key in ["../escape", "a/../b", "/absolute", "a//b", "a\\b", "a\nvolume.delete -force", "a\x00b"]:
            payload = checkpoint()
            payload["objects"][0]["key"] = key
            with self.subTest(key=key), self.assertRaises(ValueError):
                recovery.validate(payload)
        payload = checkpoint()
        payload["blobs"][hashlib.sha256(b"extra").hexdigest()] = base64.b64encode(b"extra").decode()
        with self.assertRaises(ValueError):
            recovery.validate(payload)

    def test_rejects_unknown_native_metadata_before_shell(self):
        payload = checkpoint()
        payload["objects"][0]["key"] = "safe\nvolume.delete"
        with patch.object(backup.subprocess, "run") as process:
            with self.assertRaisesRegex(ValueError, "unsafe"):
                backup.native_snapshot("unused", payload)
            process.assert_not_called()

    def test_backup_key_directory_separation(self):
        for artifact, keys in [("/tmp/a", "/tmp/a"), ("/tmp/a", "/tmp/a/keys"), ("/tmp/a/backups", "/tmp/a")]:
            with self.assertRaises(ValueError):
                backup.separate_locations(artifact, keys)
        backup.separate_locations("/tmp/a", "/tmp/b")


class EnvelopeTests(unittest.TestCase):
    def test_authentication_covers_header_and_ciphertext(self):
        key = b"independent authentication key"
        header = {"format": backup.FORMAT, "bytes": 16}
        tag = backup.authenticate(header, b"ciphertext", key)
        self.assertNotEqual(tag, backup.authenticate(dict(header, bytes=17), b"ciphertext", key))
        self.assertNotEqual(tag, backup.authenticate(header, b"tampered", key))
        self.assertNotEqual(tag, backup.authenticate(header, b"ciphertext", b"wrong key"))

    def test_tamper_fails_before_openssl_and_provisioning(self):
        with tempfile.TemporaryDirectory() as parent:
            artifact = backup.private_directory(Path(parent) / "artifact")
            keys = backup.private_directory(Path(parent) / "keys")
            backup.private_file(keys / "openssl.pass", b"synthetic password")
            backup.private_file(keys / "authentication.key", b"a" * 32)
            ciphertext = b"tampered ciphertext"
            header = {"format": backup.FORMAT, "cipher": "AES-256-CBC", "kdf": "PBKDF2-SHA256:200000",
                      "bytes": len(ciphertext), "sha256": hashlib.sha256(ciphertext).hexdigest()}
            envelope = {"header": header, "hmac_sha256": backup.authenticate(header, b"original", b"a" * 32)}
            backup.private_file(artifact / "checkpoint.enc", ciphertext)
            backup.private_file(artifact / "envelope.json", backup.canonical(envelope))
            args = argparse.Namespace(artifact_dir=artifact, key_dir=keys)
            with patch.object(backup.subprocess, "run") as process:
                with self.assertRaisesRegex(ValueError, "authentication failed before decryption"):
                    backup.restore(args)
                process.assert_not_called()

    def test_existing_unlabelled_resource_prevents_prepare(self):
        args = argparse.Namespace(project="dentro-rebuild-b33-test", target_dir="/unused", control_subnet=None, client_subnet=None)
        # This mock represents only the Docker I/O boundary, including unlabelled volume names.
        outputs = [b"", b"", b"", b"dentro-rebuild-b33-test_bodies\n", b""]
        with patch.object(backup.subprocess, "run", side_effect=[
                type("Result", (), {"returncode": 0, "stdout": out})() for out in outputs]):
            with self.assertRaisesRegex(ValueError, "resource name already exists"):
                backup.prepare(args, {})


def rendered_fixture(target, project):
    config = {"name": project, "networks": {}, "volumes": {}, "services": {}}
    for name in ["control", "clients"]:
        config["networks"][name] = {"name": project + "_" + name, "internal": True, "external": False}
    for name in ["bodies", "metadata"]:
        config["volumes"][name] = {"name": project + "_" + name, "external": False}
    volume = lambda name, dest: {"type": "volume", "source": name, "target": dest}
    bind = lambda source, dest: {"type": "bind", "source": str(source), "target": dest, "read_only": True}
    storage = [volume("bodies", "/data"), volume("metadata", "/metadata")]
    specs = {"initialize": ([], storage),
             "backend": (["control"], storage + [bind(target / "filer.toml", "/etc/seaweedfs/filer.toml"),
                                                   bind(target / "master.toml", "/etc/seaweedfs/master.toml")]),
             "s3": (["control", "clients"], [bind(target / "s3.json", "/run/secrets/s3.json")]),
             "client": (["clients"], [bind(target, "/work"), bind(target / "clients", "/run/identities"),
                                       bind(target / "revoked", "/run/revoked")])}
    for name, (networks, mounts) in specs.items():
        image = "sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7" if name == "client" else backup.IMAGE
        config["services"][name] = {"image": image, "volumes": mounts}
        if name == "initialize":
            config["services"][name]["network_mode"] = "none"
        else:
            config["services"][name]["networks"] = dict.fromkeys(networks)
    return config


class LifecycleTests(unittest.TestCase):
    def test_generated_ipam_override_preserves_internal_networks(self):
        with tempfile.TemporaryDirectory() as parent:
            args = argparse.Namespace(project="dentro-rebuild-b33-ipam-test", target_dir=str(Path(parent) / "target"),
                                      control_subnet="10.253.0.0/24", client_subnet="10.253.1.0/24")
            source = {"credentials": {n: {"accessKey": n, "secretKey": "synthetic"} for n in verify.BUCKETS},
                      "server": {"identities": []}, "uid": "501", "gid": "20",
                      "revoked_bootstrap": {"accessKey": "revoked", "secretKey": "synthetic"}}
            outputs = [b"", b"", b"", b"existing-volume\n", b"existing-network\n",
                       backup.canonical([{"IPAM": {"Config": [{"Subnet": "172.17.0.0/16"}]}}]),
                       b"Destination Gateway Flags\n192.168.1 link#1 U\n"]
            results = [subprocess.CompletedProcess([], 0, out, b"") for out in outputs]
            with patch.object(backup.subprocess, "run", side_effect=results):
                target = backup.prepare(args, {"files": {}, "source": source})
            override = json.loads((target / "restore.override.yaml").read_text())
            for name, cidr in [("control", args.control_subnet), ("clients", args.client_subnet)]:
                self.assertEqual(override["networks"][name], {"internal": True, "ipam": {"config": [{"subnet": cidr}]}})

    def test_explicit_subnets_reject_invalid_pairs_and_live_route_overlap(self):
        for control, clients in [("10.253.0.0/24", None), ("10.253.0.0/24", "10.253.0.0/24"),
                                 ("8.8.8.0/24", "10.253.1.0/24"), ("10.253.0.0/16", "10.253.1.0/24")]:
            with patch.object(backup.subprocess, "run") as process:
                with self.assertRaises(ValueError):
                    backup.target_subnets(control, clients, {"existing"})
                process.assert_not_called()
        for docker_subnet, host_route, succeeds in [("172.17.0.0/16", "192.168.1", True),
                                                     ("10.253.0.0/24", "192.168.1", False),
                                                     ("172.17.0.0/16", "10.253", False)]:
            rows = [{"IPAM": {"Config": [{"Subnet": docker_subnet}]}}]
            outputs = [backup.canonical(rows), ("Destination Gateway Flags\n" + host_route + " link#1 U\n").encode()]
            results = [subprocess.CompletedProcess([], 0, out, b"") for out in outputs]
            with patch.object(backup.subprocess, "run", side_effect=results):
                if succeeds:
                    self.assertEqual(backup.target_subnets("10.253.0.0/24", "10.253.1.0/24", {"existing"}),
                                     {"control": "10.253.0.0/24", "clients": "10.253.1.0/24"})
                else:
                    with self.assertRaisesRegex(ValueError, "overlaps"):
                        backup.target_subnets("10.253.0.0/24", "10.253.1.0/24", {"existing"})

    def test_rendered_topology_rejects_source_routes_and_driver_binds(self):
        target, project = Path("/private/synthetic-target"), "dentro-rebuild-b33-test"
        original = rendered_fixture(target, project)
        mutations = [lambda c: c["networks"]["control"].update(external=True),
                     lambda c: c["volumes"]["bodies"].update(driver_opts={"device": "/source", "o": "bind"}),
                     lambda c: c["services"]["client"]["networks"].update(control=None),
                     lambda c: c["services"]["backend"].update(privileged=True),
                     lambda c: c["networks"]["control"].update(ipam={"config": [{"subnet": "10.1.1.0/24"}]}),
                     lambda c: c["services"]["backend"]["volumes"][0].update(source="source-bodies")]
        for mutate in [None, *mutations]:
            config = copy.deepcopy(original)
            if mutate:
                mutate(config)
            result = subprocess.CompletedProcess([], 0, backup.canonical(config), b"")
            with patch.object(backup.subprocess, "run", return_value=result):
                if mutate:
                    with self.assertRaises(ValueError):
                        backup.rendered_topology(["docker", "compose"], target, project)
                else:
                    self.assertEqual(backup.rendered_topology(["docker", "compose"], target, project), config)

    def test_readiness_requires_current_nonempty_ring_and_actual_master(self):
        start = "2026-11-16T18:00:00Z"
        outputs = [(start.encode(), b""), (b"", b"LockRing: s3 received ring update v1: []\n"),
                   (b"", b"LockRing: s3 received ring update v2: [backend:8888.18888]\n"),
                   (b'{"master_ready_status":200}', b"")]
        results = [subprocess.CompletedProcess([], 0, out, err) for out, err in outputs]
        with patch.object(backup.subprocess, "run", side_effect=results) as process:
            result = backup.wait_write_ready("dentro-rebuild-b33-test")
        self.assertEqual(result["bounded_log_polls"], 2)
        self.assertEqual(result["master_ready_status"], 200)
        self.assertEqual(process.call_args_list[1].args[0][2:4], ["--since", start])
        self.assertIn("dentro-rebuild-b33-test_control", process.call_args_list[-1].args[0])

    def test_readiness_timeout_never_probes_or_writes(self):
        result = subprocess.CompletedProcess([], 0, b"started", b"")
        with patch.object(backup.subprocess, "run", return_value=result) as process:
            with patch.object(backup.time, "monotonic", side_effect=[0, 46]):
                with self.assertRaisesRegex(ValueError, "ready lock ring"):
                    backup.wait_write_ready("dentro-rebuild-b33-test")
        self.assertEqual(process.call_count, 1)

    def test_quarantine_stops_only_s3_and_preserves_private_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            error = RuntimeError("synthetic boundary failure")
            error.stderr = b"TimeoutError\n"
            result = subprocess.CompletedProcess([], 0, b"", b"")
            command = ["docker", "compose", "-p", "dentro-rebuild-b33-test"]
            with patch.object(backup.subprocess, "run", return_value=result) as process:
                backup.quarantine(command, target, error)
            process.assert_called_once_with(command + ["stop", "s3"], capture_output=True, timeout=30)
            receipt = json.loads((target / "restore-failure.json").read_text())
            self.assertTrue(receipt["candidate_s3_stopped"])
            self.assertEqual((target / "restore-command-error.log").read_bytes(), b"TimeoutError\n")
            self.assertEqual((target / "restore-failure.json").stat().st_mode & 0o777, 0o600)


class FailedPutServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            scope = self.headers["Authorization"].split("Credential=", 1)[1].split("/", 1)[0]
            body = f"<ListAllMyBucketsResult><Buckets><Bucket><Name>{verify.BUCKETS[scope]}</Name></Bucket></Buckets></ListAllMyBucketsResult>".encode()
        elif "list-type=" in self.path:
            body = b"<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>"
        elif "location=" in self.path:
            body = b"<CreateBucketConfiguration><LocationConstraint/></CreateBucketConfiguration>"
        elif "versioning=" in self.path:
            body = b"<VersioningConfiguration/>"
        elif "uploads=" in self.path:
            body = b"<ListMultipartUploadsResult><IsTruncated>false</IsTruncated></ListMultipartUploadsResult>"
        else:
            name = self.path.split("?", 1)[1].split("=", 1)[0]
            self.respond(404, f"<Error><Code>{recovery.ABSENT_CONFIG[name]}</Code></Error>".encode())
            return
        self.respond(200, body)

    def do_PUT(self):
        self.server.puts += 1
        self.rfile.read(int(self.headers["Content-Length"]))
        self.respond(500, b"<Error><Code>InternalError</Code></Error>")


class HttpFailureTests(unittest.TestCase):
    def test_failed_put_is_never_retried_or_followed_by_another_object(self):
        payload = checkpoint()
        second = dict(payload["objects"][0], key="fixtures/second")
        payload["objects"].append(second)
        server = ThreadingHTTPServer(("127.0.0.1", 0), FailedPutServer)
        server.puts = 0
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        def read_identity(path, *_, **__):
            return json.dumps({"accessKey": path.stem, "secretKey": "synthetic-secret"})
        try:
            with patch.object(verify, "HOST", f"127.0.0.1:{server.server_port}"):
                with patch.object(Path, "read_text", autospec=True, side_effect=read_identity):
                    with self.assertRaisesRegex(ValueError, "restore PUT failed: 500"):
                        recovery.restore(payload)
            self.assertEqual(server.puts, 1)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == "__main__":
    unittest.main()
