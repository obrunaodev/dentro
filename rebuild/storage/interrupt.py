"""Qualify interrupted S3 PUT visibility using bounded, isolated synthetic keys."""
import datetime
import hashlib
import http.client
import json
import socket
import time
import uuid
from urllib.parse import quote
import xml.etree.ElementTree as ET

import verify

BODY = (b"DENTRO B3.2 interrupted upload synthetic fixture.\n" * 90)[:4096]
PREFIX_BYTES = 1024


def snapshot(path, credential, expected):
    """Require authorized GET, HEAD and exact-key LIST to agree on complete bytes."""
    bucket, key = path.lstrip("/").split("/", 1)
    get, body, _ = verify.request("GET", path, credential)
    head, _, headers = verify.request("HEAD", path, credential)
    status, listing, _ = verify.request("GET", "/" + bucket, credential,
                                        query="list-type=2&prefix=" + quote(key, safe=""))
    if status != 200:
        raise AssertionError(f"authorized LIST returned {status}")
    entries = ET.fromstring(listing).findall("{*}Contents")
    keys = [entry.findtext("{*}Key") for entry in entries]
    if expected is None:
        if (get, head, keys) != (404, 404, []):
            raise AssertionError(f"incomplete object visible: GET={get} HEAD={head} LIST={keys}")
        if ET.fromstring(body).findtext("Code") != "NoSuchKey":
            raise AssertionError("GET absence was not NoSuchKey")
    elif (get, head, body, headers.get("Content-Length"), keys) != (
            200, 200, expected, str(len(expected)), [key]):
        raise AssertionError("complete object bytes, length or listing changed")
    elif entries[0].findtext("{*}Size") != str(len(expected)):
        raise AssertionError("LIST object size changed")
    return {"get": get, "head": head, "listed": bool(keys),
            "bytes": len(expected) if expected is not None else 0}


def open_prefix(path, credential, body):
    """Send a signed full-body declaration with only a strict prefix on the socket."""
    if not isinstance(body, bytes) or not PREFIX_BYTES < len(body) <= 4096:
        raise ValueError("body must exceed prefix and fit the 4096-byte fixture bound")
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = verify.signature("PUT", path, "", body, credential, timestamp,
                               {"content-length": str(len(body))})
    connection = http.client.HTTPConnection(verify.HOST, timeout=5)
    try:
        connection.putrequest("PUT", path, skip_host=True)
        for name, value in headers.items():
            connection.putheader(name, value)
        connection.endheaders()
        connection.send(body[:PREFIX_BYTES])
        return connection
    except (OSError, http.client.HTTPException):
        connection.close()
        raise


def interrupt_case(path, credential, body, previous):
    """Observe the live incomplete stream, cut it, and require stable visibility."""
    observations = [{"phase": "before", **snapshot(path, credential, previous)}]
    connection = open_prefix(path, credential, body)
    try:
        observations.append({"phase": "during", **snapshot(path, credential, previous)})
        connection.sock.shutdown(socket.SHUT_WR)
        response = connection.getresponse()
        error = response.read(4097)
        if len(error) > 4096 or response.status not in {400, 408, 499}:
            raise AssertionError(f"incomplete PUT unexpectedly accepted: {response.status}")
        observations.append({"phase": "abort-response", "status": response.status,
                             "code": ET.fromstring(error).findtext("Code")})
    finally:
        connection.close()
    for delay in [0, 0.2, 0.8]:
        time.sleep(delay)
        observations.append({"phase": "after", **snapshot(path, credential, previous)})
    return observations


def complete(path, credential, body):
    """Require a successful whole-object retry and independent downloaded hash."""
    status, _, _ = verify.request("PUT", path, credential, body,
                                  extra={"content-length": str(len(body))})
    if status != 200:
        raise AssertionError(f"full PUT returned {status}")
    observation = snapshot(path, credential, body)
    status, downloaded, _ = verify.request("GET", path, credential)
    digest = hashlib.sha256(body).hexdigest()
    if status != 200 or hashlib.sha256(downloaded).hexdigest() != digest:
        raise AssertionError("retry SHA-256 mismatch")
    return {"put": status, "sha256": digest, **observation}



def reject_corrupt(path, credential, body):
    """Require a full-length mismatched payload digest to preserve prior bytes."""
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = verify.signature("PUT", path, "", body, credential, timestamp)
    corrupt = bytes([body[0] ^ 1]) + body[1:]
    connection = http.client.HTTPConnection(verify.HOST, timeout=5)
    try:
        connection.request("PUT", path, corrupt, headers)
        response = connection.getresponse()
        error = response.read(4097)
        if response.status != 400 or len(error) > 4096:
            raise AssertionError(f"corrupt payload status {response.status}")
        code = ET.fromstring(error).findtext("Code")
        if code != "XAmzContentSHA256Mismatch":
            raise AssertionError(f"corrupt payload unexpected error {code}")
    finally:
        connection.close()
    return {"put": response.status, "code": code, **snapshot(path, credential, body)}


def run():
    """Run interruption controls without rewriting or deleting the B3.1 fixtures."""
    credentials = {name: verify.identity(name) for name in verify.BUCKETS}
    for name in ["public", "owner-a"]:
        snapshot(f"/{verify.BUCKETS[name]}/{verify.KEY}", credentials[name], verify.FIXTURE)
    credential = credentials["owner-a"]
    run_id = uuid.uuid4().hex
    digest = hashlib.sha256(BODY).hexdigest()
    base = f"/{verify.BUCKETS['owner-a']}/b32/{run_id}/sha256/{digest}"
    fresh = base + "/fresh"
    replacement = base + "/replacement"
    prior = b"DENTRO B3.2 prior complete synthetic fixture.\n"
    results = {"run_id": run_id, "body_bytes": len(BODY), "prefix_bytes": PREFIX_BYTES,
               "sha256": digest, "fresh_key": fresh, "replacement_key": replacement}
    status, error, _ = verify.request("PUT", fresh, dict(credential, secretKey="invalid"), BODY,
                                       extra={"content-length": str(len(BODY))})
    if status != 403 or ET.fromstring(error).findtext("Code") != "SignatureDoesNotMatch":
        raise AssertionError(f"wrong-secret PUT unexpected status {status}")
    results["wrong_secret_put"] = {"status": status, **snapshot(fresh, credential, None)}
    results["fresh_interruption"] = interrupt_case(fresh, credential, BODY, None)
    results["fresh_retry"] = complete(fresh, credential, BODY)
    results["replacement_seed"] = complete(replacement, credential, prior)
    results["replacement_interruption"] = interrupt_case(replacement, credential, BODY, prior)
    results["replacement_retry"] = complete(replacement, credential, BODY)
    results["corrupt_replacement"] = reject_corrupt(replacement, credential, BODY)
    results["denials"] = [verify.denied("anonymous-fresh-GET", "GET", fresh),
                          verify.denied("owner-b-fresh-GET", "GET", fresh, credentials["owner-b"]),
                          verify.denied("wrong-secret-fresh-GET", "GET", fresh,
                                        dict(credential, secretKey="invalid"))]
    for name in ["public", "owner-a"]:
        snapshot(f"/{verify.BUCKETS[name]}/{verify.KEY}", credentials[name], verify.FIXTURE)
    results["original_fixtures_preserved"] = True
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    run()
