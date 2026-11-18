"""Exercise bounded S3 requests using independent scoped machine identities."""
import datetime
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import re
import socket
import sys
import time
import xml.etree.ElementTree as ET

HOST = "s3:8333"
BUCKETS = {"public": "b31-official-synthetic", "owner-a": "b31-private-owner-a",
           "owner-b": "b31-private-owner-b"}
FIXTURE = Path(__file__).with_name("fixture.txt").read_bytes()
DIGEST = hashlib.sha256(FIXTURE).hexdigest()
KEY = f"sha256/{DIGEST}"


def signature(method, path, query, body, credential, timestamp, extra=None, *, authority=HOST):
    """Sign a bounded path-style S3 request with AWS Signature Version 4."""
    return signature_for_digest(method, path, query, hashlib.sha256(body).hexdigest(), credential, timestamp,
                                extra, authority=authority)


def signature_for_digest(method, path, query, payload, credential, timestamp, extra=None, *, authority=HOST):
    """Sign an exact SHA-256 computed from a bounded owned streaming payload."""
    if (method not in {"GET", "HEAD", "PUT", "DELETE"} or not path.startswith("/")
            or not isinstance(payload, str) or not re.fullmatch(r'[0-9a-f]{64}', payload)
            or not isinstance(authority, str) or not re.fullmatch(r'[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?', authority)):
        raise ValueError("unsupported request")
    day = timestamp[:8]
    headers = {"host": authority, "x-amz-date": timestamp, "x-amz-content-sha256": payload}
    if extra:
        headers.update(extra)
    names = ";".join(sorted(headers))
    canonical = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
    request = "\n".join([method, path, query, canonical, names, payload])
    scope = f"{day}/us-east-1/s3/aws4_request"
    message = "\n".join(["AWS4-HMAC-SHA256", timestamp, scope,
                          hashlib.sha256(request.encode()).hexdigest()])
    key = ("AWS4" + credential["secretKey"]).encode()
    for part in [day, "us-east-1", "s3", "aws4_request"]:
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    digest = hmac.new(key, message.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={credential['accessKey']}/{scope}, "
                                f"SignedHeaders={names}, Signature={digest}")
    return headers


def request(method, path, credential=None, body=b"", query="", extra=None):
    """Send one finite request and return status, bounded bytes and response headers."""
    if not isinstance(body, bytes) or len(body) > 4096:
        raise ValueError("fixture request exceeds bound")
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = signature(method, path, query, body, credential, timestamp, extra) if credential else {}
    connection = http.client.HTTPConnection(HOST, timeout=5)
    try:
        connection.request(method, path + ("?" + query if query else ""), body, headers)
        response = connection.getresponse()
        data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("response exceeds bound")
        return response.status, data, dict(response.getheaders())
    finally:
        connection.close()


def identity(name):
    """Read one isolated fixture credential file from the client-only mount."""
    if name not in BUCKETS:
        raise ValueError("unknown identity")
    data = json.loads((Path("/run/identities") / f"{name}.json").read_text())
    if not isinstance(data, dict) or set(data) != {"accessKey", "secretKey"} or not all(isinstance(v, str) and v for v in data.values()):
        raise ValueError("invalid credential file")
    return data


def wait_ready():
    """Bound startup retries without retrying mutations (at most sixty-five seconds)."""
    deadline = time.monotonic() + 60
    while True:
        try:
            request("GET", "/")
            return
        except (OSError, http.client.HTTPException):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(2, remaining))


def bootstrap():
    """Create only the three deterministic fixture buckets using a temporary identity."""
    credential = json.loads(Path("/run/bootstrap.json").read_text())
    if not isinstance(credential, dict) or set(credential) != {"accessKey", "secretKey"}:
        raise ValueError("invalid bootstrap credential")
    for bucket in BUCKETS.values():
        status, _, _ = request("PUT", "/" + bucket, credential)
        if status not in {200, 409}:
            raise AssertionError(f"bucket bootstrap status {status}")
    print("bootstrap: three fixture buckets available")


def denied(label, method, path, credential=None, query="", extra=None):
    """Require explicit access denial without object bytes or storage metadata."""
    status, body, headers = request(method, path, credential, query=query, extra=extra)
    if status != 403:
        raise AssertionError(f"{label}: expected 403, received {status}")
    if method != "HEAD":
        code = ET.fromstring(body).findtext("Code")
        if code not in {"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"}:
            raise AssertionError(f"{label}: unexpected error {code}")
    if FIXTURE in body or any(tag in body for tag in [b"<Contents>", b"<ETag>", b"<LastModified>", b"<Owner>"]):
        raise AssertionError(f"{label}: response leaked fixture metadata")
    if any(k.lower() in {"etag", "last-modified", "x-amz-meta-sha256"} for k in headers):
        raise AssertionError(f"{label}: response leaked object headers")
    return {"check": label, "status": status}


def upload_fixtures(credentials):
    """Keep the two authorized synthetic uploads independent and verify exact bytes."""
    if set(credentials) != set(BUCKETS):
        raise ValueError("fixture identities missing")
    results = []
    for name in ["public", "owner-a"]:
        path = f"/{BUCKETS[name]}/{KEY}"
        status, _, _ = request("PUT", path, credentials[name], FIXTURE)
        if status != 200:
            raise AssertionError(f"{name}: PUT returned {status}")
        status, body, _ = request("GET", path, credentials[name])
        if status != 200 or body != FIXTURE or hashlib.sha256(body).hexdigest() != DIGEST:
            raise AssertionError(f"{name}: GET bytes/hash mismatch")
        results.append({"scope": name, "bucket": BUCKETS[name], "key": KEY,
                        "bytes": len(body), "sha256": DIGEST, "put": 200, "get": 200})
    return results


def verify():
    """Prove scoped reads and existing-object denials after two authorized uploads."""
    credentials = {name: identity(name) for name in BUCKETS}
    results = upload_fixtures(credentials)
    private = f"/{BUCKETS['owner-a']}/{KEY}"
    checks = []
    for name, credential in [("anonymous", None), ("public", credentials["public"]),
                             ("owner-b", credentials["owner-b"]),
                             ("wrong", {"accessKey": "invalid", "secretKey": "invalid"}),
                             ("bad-signature", dict(credentials["owner-a"], secretKey="invalid"))]:
        for method in ["GET", "HEAD", "PUT"]:
            checks.append(denied(f"{name}-private-{method}", method, private, credential))
        checks.append(denied(f"{name}-private-LIST", "GET", f"/{BUCKETS['owner-a']}",
                             credential, query="list-type=2"))
    checks.append(denied("anonymous-public-GET", "GET", f"/{BUCKETS['public']}/{KEY}"))
    checks.append(denied("anonymous-public-LIST", "GET", f"/{BUCKETS['public']}", query="list-type=2"))
    checks.append(denied("owner-a-public-acl", "PUT", private, credentials["owner-a"],
                         extra={"x-amz-acl": "public-read"}))
    status, listing, _ = request("GET", "/", credentials["owner-b"])
    names = {node.text for node in ET.fromstring(listing).findall(".//{*}Bucket/{*}Name")}
    if status != 200 or names != {BUCKETS["owner-b"]}:
        raise AssertionError("owner-b root listing exposed another scope")
    checks.append({"check": "owner-b-root-list-filtered", "status": status})
    # DNS isolation is supplemental; the Compose attachment check verifies no backend route.
    try:
        socket.getaddrinfo("backend", 8888)
    except socket.gaierror:
        checks.append({"check": "backend-not-in-client-dns", "denied": True})
    else:
        raise AssertionError("client can resolve native backend")
    status, body, _ = request("GET", private, credentials["owner-a"])
    if status != 200 or body != FIXTURE:
        raise AssertionError("negative tests changed private fixture")
    print(json.dumps({"objects": results, "denials": checks}, indent=2))


if __name__ == "__main__":
    wait_ready()
    if sys.argv[1:] == ["bootstrap"]:
        bootstrap()
    elif not sys.argv[1:]:
        verify()
    else:
        raise SystemExit("usage: verify.py [bootstrap]")
