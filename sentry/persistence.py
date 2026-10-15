"""Durable SQLite snapshots for ephemeral hosts.

RAF SENTRY keeps its existing SQLite code but can replicate a consistent
snapshot to any private S3-compatible object store (Cloudflare R2, Backblaze
B2, AWS S3, etc.). Secrets are read only from environment variables and never
returned by status endpoints.
"""
import asyncio
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import time

log = logging.getLogger("raf-sentry.persistence")


class PersistenceManager:
    def __init__(self):
        self.db_path = Path(os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3"))
        self.endpoint = os.getenv("SENTRY_S3_ENDPOINT", "").strip()
        self.bucket = os.getenv("SENTRY_S3_BUCKET", "").strip()
        self.object_key = os.getenv("SENTRY_S3_OBJECT_KEY", "raf-sentry/sentry.sqlite3").strip()
        self.access_key = os.getenv("SENTRY_S3_ACCESS_KEY_ID", "").strip()
        self.secret_key = os.getenv("SENTRY_S3_SECRET_ACCESS_KEY", "").strip()
        self.region = os.getenv("SENTRY_S3_REGION", "auto").strip() or "auto"
        self.interval = max(120, int(os.getenv("SENTRY_DB_BACKUP_SECONDS", "300")))
        self._task = None
        self.last_backup_unix = None
        self.last_restore_unix = None
        self.last_error = None
        self.backup_count = 0
        self.restore_count = 0

    @property
    def remote_configured(self):
        return all((self.endpoint, self.bucket, self.access_key, self.secret_key, self.object_key))

    @property
    def local_persistent_path(self):
        p = str(self.db_path)
        return self.db_path.is_absolute() and p not in {"/app/sentry.sqlite3", "/tmp/sentry.sqlite3"}

    @property
    def configured(self):
        return self.local_persistent_path or self.remote_configured

    def _client(self):
        import boto3
        from botocore.config import Config
        return boto3.client(
            "s3",
            endpoint_url=self.endpoint,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region,
            config=Config(signature_version="s3v4", retries={"max_attempts": 4, "mode": "standard"}),
        )

    def restore_if_needed(self):
        """Restore only when the local DB is absent/empty, preventing stale overwrite."""
        if not self.remote_configured:
            return False
        if self.db_path.exists() and self.db_path.stat().st_size > 4096:
            return False
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.db_path.with_suffix(self.db_path.suffix + ".restore")
        try:
            self._client().download_file(self.bucket, self.object_key, str(tmp))
            # Validate before replacing the live path.
            db = sqlite3.connect(str(tmp))
            row = db.execute("PRAGMA integrity_check").fetchone()
            db.close()
            if not row or row[0] != "ok":
                raise RuntimeError("remote SQLite snapshot failed integrity_check")
            tmp.replace(self.db_path)
            self.last_restore_unix = int(time.time())
            self.restore_count += 1
            self.last_error = None
            log.info("Restored durable SENTRY database snapshot from object storage")
            return True
        except Exception as exc:
            self.last_error = f"restore: {type(exc).__name__}: {exc}"[:240]
            log.warning("No durable database restored: %s", self.last_error)
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            return False

    def backup_now(self):
        if not self.remote_configured or not self.db_path.exists():
            return False
        tmp_name = None
        try:
            with tempfile.NamedTemporaryFile(prefix="sentry-backup-", suffix=".sqlite3", delete=False) as tmp:
                tmp_name = tmp.name
            source = sqlite3.connect(str(self.db_path), timeout=15)
            destination = sqlite3.connect(tmp_name)
            source.backup(destination)
            destination.close()
            source.close()
            self._client().upload_file(
                tmp_name,
                self.bucket,
                self.object_key,
                ExtraArgs={"ContentType": "application/vnd.sqlite3"},
            )
            self.last_backup_unix = int(time.time())
            self.backup_count += 1
            self.last_error = None
            return True
        except Exception as exc:
            self.last_error = f"backup: {type(exc).__name__}: {exc}"[:240]
            log.exception("Durable database backup failed")
            return False
        finally:
            if tmp_name:
                try:
                    Path(tmp_name).unlink(missing_ok=True)
                except Exception:
                    pass

    async def _loop(self):
        while True:
            await asyncio.sleep(self.interval)
            await asyncio.to_thread(self.backup_now)

    async def start(self):
        if self.remote_configured and self._task is None:
            self._task = asyncio.create_task(self._loop(), name="sentry-db-backup")
            log.info("Durable SQLite replication enabled every %ss", self.interval)

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.remote_configured:
            await asyncio.to_thread(self.backup_now)

    def status(self):
        return {
            "configured": self.configured,
            "mode": "persistent_path" if self.local_persistent_path else ("s3_snapshot" if self.remote_configured else "ephemeral"),
            "remote_snapshot_configured": self.remote_configured,
            "backup_interval_seconds": self.interval if self.remote_configured else None,
            "last_backup_unix": self.last_backup_unix,
            "last_restore_unix": self.last_restore_unix,
            "backup_count": self.backup_count,
            "restore_count": self.restore_count,
            "healthy": self.configured and self.last_error is None,
            "last_error": self.last_error,
        }


persistence = PersistenceManager()
