"""Export and restore a bounded, private, unversioned S3 fixture checkpoint."""
import base64
import hashlib
import http.client
import json
from pathlib import Path
import re
import socket
import sys
import urllib.parse
import xml.etree.ElementTree as ET

import verify

MAX_OBJECT = 8 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
MAX_OBJECTS = 1000
MAX_INPUT = 32 * 1024 * 1024
HEADERS = {"content-type", "content-encoding", "content-disposition", "content-language",
           "cache-control", "expires"}
ABSENT_CONFIG = {"policy": "NoSuchBucketPolicy", "lifecycle": "NoSuchLifecycleConfiguration",
                 "cors": "NoSuchCORSConfiguration"}


def call(method, path, credential=None, body=b"", query="", extra=None):
    """Issue one bounded signed request without retrying a write."""
    if method not in {"GET", "HEAD", "PUT"} or not isinstance(body, bytes) or len(body) > MAX_OBJECT:
        raise ValueError("invalid recovery request")
    import datetime
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = verify.signature(method, path, query, body, credential, stamp, extra) if credential else {}
    connection = http.client.HTTPConnection(verify.HOST, timeout=5)
    try:
        connection.request(method, path + ("?" + query if query else ""), body, headers)
        response = connection.getresponse()
        data = response.read(MAX_OBJECT + 1)
        if len(data) > MAX_OBJECT:
            raise ValueError("recovery response exceeds bound")
        return response.status, data, {k.lower(): v for k, v in response.getheaders()}
    finally:
        connection.close()


def object_path(bucket, key):
    """Encode an S3 key as a URL, never as a local filesystem path."""
    if bucket not in verify.BUCKETS.values() or not isinstance(key, str) or not key or len(key.encode()) > 1024:
        raise ValueError("invalid object namespace")
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", key) or any(p in {"", ".", ".."} for p in key.split("/")):
        raise ValueError("unsupported unsafe fixture key")
    return "/" + bucket + "/" + urllib.parse.quote(key, safe="/-_.~")


def parsed(method, path, credential, query):
    status, body, _ = call(method, path, credential, query=query)
    if status != 200:
        raise ValueError(f"metadata request failed: {query} {status}")
    return ET.fromstring(body)


def inventory(credentials):
    """Enumerate every scoped bucket and reject a truncated or oversized listing."""
    rows = []
    for scope, bucket in verify.BUCKETS.items():
        root = parsed("GET", "/", credentials[scope], "")
        names = [n.text for n in root.findall(".//{*}Bucket/{*}Name")]
        if names != [bucket]:
            raise ValueError("root bucket scope changed")
        listing = parsed("GET", "/" + bucket, credentials[scope], "list-type=2&max-keys=1000")
        if listing.findtext("{*}IsTruncated") != "false" or listing.findall("{*}CommonPrefixes"):
            raise ValueError("incomplete bucket listing")
        for node in listing.findall("{*}Contents"):
            key = node.findtext("{*}Key")
            object_path(bucket, key)
            rows.append({"scope": scope, "bucket": bucket, "key": key,
                         "bytes": int(node.findtext("{*}Size")), "etag": node.findtext("{*}ETag"),
                         "listed_modified": node.findtext("{*}LastModified")})
    if len(rows) > MAX_OBJECTS or sum(r["bytes"] for r in rows) > MAX_TOTAL:
        raise ValueError("inventory exceeds bound")
    if len({(r["bucket"], r["key"]) for r in rows}) != len(rows):
        raise ValueError("duplicate inventory key")
    return sorted(rows, key=lambda r: (r["bucket"], r["key"]))


def bucket_config(credentials):
    """Require the fixture's empty location/versioning and absent supported policies."""
    result = {}
    for scope, bucket in verify.BUCKETS.items():
        path, credential = "/" + bucket, credentials[scope]
        location = parsed("GET", path, credential, "location=")
        versioning = parsed("GET", path, credential, "versioning=")
        uploads = parsed("GET", path, credential, "uploads=")
        if any(n.text for n in location.iter() if n is not location) or list(versioning):
            raise ValueError("nondefault location/versioning is unsupported")
        if uploads.findtext("{*}IsTruncated") != "false" or uploads.findall("{*}Upload"):
            raise ValueError("active or incomplete multipart listing")
        absent = {}
        for name, code in ABSENT_CONFIG.items():
            status, body, _ = call("GET", path, credential, query=name + "=")
            if status != 404 or ET.fromstring(body).findtext("Code") != code:
                raise ValueError("nondefault bucket configuration is unsupported: " + name)
            absent[name] = code
        result[bucket] = {"location": "", "versioning": "disabled", "uploads": 0, "absent": absent}
    return result


def supported_headers(headers):
    result = {k: v for k, v in headers.items() if k in HEADERS or k.startswith("x-amz-meta-")}
    unknown = [k for k in headers if k.startswith("x-amz-") and
               k != "x-amz-request-id" and not k.startswith("x-amz-meta-")]
    if unknown or "content-type" not in result:
        raise ValueError("unsupported object metadata")
    return result


def export():
    """Read all bodies and metadata between identical complete inventory observations."""
    credentials = {name: verify.identity(name) for name in verify.BUCKETS}
    before, configs = inventory(credentials), bucket_config(credentials)
    objects, blobs = [], {}
    for row in before:
        path, credential = object_path(row["bucket"], row["key"]), credentials[row["scope"]]
        status, _, head = call("HEAD", path, credential)
        if status != 200 or int(head["content-length"]) != row["bytes"] or head["etag"] != row["etag"]:
            raise ValueError("object changed before export")
        conditions = {"if-match": head["etag"], "if-unmodified-since": head["last-modified"]}
        status, body, get = call("GET", path, credential, extra=conditions)
        if status != 200 or len(body) != row["bytes"] or supported_headers(get) != supported_headers(head):
            raise ValueError("object export failed or metadata changed")
        if get["etag"] != head["etag"] or get["last-modified"] != head["last-modified"]:
            raise ValueError("object changed during export")
        digest = hashlib.sha256(body).hexdigest()
        blobs[digest] = base64.b64encode(body).decode()
        objects.append(dict(row, sha256=digest, headers=supported_headers(head),
                            last_modified=head["last-modified"]))
    if inventory(credentials) != before or bucket_config(credentials) != configs:
        raise ValueError("source changed during export")
    for row in objects:
        status, _, headers = call("HEAD", object_path(row["bucket"], row["key"]), credentials[row["scope"]])
        if status != 200 or supported_headers(headers) != row["headers"] or headers["etag"] != row["etag"] or headers["last-modified"] != row["last_modified"]:
            raise ValueError("source metadata changed after export")
    print(json.dumps({"format": 1, "buckets": configs, "objects": objects, "blobs": blobs}, sort_keys=True))


def validate(payload):
    """Validate all object names, metadata, counts and blob hashes before any write."""
    if not isinstance(payload, dict) or set(payload) != {"format", "buckets", "objects", "blobs"} or payload["format"] != 1:
        raise ValueError("invalid checkpoint schema")
    if set(payload["buckets"]) != set(verify.BUCKETS.values()):
        raise ValueError("checkpoint bucket mismatch")
    defaults = {"location": "", "versioning": "disabled", "uploads": 0, "absent": ABSENT_CONFIG}
    if any(config != defaults for config in payload["buckets"].values()):
        raise ValueError("unsupported checkpoint bucket configuration")
    objects, blobs = payload["objects"], payload["blobs"]
    if not isinstance(objects, list) or not objects or len(objects) > MAX_OBJECTS or not isinstance(blobs, dict):
        raise ValueError("invalid checkpoint objects")
    decoded = {}
    for digest, encoded in blobs.items():
        if not re.fullmatch("[0-9a-f]{64}", digest) or not isinstance(encoded, str) or len(encoded) > (MAX_OBJECT * 4 // 3 + 8):
            raise ValueError("invalid content-addressed blob")
        body = base64.b64decode(encoded, validate=True)
        if len(body) > MAX_OBJECT or hashlib.sha256(body).hexdigest() != digest:
            raise ValueError("checkpoint blob hash mismatch")
        decoded[digest] = body
    seen, total, used = set(), 0, set()
    fields = {"scope", "bucket", "key", "bytes", "etag", "listed_modified", "sha256", "headers", "last_modified"}
    for row in objects:
        if not isinstance(row, dict) or set(row) != fields or row["scope"] not in verify.BUCKETS:
            raise ValueError("invalid checkpoint object")
        if verify.BUCKETS[row["scope"]] != row["bucket"]:
            raise ValueError("checkpoint owner mismatch")
        object_path(row["bucket"], row["key"])
        namespace = row["bucket"], row["key"]
        if namespace in seen or row["sha256"] not in decoded:
            raise ValueError("duplicate or missing checkpoint object")
        if type(row["bytes"]) is not int or row["bytes"] != len(decoded[row["sha256"]]):
            raise ValueError("checkpoint byte count mismatch")
        headers = row["headers"]
        if not isinstance(headers, dict) or "content-type" not in headers:
            raise ValueError("missing object headers")
        if any(not isinstance(k, str) or (k not in HEADERS and not re.fullmatch(r"x-amz-meta-[a-z0-9-]{1,128}", k)) or
               not isinstance(v, str) or len(v) > 8192 or any(ord(c) < 32 or ord(c) > 126 for c in v)
               for k, v in headers.items()) or len(headers) > 32:
            raise ValueError("invalid restored object headers")
        seen.add(namespace)
        used.add(row["sha256"])
        total += row["bytes"]
    if total > MAX_TOTAL or used != set(decoded):
        raise ValueError("checkpoint bounds or blob set mismatch")
    return decoded


def denial(method, path, credential=None, query=""):
    status, body, headers = call(method, path, credential, query=query)
    if status != 403 or any(k in headers for k in ["etag", "last-modified"]) or any(k.startswith("x-amz-meta-") for k in headers):
        raise ValueError("restored access denial failed")
    if method != "HEAD" and (ET.fromstring(body).findtext("Code") not in
                             {"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch"} or b"<Contents>" in body):
        raise ValueError("restored denial exposed metadata")
    return 1


def verify_restored(payload, credentials):
    """Check every body/header, complete scope listings and unauthorized object reads."""
    decoded = validate(payload)
    rows = inventory(credentials)
    expected = {(r["bucket"], r["key"], r["bytes"]) for r in payload["objects"]}
    if {(r["bucket"], r["key"], r["bytes"]) for r in rows} != expected or bucket_config(credentials) != payload["buckets"]:
        raise ValueError("restored inventory/config mismatch")
    revoked = [json.loads(Path("/run/revoked/" + name + ".json").read_text()) for name in ["source", "target"]]
    denials, results = 0, []
    for row in payload["objects"]:
        path = object_path(row["bucket"], row["key"])
        for method in ["GET", "HEAD"]:
            status, body, headers = call(method, path, credentials[row["scope"]])
            if status != 200 or supported_headers(headers) != row["headers"] or int(headers["content-length"]) != row["bytes"]:
                raise ValueError("restored object metadata mismatch")
            if method == "GET" and body != decoded[row["sha256"]]:
                raise ValueError("restored object byte/hash mismatch")
        forbidden = [None, {"accessKey": "invalid", "secretKey": "invalid"},
                     dict(credentials[row["scope"]], secretKey="invalid"), *revoked,
                     *[credentials[name] for name in verify.BUCKETS if name != row["scope"]]]
        for credential in forbidden:
            for method in ["GET", "HEAD"]:
                denials += denial(method, path, credential)
        results.append({k: row[k] for k in ["scope", "bucket", "key", "bytes", "sha256"]})
    for scope, bucket in verify.BUCKETS.items():
        forbidden = [None, *revoked, {"accessKey": "invalid", "secretKey": "invalid"},
                     dict(credentials[scope], secretKey="invalid"),
                     *[credentials[n] for n in verify.BUCKETS if n != scope]]
        for credential in forbidden:
            denials += denial("GET", "/" + bucket, credential, "list-type=2")
    try:
        socket.getaddrinfo("backend", 8888)
    except socket.gaierror:
        pass
    else:
        raise ValueError("native backend resolves from restore client")
    return {"objects": results, "object_count": len(results), "bytes": sum(r["bytes"] for r in results),
            "denials": denials, "buckets": payload["buckets"], "native_backend_dns_denied": True}


def restore(payload):
    """Refuse a nonempty target and restore only a fully validated checkpoint."""
    decoded = validate(payload)
    credentials = {name: verify.identity(name) for name in verify.BUCKETS}
    if inventory(credentials):
        raise ValueError("restore target is not empty")
    if bucket_config(credentials) != payload["buckets"]:
        raise ValueError("target bucket defaults mismatch")
    for row in payload["objects"]:
        status, _, _ = call("PUT", object_path(row["bucket"], row["key"]), credentials[row["scope"]],
                            decoded[row["sha256"]], extra=row["headers"])
        if status != 200:
            raise ValueError(f"restore PUT failed: {status}")
    print(json.dumps(verify_restored(payload, credentials), sort_keys=True))


if __name__ == "__main__":
    if sys.argv[1:] == ["export"]:
        export()
    elif sys.argv[1:] in [["restore"], ["verify"]]:
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            raise SystemExit("checkpoint input exceeds bound")
        payload = json.loads(data)
        if sys.argv[1] == "restore":
            restore(payload)
        else:
            print(json.dumps(verify_restored(payload, {n: verify.identity(n) for n in verify.BUCKETS}), sort_keys=True))
    else:
        raise SystemExit("usage: recovery.py export|restore|verify")
