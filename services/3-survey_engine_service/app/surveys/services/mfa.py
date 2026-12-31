"""TOTP second factor for administrators (RFC 6238, stdlib only).

Replay protection uses ``AdminMFA.last_used_at`` as the start (UTC) of the
last accepted timestep. A code from a timestep at or before that marker is
rejected, so one code cannot be verified twice. Two limitations are accepted
and documented (see docs/threat-model.md):

- the confirmation code itself is not marked used at enrollment time, so it
  can be replayed for a login within the same 30-second step (and the ±1
  verification window) immediately after confirming;
- while a code remains valid (its step ± the window), a fresh code from the
  current step is always accepted, so the restriction only blocks reuse of an
  already-verified code, not a new code from the same step.
"""
import base64
import hashlib
import hmac
import secrets
import struct
from datetime import datetime, timedelta, timezone

STEP = 30
DIGITS = 6
RECOVERY_CODE_COUNT = 8


def generate_totp_secret():
    """Return a new base32 TOTP secret (160 random bits)."""
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii').rstrip('=')


def _decode_secret(secret):
    padded = secret + '=' * ((8 - len(secret) % 8) % 8)
    try:
        return base64.b32decode(padded, casefold=True)
    except Exception:
        return None


def _hotp(key, counter, digits=DIGITS):
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def _counter(for_time, step=STEP):
    if isinstance(for_time, datetime):
        # Naive datetimes are treated as UTC (SQLite reads ``last_used_at``
        # back naive even when USE_TZ is on); aware ones use their offset.
        if for_time.tzinfo is None:
            for_time = for_time.replace(tzinfo=timezone.utc)
        seconds = for_time.timestamp()
    else:
        seconds = float(for_time)
    return int(seconds // step)


def totp_code(secret, for_time, step=STEP, digits=DIGITS):
    """Return the TOTP code for ``secret`` at ``for_time`` (datetime or epoch)."""
    key = _decode_secret(secret)
    if key is None:
        raise ValueError('Invalid base32 secret.')
    return _hotp(key, _counter(for_time, step), digits)


def step_start(counter, step=STEP):
    """Naive-UTC datetime at the start of a timestep.

    This is stored in ``AdminMFA.last_used_at``. Django with ``USE_TZ=True``
    persists datetimes in UTC but reads them back **naive** from SQLite (and
    with PostgreSQL precision to the microsecond), so naive-UTC round-trips
    exactly while aware datetimes get shifted; see :func:`_counter`.
    """
    return datetime.utcfromtimestamp(counter * step)


def verify_totp(secret, code, window=1, for_time=None, last_used_at=None):
    """Verify a code within ±``window`` steps.

    Returns the accepted timestep counter, or None. ``last_used_at`` is the
    previously accepted step marker (the value :func:`step_start` returned
    when that code was stored); timesteps at or before it are rejected so a
    verified code cannot be replayed. Comparison is constant time
    (``hmac.compare_digest``).
    """
    if not isinstance(code, str) or not code.strip():
        return None
    code = code.strip()
    key = _decode_secret(secret)
    if key is None:
        return None
    now = for_time if for_time is not None else datetime.now(timezone.utc)
    current = _counter(now)
    last = _counter(last_used_at) if last_used_at is not None else None
    for candidate in range(current - window, current + window + 1):
        if last is not None and candidate <= last:
            continue
        if hmac.compare_digest(_hotp(key, candidate), code):
            return candidate
    return None


def generate_recovery_codes():
    """Return RECOVERY_CODE_COUNT single-use codes; shown once, stored hashed."""
    return [secrets.token_hex(4) for _ in range(RECOVERY_CODE_COUNT)]


def hash_recovery_code(code):
    return hashlib.sha256(code.strip().encode('utf-8')).hexdigest()


def use_recovery_code(mfa, code):
    """Consume a single-use recovery code. Returns True when it matched.

    Codes are stored as SHA-256 hashes; each candidate is compared in
    constant time. The matched hash is removed from the list on success.
    """
    if not isinstance(code, str) or not code.strip():
        return False
    digest = hash_recovery_code(code)
    remaining = []
    matched = False
    for stored in mfa.recovery_codes or []:
        if not matched and isinstance(stored, str) and hmac.compare_digest(stored, digest):
            matched = True
        else:
            remaining.append(stored)
    if not matched:
        return False
    mfa.recovery_codes = remaining
    mfa.save(update_fields=['recovery_codes'])
    return True


# --- At-rest protection of the TOTP secret (X-14) ------------------------
# The base32 secret is sealed with AES-256-GCM under a key derived from the
# MFA_SECRET_KEY setting (env, outside the database and Git). The stored
# value is "enc:<version>:<nonce>:<ciphertext+tag>" (base64). Old plaintext
# rows keep working: they are re-sealed on the next successful verification.
import os

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # pragma: no cover - cryptography is in requirements
    AESGCM = None

SECRET_VERSION = 1


def _mfa_key():
    raw = os.environ.get('MFA_SECRET_KEY', '')
    if not raw:
        return None
    return hashlib.pbkdf2_hmac('sha256', raw.encode('utf-8'), b'porsnama-mfa-v1', 100_000)


def seal_secret(plain):
    """Seal a base32 TOTP secret, or store it as-is when no key is configured.

    Without MFA_SECRET_KEY the platform cannot protect the secret at rest, so
    sensitive operations must fail closed at the API layer (see apis/mfa.py).
    """
    key = _mfa_key()
    if key is None or AESGCM is None:
        return plain
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(key).encrypt(nonce, plain.encode('ascii'), None)
    return 'enc:%d:%s:%s' % (
        SECRET_VERSION,
        base64.b64encode(nonce).decode('ascii'),
        base64.b64encode(sealed).decode('ascii'),
    )


def open_secret(stored):
    """Return the base32 secret from its stored (possibly sealed) form."""
    if not stored.startswith('enc:'):
        return stored
    key = _mfa_key()
    if key is None or AESGCM is None:
        raise ValueError('MFA secret is encrypted but MFA_SECRET_KEY is not configured.')
    _, version, nonce_b64, data_b64 = stored.split(':', 3)
    if int(version) != SECRET_VERSION:
        raise ValueError('Unsupported MFA secret version.')
    nonce = base64.b64decode(nonce_b64)
    sealed = base64.b64decode(data_b64)
    return AESGCM(key).decrypt(nonce, sealed, None).decode('ascii')


def mfa_protection_enabled():
    """True when at-rest sealing is active (key configured and cipher present)."""
    return _mfa_key() is not None and AESGCM is not None
