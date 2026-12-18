"""Field-level encryption for personal data at rest (Fernet: AES-128-CBC + HMAC-SHA256).

DATA_ENCRYPTION_KEYS is a comma-separated list of Fernet keys: the first encrypts, all of them decrypt,
so keys can be rotated (add a new key in front, run `python -m app.encrypt_data`, then drop the old one).
Without keys, values are stored in plain text exactly as before; values written while a key was set are
always read back with the key. LOSING THE KEYS MAKES THE ENCRYPTED DATA UNRECOVERABLE: back them up
separately from the database."""
import json
from functools import lru_cache

from cryptography.fernet import InvalidToken, MultiFernet, Fernet
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

PREFIX = "enc:v1:"


@lru_cache
def _fernet(keys: str) -> MultiFernet | None:
    parts = [k.strip() for k in keys.split(",") if k.strip()]
    return MultiFernet([Fernet(k.encode()) for k in parts]) if parts else None


def fernet() -> MultiFernet | None:
    from app.core.config import get_settings
    return _fernet(get_settings().data_encryption_keys)


def encrypt(text: str | None) -> str | None:
    f = fernet()
    if text is None or f is None:
        return text
    return PREFIX + f.encrypt(text.encode()).decode()


def decrypt(stored: str | None) -> str | None:
    if stored is None or not stored.startswith(PREFIX):
        return stored  # plain value (written before encryption was enabled)
    f = fernet()
    if f is None:
        raise RuntimeError("Encrypted data found but DATA_ENCRYPTION_KEYS is not set")
    try:
        return f.decrypt(stored[len(PREFIX):].encode()).decode()
    except InvalidToken as e:
        raise RuntimeError("Encrypted data cannot be decrypted with the configured DATA_ENCRYPTION_KEYS") from e


class EncryptedText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt(value)

    def process_result_value(self, value, dialect):
        return decrypt(value)


class EncryptedJSON(TypeDecorator):
    """A JSON document stored as (optionally encrypted) text."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(json.dumps(value, default=str, separators=(",", ":")))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return value
        return json.loads(decrypt(value))
