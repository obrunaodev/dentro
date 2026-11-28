"""Create authenticated encrypted host checkpoints and restore fresh isolated profiles."""
import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time

import recovery
import verify

ROOT = Path(__file__).resolve().parent
IMAGE = "chrislusf/seaweedfs@sha256:6f6fc8c7586c6c8f97ed4f9ab4c5a19d11dd97beecf20486e02155bcef7f0fd2"
FILES = ["compose.yaml", "master.toml", "filer.toml", "sigv4.py", "verify.py", "recovery.py", "fixture.txt"]
FORMAT = "dentro-b33-encrypted-logical-s3-v1"
OPENSSL = "/usr/local/bin/openssl"


def run(command, data=None):
    result = subprocess.run(command, input=data, capture_output=True, timeout=120)
    if result.returncode:
        # Neither credentials nor decrypted checkpoint bytes belong in an error receipt.
        error = RuntimeError(f"command failed ({result.returncode}): {command[0]} {command[1]}")
        error.stderr = result.stderr
        raise error
    if len(result.stdout) > recovery.MAX_INPUT:
        raise ValueError("command output exceeds bound")
    return result.stdout


def private_directory(path):
    path = Path(path).expanduser().absolute()
    if path.exists():
        raise ValueError("destination directory already exists")
    path.mkdir(mode=0o700, parents=True)
    return path


def private_file(path, data):
    with open(path, "xb") as handle:
        os.chmod(path, 0o600)
        handle.write(data)


def separate_locations(artifact, keys):
    artifact, keys = Path(artifact).resolve(), Path(keys).resolve()
    if artifact == keys or artifact in keys.parents or keys in artifact.parents:
        raise ValueError("backup and key directories must be separate")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def compose(env, project=None, compose_file=None):
    command = ["docker", "compose", "--env-file", str(env), "-f", str(compose_file or ROOT / "compose.yaml")]
    if project:
        command += ["-p", project]
    return command


def client(command, action, payload=None):
    return json.loads(run(command + ["run", "-T", "--rm", "--no-deps", "--entrypoint", "python",
                                     "client", "/work/recovery.py", action],
                          canonical(payload) if payload is not None else None))


def native_snapshot(network, payload):
    paths = ["/buckets/" + b for b in verify.BUCKETS.values()]
    paths += ["/buckets/" + r["bucket"] + "/" + r["key"] for r in payload["objects"]]
    for path in paths:
        if not re.fullmatch(r"/[A-Za-z0-9_./-]+", path) or any(p in {"", ".", ".."} for p in path.split("/")[1:]):
            raise ValueError("unsafe native metadata path")
    command = ["docker", "run", "--rm", "-i", "--network", network, "--pull", "never", "--entrypoint", "weed", IMAGE,
               "shell", "-master=backend:9333", "-filer=backend:8888", "-connectTimeout=3s"]
    output = run(command, "".join("fs.meta.cat " + p + "\n" for p in paths).encode()).decode()
    decoder, entries = json.JSONDecoder(), {}
    for path in paths:
        start = output.find("{")
        if start < 0:
            raise ValueError("native metadata missing")
        entry, end = decoder.raw_decode(output[start:])
        if entry.get("name") != path.rsplit("/", 1)[1]:
            raise ValueError("native metadata path mismatch")
        entries[path] = entry
        output = output[start + end:]
    if "{" in output:
        raise ValueError("unexpected native metadata record")
    return entries


def native_semantics(entries, payload):
    expected = {"/buckets/" + b for b in verify.BUCKETS.values()}
    rows = {"/buckets/" + r["bucket"] + "/" + r["key"]: r for r in payload["objects"]}
    if set(entries) != expected | set(rows):
        raise ValueError("native metadata inventory mismatch")
    result = {}
    for path, entry in entries.items():
        attrs = entry["attributes"]
        if attrs["ttlSec"] != 0 or entry["quota"] != "0" or entry["wormEnforcedAtTsNs"] != "0" or entry["remoteEntry"] is not None:
            raise ValueError("unsupported native retention/remote metadata")
        if attrs["symlinkTarget"] or attrs["rdev"] or entry["hardLinkId"] or entry["hardLinkCounter"] or entry["content"]:
            raise ValueError("unsupported native link/device/inline metadata")
        extended = {k: base64.b64decode(v, validate=True).decode() for k, v in entry["extended"].items()}
        allowed = {"Seaweed-X-Amz-Owner", "s3-identity-id"} if path in expected else {
            "Seaweed-X-Amz-Owner", "Seaweed-X-Amz-Acl", "Seaweed-X-Amz-ETag", "x-seaweedfs-write-id"}
        if set(extended) != allowed or extended["Seaweed-X-Amz-Owner"] != "bootstrap":
            raise ValueError("unsupported native ownership/ACL/tags/encryption metadata")
        if path in expected:
            if not entry["isDirectory"] or extended["s3-identity-id"] != "bootstrap" or entry["chunks"]:
                raise ValueError("unsupported bucket metadata")
        else:
            row = rows[path]
            acl = json.loads(extended["Seaweed-X-Amz-Acl"])
            if len(acl) != 1 or acl[0]["Permission"] != "FULL_CONTROL" or acl[0]["Grantee"]["ID"] != "bootstrap" or acl[0]["Grantee"]["Type"] != "CanonicalUser":
                raise ValueError("nondefault object ACL is unsupported")
            if entry["isDirectory"] or int(attrs["fileSize"]) != row["bytes"] or attrs["mime"] != row["headers"]["content-type"]:
                raise ValueError("native object/header mismatch")
            if extended["Seaweed-X-Amz-ETag"] != row["etag"].strip('"') or any(c["sseType"] != "NONE" for c in entry["chunks"]):
                raise ValueError("unsupported native encryption/etag")
            del extended["x-seaweedfs-write-id"]
        result[path] = {"extended": extended, "attributes": {k: attrs[k] for k in ["fileSize", "fileMode", "uid", "gid", "mime", "ttlSec"]}}
    return result


def read_source(env):
    values = {}
    for line in Path(env).read_text().splitlines():
        key, value = line.split("=", 1)
        values[key] = value
    if set(values) != {"STORAGE_UID", "STORAGE_GID", "STORAGE_SECRETS"}:
        raise ValueError("unexpected source runtime configuration")
    secret_dir = Path(values["STORAGE_SECRETS"])
    server = json.loads((secret_dir / "s3.json").read_text())
    credentials = {n: json.loads((secret_dir / "clients" / (n + ".json")).read_text()) for n in verify.BUCKETS}
    source = {"server": server, "credentials": credentials,
              "revoked_bootstrap": json.loads((secret_dir / "bootstrap.json").read_text()),
              "uid": values["STORAGE_UID"], "gid": values["STORAGE_GID"]}
    validate_configuration(source)
    return source


def validate_configuration(source):
    if set(source) != {"server", "credentials", "revoked_bootstrap", "uid", "gid"}:
        raise ValueError("invalid access checkpoint schema")
    if not all(isinstance(source[k], str) and source[k].isdigit() for k in ["uid", "gid"]):
        raise ValueError("invalid runtime identity")
    server, credentials = source["server"], source["credentials"]
    if set(server) != {"identities", "accounts"} or server["accounts"] != [{"id": "bootstrap", "displayName": "B3.1 bucket creator"}]:
        raise ValueError("unexpected account registry")
    if set(credentials) != set(verify.BUCKETS) or len(server["identities"]) != 3:
        raise ValueError("unexpected scoped identities")
    seen = set()
    for identity in server["identities"]:
        name = identity["name"]
        if name not in verify.BUCKETS or name in seen or set(identity) != {"name", "credentials", "actions"}:
            raise ValueError("invalid scoped identity")
        if identity["credentials"] != [credentials[name]] or identity["actions"] != [f"{a}:{verify.BUCKETS[name]}" for a in ["Read", "Write", "List"]]:
            raise ValueError("scope or credential mismatch")
        seen.add(name)
    for credential in [*credentials.values(), source["revoked_bootstrap"]]:
        if not isinstance(credential, dict) or set(credential) != {"accessKey", "secretKey"} or not all(isinstance(v, str) and v for v in credential.values()):
            raise ValueError("invalid checkpoint credential")
    if len({c["accessKey"] for c in [*credentials.values(), source["revoked_bootstrap"]]}) != 4:
        raise ValueError("duplicate checkpoint access key")


def validate_bundle(bundle):
    if not isinstance(bundle, dict) or set(bundle) != {"format", "payload", "source", "native", "files", "file_sha256"} or bundle["format"] != FORMAT:
        raise ValueError("invalid backup schema")
    recovery.validate(bundle["payload"])
    validate_configuration(bundle["source"])
    native_semantics(bundle["native"], bundle["payload"])
    if set(bundle["files"]) != set(FILES) or set(bundle["file_sha256"]) != set(FILES):
        raise ValueError("runtime file inventory mismatch")
    for name, encoded in bundle["files"].items():
        content = base64.b64decode(encoded, validate=True)
        if len(content) > 100000 or hashlib.sha256(content).hexdigest() != bundle["file_sha256"][name]:
            raise ValueError("runtime file hash mismatch")
    compose_text = base64.b64decode(bundle["files"]["compose.yaml"]).decode()
    if IMAGE not in compose_text or "pull_policy: never" not in compose_text:
        raise ValueError("runtime image pin missing")


def crypt(mode, data, key_dir):
    command = [OPENSSL, "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-md", "sha256", "-salt",
               "-pass", "file:" + str(key_dir / "openssl.pass")]
    if mode == "decrypt":
        command.append("-d")
    return run(command, data)


def authenticate(header, ciphertext, key):
    return hmac.new(key, canonical(header) + b"\n" + ciphertext, hashlib.sha256).hexdigest()


def capture(args):
    separate_locations(args.artifact_dir, args.key_dir)
    source_before = read_source(args.source_env)
    command = compose(args.source_env)
    initial = client(command, "export")
    native_before = native_snapshot("dentro-rebuild-b31_control", initial)
    payload = client(command, "export")
    native_after = native_snapshot("dentro-rebuild-b31_control", payload)
    if initial != payload or native_before != native_after:
        raise ValueError("source checkpoint changed during capture")
    source = read_source(args.source_env)
    if source != source_before:
        raise ValueError("source access configuration changed during capture")
    files = {n: (ROOT / n).read_bytes() for n in FILES}
    bundle = {"format": FORMAT, "payload": payload, "source": source, "native": native_after,
              "files": {n: base64.b64encode(v).decode() for n, v in files.items()},
              "file_sha256": {n: hashlib.sha256(v).hexdigest() for n, v in files.items()}}
    validate_bundle(bundle)
    artifact, keys = private_directory(args.artifact_dir), private_directory(args.key_dir)
    private_file(keys / "openssl.pass", secrets.token_hex(32).encode())
    private_file(keys / "authentication.key", secrets.token_bytes(32))
    ciphertext = crypt("encrypt", canonical(bundle), keys)
    header = {"format": FORMAT, "cipher": "AES-256-CBC", "kdf": "PBKDF2-SHA256:200000",
              "bytes": len(ciphertext), "sha256": hashlib.sha256(ciphertext).hexdigest()}
    envelope = {"header": header, "hmac_sha256": authenticate(header, ciphertext, (keys / "authentication.key").read_bytes())}
    private_file(artifact / "checkpoint.enc", ciphertext)
    private_file(artifact / "envelope.json", canonical(envelope))
    receipt = {"artifact": str(artifact), "key_directory": str(keys), "objects": len(payload["objects"]),
               "logical_bytes": sum(r["bytes"] for r in payload["objects"]), "ciphertext_sha256": header["sha256"],
               "stable_source": True, "native_entries": len(native_after), "runtime_file_sha256": bundle["file_sha256"]}
    private_file(artifact / "receipt.json", canonical(receipt))
    print(json.dumps(receipt, indent=2))


def load(args):
    separate_locations(args.artifact_dir, args.key_dir)
    artifact, keys = Path(args.artifact_dir).absolute(), Path(args.key_dir).absolute()
    for directory in [artifact, keys]:
        if directory.is_symlink() or stat.S_IMODE(directory.stat().st_mode) != 0o700:
            raise ValueError("backup/key directory must be private")
    for path in [artifact / "checkpoint.enc", artifact / "envelope.json", keys / "openssl.pass", keys / "authentication.key"]:
        if path.is_symlink() or stat.S_IMODE(path.stat().st_mode) != 0o600 or path.stat().st_size > recovery.MAX_INPUT:
            raise ValueError("backup/key file permissions or size invalid")
    ciphertext = (artifact / "checkpoint.enc").read_bytes()
    envelope = json.loads((artifact / "envelope.json").read_bytes())
    if set(envelope) != {"header", "hmac_sha256"}:
        raise ValueError("invalid authenticated envelope")
    header = envelope["header"]
    expected = authenticate(header, ciphertext, (keys / "authentication.key").read_bytes())
    if not isinstance(envelope["hmac_sha256"], str) or not hmac.compare_digest(expected, envelope["hmac_sha256"]):
        raise ValueError("backup authentication failed before decryption")
    if header != {"format": FORMAT, "cipher": "AES-256-CBC", "kdf": "PBKDF2-SHA256:200000", "bytes": len(ciphertext), "sha256": hashlib.sha256(ciphertext).hexdigest()}:
        raise ValueError("authenticated envelope mismatch")
    bundle = json.loads(crypt("decrypt", ciphertext, keys))
    validate_bundle(bundle)
    return bundle


def prepare(args, bundle):
    if not re.fullmatch(r"dentro-rebuild-b33-[a-z0-9-]{1,40}", args.project):
        raise ValueError("restore requires a distinct B3.3 project name")
    existing = run(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + args.project])
    if existing.strip() or run(["docker", "volume", "ls", "-q", "--filter", "label=com.docker.compose.project=" + args.project]).strip() or run(["docker", "network", "ls", "-q", "--filter", "label=com.docker.compose.project=" + args.project]).strip():
        raise ValueError("restore project already has resources")
    volumes = set(run(["docker", "volume", "ls", "--format", "{{.Name}}"] ).decode().splitlines())
    networks = set(run(["docker", "network", "ls", "--format", "{{.Name}}"] ).decode().splitlines())
    if any(args.project + "_" + n in volumes for n in ["bodies", "metadata"]) or any(args.project + "_" + n in networks for n in ["control", "clients"]):
        raise ValueError("restore resource name already exists")
    subnets = target_subnets(args.control_subnet, args.client_subnet, networks)
    target = private_directory(args.target_dir)
    for name, encoded in bundle["files"].items():
        private_file(target / name, base64.b64decode(encoded))
    (target / "clients").mkdir(mode=0o700)
    (target / "revoked").mkdir(mode=0o700)
    for name, credential in bundle["source"]["credentials"].items():
        private_file(target / "clients" / (name + ".json"), canonical(credential))
    bootstrap = {"accessKey": secrets.token_hex(12), "secretKey": secrets.token_hex(32)}
    server = json.loads(json.dumps(bundle["source"]["server"]))
    server["identities"].append({"name": "bootstrap", "credentials": [bootstrap], "actions": ["Admin"]})
    private_file(target / "s3.json", canonical(server))
    private_file(target / "bootstrap.json", canonical(bootstrap))
    private_file(target / "revoked" / "source.json", canonical(bundle["source"]["revoked_bootstrap"]))
    private_file(target / "revoked" / "target.json", canonical(bootstrap))
    private_file(target / "runtime.env", (f"STORAGE_UID={bundle['source']['uid']}\nSTORAGE_GID={bundle['source']['gid']}\nSTORAGE_SECRETS={target}\n").encode())
    override = {"services": {"client": {"volumes": ["${STORAGE_SECRETS}/revoked:/run/revoked:ro"]}}}
    if subnets:
        override["networks"] = {n: {"internal": True, "ipam": {"config": [{"subnet": value}]}} for n, value in subnets.items()}
    private_file(target / "restore.override.yaml", canonical(override))
    private_file(target / "resource-baseline.json", canonical({"volumes": sorted(volumes), "networks": sorted(networks), "subnets": subnets}))
    return target


def target_subnets(control, clients, existing_names):
    if control is None and clients is None:
        return {}
    if control is None or clients is None:
        raise ValueError("explicit control/client subnets must be supplied together")
    requested = [ipaddress.IPv4Network(value, strict=True) for value in [control, clients]]
    private = [ipaddress.IPv4Network(value) for value in ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]]
    if any(n.prefixlen != 24 or not any(n.subnet_of(p) for p in private) for n in requested) or requested[0].overlaps(requested[1]):
        raise ValueError("explicit subnets must be distinct RFC1918 IPv4 /24 networks")
    rows = json.loads(run(["docker", "network", "inspect", *sorted(existing_names)]))
    occupied = [ipaddress.ip_network(c["Subnet"]) for n in rows for c in n["IPAM"]["Config"] if "Subnet" in c]
    routes = run(["netstat", "-rn", "-f", "inet"]).decode().splitlines()
    for line in routes:
        if not line.strip():
            continue
        destination = line.split()[0]
        if not re.fullmatch(r"\d+(?:\.\d+){0,3}(?:/\d+)?", destination):
            continue
        address, *mask = destination.split("/")
        parts = address.split(".")
        prefix = int(mask[0]) if mask else 8 * len(parts)
        route = ipaddress.IPv4Network(".".join(parts + ["0"] * (4 - len(parts))) + "/" + str(prefix), strict=False)
        if route.prefixlen:
            occupied.append(route)
    if any(a.version == b.version and a.overlaps(b) for a in requested for b in occupied):
        raise ValueError("explicit subnet overlaps an existing Docker network or host route")
    return dict(zip(["control", "clients"], map(str, requested)))


def rendered_topology(command, target, project, subnets=None):
    config = json.loads(run(command + ["--profile", "tools", "config", "--format", "json"]))
    if config["name"] != project or set(config["services"]) != {"initialize", "backend", "s3", "client"}:
        raise ValueError("unexpected restore services")
    for kind, names in [("networks", {"control", "clients"}), ("volumes", {"bodies", "metadata"})]:
        if set(config[kind]) != names:
            raise ValueError("unexpected restore topology")
        for name, item in config[kind].items():
            if item["name"] != project + "_" + name or item["external"] or (kind == "networks" and not item["internal"]):
                raise ValueError("restore must use fresh internal resources")
            if item.get("driver_opts") or item.get("driver") not in {None, "bridge" if kind == "networks" else "local"}:
                raise ValueError("restore resource driver must not redirect storage/routes")
            if kind == "networks" and item.get("ipam", {}) != ({"config": [{"subnet": subnets[name]}]} if subnets else {}):
                raise ValueError("unexpected restore IPAM configuration")
    mounts = {
        "initialize": {("volume", "bodies", "/data"), ("volume", "metadata", "/metadata")},
        "backend": {("volume", "bodies", "/data"), ("volume", "metadata", "/metadata"),
                    ("bind", str(target / "filer.toml"), "/etc/seaweedfs/filer.toml"),
                    ("bind", str(target / "master.toml"), "/etc/seaweedfs/master.toml")},
        "s3": {("bind", str(target / "s3.json"), "/run/secrets/s3.json")},
        "client": {("bind", str(target), "/work"), ("bind", str(target / "clients"), "/run/identities"),
                   ("bind", str(target / "revoked"), "/run/revoked")}}
    networks = {"initialize": set(), "backend": {"control"}, "s3": {"control", "clients"}, "client": {"clients"}}
    common = {"cap_drop", "cpus", "command", "entrypoint", "image", "mem_limit", "pids_limit", "read_only", "security_opt", "user", "volumes"}
    extras = {"initialize": {"platform", "tmpfs", "cap_add", "environment", "network_mode"},
              "backend": {"platform", "tmpfs", "depends_on", "networks"},
              "s3": {"platform", "tmpfs", "depends_on", "networks"},
              "client": {"profiles", "networks", "pull_policy"}}
    for name, service in config["services"].items():
        if set(service) - common - extras[name] or (name == "initialize" and service["network_mode"] != "none"):
            raise ValueError("unexpected restore service capability")
        if set(service.get("networks", {})) != networks[name] or service.get("ports") or service.get("build"):
            raise ValueError("unexpected restore service route/build/ports")
        if service["image"] != ("sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7" if name == "client" else IMAGE):
            raise ValueError("restore image pin mismatch")
        if {(m["type"], m["source"], m["target"]) for m in service["volumes"]} != mounts[name]:
            raise ValueError("unexpected restore mount")
        if any(m["type"] == "bind" and not m["read_only"] for m in service["volumes"]):
            raise ValueError("restore bind must be read-only")
    return config


def runtime_isolation(project, target):
    rows = json.loads(run(["docker", "inspect", project + "-backend-1", project + "-s3-1"]))
    baseline = json.loads((target / "resource-baseline.json").read_bytes())
    expected_networks = [{project + "_control"}, {project + "_control", project + "_clients"}]
    network_rows = json.loads(run(["docker", "network", "inspect", project + "_control", project + "_clients"]))
    image_id = run(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"]).decode().strip()
    for row, expected in zip(rows, expected_networks):
        if set(row["NetworkSettings"]["Networks"]) != expected or row["HostConfig"]["PortBindings"] or row["Image"] != image_id:
            raise ValueError("running restore service isolation mismatch")
    if any(not n["Internal"] or n["Name"] in baseline["networks"] for n in network_rows):
        raise ValueError("running restore network is not fresh/internal")
    if baseline["subnets"]:
        for network in network_rows:
            name = network["Name"].removeprefix(project + "_")
            if [c["Subnet"] for c in network["IPAM"]["Config"]] != [baseline["subnets"][name]]:
                raise ValueError("running restore IPAM differs from validated subnets")
    backend_mounts = {(m["Type"], m.get("Name") if m["Type"] == "volume" else m["Source"], m["Destination"]) for m in rows[0]["Mounts"]}
    expected = {("volume", project + "_bodies", "/data"), ("volume", project + "_metadata", "/metadata"),
                ("bind", str(target / "filer.toml"), "/etc/seaweedfs/filer.toml"),
                ("bind", str(target / "master.toml"), "/etc/seaweedfs/master.toml")}
    if backend_mounts != expected:
        raise ValueError("running backend mounted unexpected storage")
    s3_mounts = rows[1]["Mounts"]
    if len(s3_mounts) != 2 or {(m["Type"], m["Destination"]) for m in s3_mounts} != {("volume", "/data"), ("bind", "/run/secrets/s3.json")}:
        raise ValueError("running S3 mounted unexpected storage")
    for row in rows:
        for mount in row["Mounts"]:
            if mount["Type"] == "volume" and mount["Name"] in baseline["volumes"]:
                raise ValueError("running restore reused preexisting volume")
            if mount["Type"] == "bind" and (not Path(mount["Source"]).is_relative_to(target) or mount["RW"]):
                raise ValueError("running restore bind escaped its fresh directory")
    return {"network_ids": {n["Name"]: n["Id"] for n in network_rows},
            "volume_names": sorted(m["Name"] for r in rows for m in r["Mounts"] if m["Type"] == "volume"),
            "backend_networks": sorted(expected_networks[0]), "s3_networks": sorted(expected_networks[1]),
            "image_id": image_id, "published_ports": False, "fresh_resources_verified": True, "explicit_subnets": baseline["subnets"]}


def wait_write_ready(project):
    started = run(["docker", "inspect", project + "-s3-1", "--format", "{{.State.StartedAt}}"]).decode().strip()
    deadline, attempts, members = time.monotonic() + 45, 0, None
    while time.monotonic() < deadline:
        attempts += 1
        result = subprocess.run(["docker", "logs", "--since", started, project + "-s3-1"], capture_output=True, timeout=5)
        log = result.stdout + result.stderr
        if result.returncode or len(log) > 1024 * 1024:
            raise ValueError("candidate readiness log unavailable or oversized")
        for line in log.decode().splitlines():
            if "LockRing:" in line and "received ring update" in line:
                match = re.search(r": \[([^\]]*)\]$", line)
                if not match:
                    raise ValueError("unrecognized pinned lock-ring readiness event")
                members = match.group(1)
        if members == "backend:8888.18888":
            break
        time.sleep(1)
    else:
        raise ValueError("candidate S3 did not receive a ready lock ring")
    # The pinned S3 /readyz is only liveness; master /readyz checks its actual leader.
    probe = b"import http.client,json\nc=http.client.HTTPConnection('backend',9333,timeout=5)\nc.request('GET','/readyz')\nr=c.getresponse()\nassert r.status==200, 'master is not ready'\nprint(json.dumps({'master_ready_status':r.status}))\nc.close()\n"
    output = run(["docker", "run", "--rm", "-i", "--network", project + "_control", "--pull", "never",
                  "--entrypoint", "python", "sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7", "-"], probe)
    master = json.loads(output)
    if master != {"master_ready_status": 200}:
        raise ValueError("candidate master readiness response is invalid")
    return {"s3_started_at": started, "lock_ring_members": members, "bounded_log_polls": attempts,
            **master}


def restore_contents(command, target, project, bundle):
    run(command + ["up", "-d", "--pull", "never", "backend", "s3"])
    isolation = runtime_isolation(project, target)
    bootstrap_readiness = wait_write_ready(project)
    run(command + ["run", "-T", "--rm", "--no-deps", "-v", str(target / "bootstrap.json") + ":/run/bootstrap.json:ro", "client", "bootstrap"])
    # Replace only this new profile's temporary login before restoring any bodies.
    (target / "s3.json").write_bytes(canonical(bundle["source"]["server"]))
    run(command + ["restart", "s3"])
    sealed_readiness = wait_write_ready(project)
    run(command + ["run", "-T", "--rm", "--no-deps", "--entrypoint", "python", "client", "-c", "import sys;sys.path.insert(0,'/work');import verify;verify.wait_ready()"])
    receipt = client(command, "restore", bundle["payload"])
    native = native_snapshot(project + "_control", bundle["payload"])
    if native_semantics(native, bundle["payload"]) != native_semantics(bundle["native"], bundle["payload"]):
        raise ValueError("restored native logical metadata mismatch")
    receipt.update({"project": project, "target": str(target), "native_logical_metadata_equal": True,
                    "server_config_sha256": hashlib.sha256((target / "s3.json").read_bytes()).hexdigest(),
                    "source_config_sha256": hashlib.sha256(canonical(bundle["source"]["server"])).hexdigest(),
                    "write_readiness": {"bootstrap": bootstrap_readiness, "sealed": sealed_readiness},
                    "isolation": isolation, "physical_timestamps_and_chunk_ids": "regenerated"})
    private_file(target / "restore-receipt.json", canonical(receipt))
    return receipt


def restore(args):
    bundle = load(args)
    target = prepare(args, bundle)
    command = compose(target / "runtime.env", args.project, target / "compose.yaml")
    command += ["-f", str(target / "restore.override.yaml")]
    rendered_topology(command, target, args.project, json.loads((target / "resource-baseline.json").read_bytes())["subnets"])
    try:
        receipt = restore_contents(command, target, args.project, bundle)
    except Exception as error:
        quarantine(command, target, error)
        raise
    print(json.dumps(receipt, indent=2))


def quarantine(command, target, error):
    # A failed candidate must not keep serving a partially restored namespace.
    stopped = subprocess.run(command + ["stop", "s3"], capture_output=True, timeout=30)
    private_file(target / "restore-failure.json", canonical({"status": "failed", "error_type": type(error).__name__,
                                                             "candidate_s3_stopped": stopped.returncode == 0}))
    if getattr(error, "stderr", b""):
        private_file(target / "restore-command-error.log", error.stderr)
    if stopped.returncode:
        raise RuntimeError("restore failed and candidate S3 could not be stopped") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["capture", "inspect", "restore"])
    parser.add_argument("--artifact-dir", required=True)
    parser.add_argument("--key-dir", required=True)
    parser.add_argument("--source-env")
    parser.add_argument("--target-dir")
    parser.add_argument("--project")
    parser.add_argument("--control-subnet")
    parser.add_argument("--client-subnet")
    args = parser.parse_args()
    if args.action == "capture":
        if not args.source_env:
            parser.error("capture requires --source-env")
        capture(args)
    elif args.action == "restore":
        if not args.target_dir or not args.project:
            parser.error("restore requires --target-dir and --project")
        restore(args)
    else:
        bundle = load(args)
        print(json.dumps({"authenticated": True, "objects": len(bundle["payload"]["objects"]),
                          "bytes": sum(r["bytes"] for r in bundle["payload"]["objects"])}))


if __name__ == "__main__":
    main()
