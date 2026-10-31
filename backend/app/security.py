"""Password and opaque session-token primitives for the local prototype."""
import hashlib
import hmac
import secrets


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with scrypt and a fresh random salt."""
    if not password:
        raise ValueError('password is required')
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return f'{salt.hex()}:{digest.hex()}'


def verify_password(password: str, encoded: str) -> bool:
    """Verify a password against an encoded scrypt digest."""
    try:
        salt_hex, digest_hex = encoded.split(':', 1)
        calculated = hash_password(password, bytes.fromhex(salt_hex)).split(':', 1)[1]
        return hmac.compare_digest(calculated, digest_hex)
    except ValueError:
        return False


def token_digest(token: str) -> str:
    """Store a one-way digest instead of the bearer session token."""
    return hashlib.sha256(token.encode()).hexdigest()
