"""Encrypt or decrypt a database dump with a key derived from BACKUP_ENCRYPTION_KEY.

Key derivation: PBKDF2-HMAC-SHA256, 200,000 iterations, random 16-byte salt.

Cipher selection is honest about its strength:

- If the ``cryptography`` package is importable, the file is sealed with
  AES-256-GCM (authenticated encryption). This is the certified path; the
  package is an external prerequisite and is NOT currently in requirements.txt.
- Without it, the fallback is a ``hashlib.shake_256`` keystream XOR plus an
  HMAC-SHA256 tag. This is obfuscation, not certified encryption: the keystream
  is not a vetted cipher and must not be treated as encryption at rest. The
  command refuses to run in this mode unless ``--allow-weak`` is passed.

File format: magic ``PSBK`` + 1-byte version + 1-byte mode (1 = AES-GCM,
2 = weak fallback) + 16-byte salt + 16-byte nonce + ciphertext + 32-byte tag.
"""
import argparse
import hashlib
import hmac
import os
import secrets
import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

MAGIC = b'PSBK'
VERSION = 1
MODE_AESGCM = 1
MODE_WEAK = 2
SALT_BYTES = 16
NONCE_BYTES = 16
TAG_BYTES = 32
PBKDF2_ITERATIONS = 200_000

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # pragma: no cover - exercised via _cipher_mode()
    AESGCM = None


def derive_key(secret, salt):
    return hashlib.pbkdf2_hmac('sha256', secret.encode('utf-8'), salt, PBKDF2_ITERATIONS)


def _keystream(key, nonce, length):
    """shake_256 keystream: block i is shake_256(key || nonce || i)."""
    out = bytearray()
    block = 0
    while len(out) < length:
        out.extend(hashlib.shake_256(key + nonce + block.to_bytes(8, 'big')).digest(64))
        block += 1
    return bytes(out[:length])


def weak_seal(key, nonce, plaintext):
    stream = _keystream(key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(key, MAGIC + ciphertext, hashlib.sha256).digest()
    return ciphertext, tag


def weak_open(key, nonce, ciphertext, tag):
    if not hmac.compare_digest(tag, hmac.new(key, MAGIC + ciphertext, hashlib.sha256).digest()):
        raise CommandError('Integrity check failed: wrong key or corrupted file.')
    stream = _keystream(key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream))


def seal(key, plaintext):
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    derived = derive_key(key, salt)
    if AESGCM is not None:
        # AESGCM appends its own 16-byte tag to the ciphertext.
        sealed = AESGCM(derived).encrypt(nonce, plaintext, None)
        return MAGIC + bytes([VERSION, MODE_AESGCM]) + salt + nonce + sealed
    ciphertext, tag = weak_seal(derived, nonce, plaintext)
    return MAGIC + bytes([VERSION, MODE_WEAK]) + salt + nonce + ciphertext + tag


def open_backup(key, blob):
    if blob[:4] != MAGIC:
        raise CommandError('Not a Porsnama encrypted backup.')
    version, mode = blob[4], blob[5]
    if version != VERSION:
        raise CommandError(f'Unsupported backup format version {version}.')
    salt = blob[6:6 + SALT_BYTES]
    nonce = blob[6 + SALT_BYTES:6 + SALT_BYTES + NONCE_BYTES]
    body = blob[6 + SALT_BYTES + NONCE_BYTES:]
    derived = derive_key(key, salt)
    if mode == MODE_AESGCM:
        if AESGCM is None:
            raise CommandError('This backup needs the cryptography package to decrypt.')
        try:
            return AESGCM(derived).decrypt(nonce, body, None)
        except Exception:
            raise CommandError('Decryption failed: wrong key or corrupted file.')
    if mode == MODE_WEAK:
        ciphertext, tag = body[:-TAG_BYTES], body[-TAG_BYTES:]
        return weak_open(derived, nonce, ciphertext, tag)
    raise CommandError(f'Unknown backup mode {mode}.')


class Command(BaseCommand):
    help = ('Encrypt or decrypt a backup file with a key derived from the '
            'BACKUP_ENCRYPTION_KEY environment secret.')

    def add_arguments(self, parser):
        parser.add_argument('--input', required=True, help='Input file path')
        parser.add_argument('--output', help='Output file path (default: <input>.enc / <input>.dec)')
        parser.add_argument('--decrypt', action='store_true', help='Decrypt instead of encrypt')
        parser.add_argument('--allow-weak', action='store_true',
                            help='Permit the non-certified shake_256 fallback when cryptography is missing')

    def handle(self, *args, **options):
        secret = os.environ.get('BACKUP_ENCRYPTION_KEY')
        if not secret:
            raise CommandError('Set the BACKUP_ENCRYPTION_KEY environment secret.')
        source = Path(options['input'])
        if not source.is_file():
            raise CommandError(f'Input file not found: {source}')
        blob = source.read_bytes()
        if options['decrypt']:
            result = open_backup(secret, blob)
            target = Path(options['output'] or str(source) + '.dec')
        else:
            if AESGCM is None and not options['allow_weak']:
                raise CommandError(
                    'The cryptography package is not installed, so only the '
                    'shake_256 fallback (obfuscation, not certified encryption) '
                    'is available. Install cryptography for AES-256-GCM, or pass '
                    '--allow-weak to accept the weak fallback explicitly.'
                )
            result = seal(secret, blob)
            target = Path(options['output'] or str(source) + '.enc')
        target.write_bytes(result)
        mode = 'AES-256-GCM' if AESGCM is not None else 'shake_256 fallback (weak)'
        self.stdout.write(f'{"Decrypted" if options["decrypt"] else "Encrypted"} {source} -> {target} ({mode}).')
