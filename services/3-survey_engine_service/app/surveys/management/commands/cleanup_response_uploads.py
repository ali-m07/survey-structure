"""Remove expired or abandoned attachments, including stale scanner files."""
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from app.surveys.services import uploads
from app.surveys.upload_models import ResponseUpload


class Command(BaseCommand):
    help = "Delete expired or abandoned survey files and orphan objects older than one hour."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            root = uploads.private_root()
        except uploads.UploadUnavailable as exc:
            raise CommandError("Private storage must be available for cleanup.") from exc
        now = timezone.now()
        dry_run = options["dry_run"]
        removed = 0
        orphans = 0
        for key in uploads.expired(now).values_list("pk", flat=True).iterator():
            with transaction.atomic():
                item = ResponseUpload.objects.select_for_update().filter(pk=key).first()
                if item and uploads.expired(now).filter(pk=key).exists():
                    removed += 1
                    if not dry_run:
                        item.delete()
        for path in root.iterdir():
            if not re.fullmatch(r"[a-f0-9]{32}\.blob|pending-[a-zA-Z0-9_\-]{8}", path.name):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            try:
                if path.stat().st_mtime > now.timestamp() - 3600:
                    continue
                if path.suffix == ".blob" and ResponseUpload.objects.filter(pk=path.stem).exists():
                    continue
                orphans += 1
                if not dry_run:
                    path.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
        self.stdout.write(f"dry_run={dry_run} records={removed} orphan_objects={orphans}")
