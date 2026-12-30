import base64
import hashlib
import ipaddress
import secrets
import socket
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

_ph = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _get_fernet() -> Fernet:
    settings = get_settings()
    raw_key = settings.master_encryption_key.strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            # Derive a valid 32-byte Fernet key deterministically from arbitrary secret string
            derived = base64.urlsafe_b64encode(hashlib.sha256(raw_key.encode("utf-8")).digest())
            return Fernet(derived)
    # Dev fallback derived from session_secret
    derived = base64.urlsafe_b64encode(hashlib.sha256(settings.session_secret.encode("utf-8")).digest())
    return Fernet(derived)


def encrypt_secret(plaintext: str) -> tuple[str, str]:
    """Envelope-encrypt a secret string. Returns (ciphertext, key_version)."""
    settings = get_settings()
    token = _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")
    return token, settings.master_key_version


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored secret with current master key") from exc


def mask_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    if len(plaintext) <= 6:
        return "••••••"
    return f"{plaintext[:3]}••••{plaintext[-4:]}"


def validate_public_url(url: str, allowed_hosts: set[str] | None = None) -> str:
    """SSRF protection: require http/https and block private/loopback/link-local/metadata IPs."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http and https URLs are permitted")
    host = parsed.hostname
    if not host:
        raise ValueError("URL must include a hostname")
    if allowed_hosts and host.lower() not in allowed_hosts:
        raise ValueError(f"Host {host} is not in the allowed provider list")
    if host.lower() in {"localhost", "metadata.google.internal"}:
        raise ValueError("Localhost and cloud metadata hosts are blocked")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Unable to resolve host: {host}") from exc
    for _, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError(f"Blocked non-public IP address for host {host}")
    return url.strip()


def sanitize_csv_cell(value: str) -> str:
    """Prevent CSV formula injection in exports."""
    if not value:
        return value
    if value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
