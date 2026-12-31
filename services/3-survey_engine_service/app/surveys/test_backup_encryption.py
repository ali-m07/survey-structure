import os
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .management.commands.encrypt_backup import (
    MODE_WEAK, open_backup, seal, weak_open,
)

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:
    AESGCM = None


class EncryptBackupTests(TestCase):
    def setUp(self):
        self.key = "correct horse battery staple"
        self.payload = b"PGDMP" + os.urandom(2048)

    def test_roundtrip_equals_input(self):
        blob = seal(self.key, self.payload)
        self.assertEqual(open_backup(self.key, blob), self.payload)

    def test_wrong_key_fails_integrity_check(self):
        blob = seal(self.key, self.payload)
        with self.assertRaises(CommandError):
            open_backup("wrong key", blob)

    def test_corrupted_file_fails(self):
        blob = bytearray(seal(self.key, self.payload))
        blob[-1] ^= 0xFF
        with self.assertRaises(CommandError):
            open_backup(self.key, bytes(blob))

    def test_weak_fallback_roundtrip_and_mode(self):
        # Exercise the fallback path even when cryptography is installed.
        import hashlib, secrets
        from app.surveys.management.commands.encrypt_backup import (
            MAGIC, VERSION, SALT_BYTES, NONCE_BYTES, derive_key, weak_seal,
        )
        salt = secrets.token_bytes(SALT_BYTES)
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext, tag = weak_seal(derive_key(self.key, salt), nonce, self.payload)
        blob = MAGIC + bytes([VERSION, MODE_WEAK]) + salt + nonce + ciphertext + tag
        self.assertEqual(open_backup(self.key, blob), self.payload)
        with self.assertRaises(CommandError):
            open_backup("wrong key", blob)

    def test_command_requires_allow_weak_without_cryptography(self):
        if AESGCM is not None:
            self.skipTest("cryptography is installed; the weak gate is not reachable")
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.environ.get("BACKUP_ENCRYPTION_KEY")
            os.environ["BACKUP_ENCRYPTION_KEY"] = self.key
            try:
                source = Path(tmp) / "dump.sql"
                source.write_bytes(self.payload)
                with self.assertRaises(CommandError) as ctx:
                    call_command("encrypt_backup", input=str(source))
                self.assertIn("--allow-weak", str(ctx.exception))
                call_command("encrypt_backup", input=str(source), allow_weak=True)
                encrypted = Path(str(source) + ".enc")
                self.assertTrue(encrypted.exists())
                self.assertEqual(open_backup(self.key, encrypted.read_bytes()), self.payload)
                call_command("encrypt_backup", input=str(encrypted), decrypt=True)
                self.assertEqual(Path(str(encrypted) + ".dec").read_bytes(), self.payload)
            finally:
                if previous is None:
                    os.environ.pop("BACKUP_ENCRYPTION_KEY", None)
                else:
                    os.environ["BACKUP_ENCRYPTION_KEY"] = previous
