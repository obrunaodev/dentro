"""Bound password work and validate public/private browser deployment settings."""
from dataclasses import dataclass
import hashlib
import hmac
import os
import re
import secrets
import threading
from urllib.parse import urlsplit

PASSWORD_WORK = threading.BoundedSemaphore(2)
COOKIE = 'dentro_rebuild_session'


@dataclass(frozen=True)
class Settings:
    """Validated deployment policy shared by account handlers."""
    origin: str
    secure: bool


def settings():
    """Fail closed on public origins and any unsupported development login flag."""
    mode = os.environ.get('APP_MODE', 'public')
    origin = os.environ.get('APP_ORIGIN', '')
    parsed = urlsplit(origin)
    auto = os.environ.get('DEV_AUTO_LOGIN', 'false')
    if (mode not in ('local', 'public') or auto not in ('false', '0')
            or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or origin.endswith('/')
            or parsed.scheme not in ('http', 'https') or any(ord(c) <= 32 for c in origin)
            or not re.fullmatch(r'[A-Za-z0-9.-]{1,253}|::1', parsed.hostname)
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)):
        raise ValueError('Invalid account deployment configuration')
    if mode == 'public' and parsed.scheme != 'https':
        raise ValueError('Public accounts require HTTPS')
    if mode == 'local' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Local accounts require a loopback browser origin')
    return Settings(origin, mode == 'public' or parsed.scheme == 'https')


def password_bytes(password, creating=False):
    """Bound password input before expensive hashing without truncation."""
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        raise ValueError('Invalid password input')
    raw = password.encode('utf-8')
    if len(raw) > 512 or (creating and len(password) < 12):
        raise ValueError('Invalid password input')
    return raw


def _password_key(raw, salt):
    if not PASSWORD_WORK.acquire(blocking=False):
        raise BlockingIOError('Password capacity busy')
    try:
        return hashlib.scrypt(raw, salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024 * 1024, dklen=32)
    finally:
        PASSWORD_WORK.release()


def hash_password(password):
    """Create a salted versioned stdlib scrypt password hash."""
    raw = password_bytes(password, creating=True)
    salt = secrets.token_bytes(16)
    return f'scrypt-32768-8-3${salt.hex()}${_password_key(raw, salt).hex()}'


def verify_password(password, encoded):
    """Compare a bounded password against the supported versioned hash."""
    raw = password_bytes(password)
    if not isinstance(encoded, str) or not re.fullmatch(r'scrypt-32768-8-3\$[a-f0-9]{32}\$[a-f0-9]{64}', encoded):
        raise ValueError('Unsupported stored password hash')
    _, salt, expected = encoded.split('$')
    return hmac.compare_digest(_password_key(raw, bytes.fromhex(salt)).hex(), expected)


def token_digest(token):
    """Validate opaque session-token shape before database lookup."""
    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token):
        raise ValueError('Invalid session token')
    return hashlib.sha256(token.encode('ascii')).hexdigest()
