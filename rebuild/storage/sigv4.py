"""AWS Signature Version 4 for the S3-compatible object stores, plus one bounded signed request helper.

Production code imports this as rebuild.storage.sigv4; the storage verification scripts import it by
bare name because they run flat inside their own containers (/work).
"""
import datetime
import hashlib
import hmac
import http.client
import re

HOST = "s3:8333"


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
