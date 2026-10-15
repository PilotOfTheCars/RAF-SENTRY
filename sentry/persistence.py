"""Durable SQLite snapshots for ephemeral hosts.

RAF SENTRY continues to use SQLite locally for its existing stores, but the
database can be mirrored to durable remote storage. The preferred free path is
DATABASE_URL (for example Neon Postgres): one gzip-compressed SQLite snapshot
is stored in a private BYTEA row and overwritten on each backup.

S3-compatible snapshots remain supported for backwards compatibility.
"""
import asyncio
import gzip
import hashlib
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
        self.database_url = os.getenv("DATABASE_URL", "").strip()
        self.snapshot_key = os.getenv("SENTRY_DB_SNAPSHOT_KEY", "primary").strip() or "primary"

        self.endpoint = os.getenv("SENTRY_S3_ENDPOINT", "").strip()
        self.bucket = os.getenv("SENTRY_S3_BUCKET", "").strip()
        self.object_key = os.getenv("SENTRY_S3_OBJECT_KEY", "raf-sentry/sentry.sqlite3").strip()
        self.access_key = os.getenv("SENTRY_S3_ACCESS_KEY_ID", "").strip()
        self.secret_key = os.getenv("SENTRY_S3_SECRET_ACCESS_KEY", "").strip()
        self.region = os.getenv("SENTRY_S3_REGION", "auto").strip() or "auto"

        self.interval = max(120, int(os.getenv("SENTRY_DB_BACKUP_SECONDS", "300")))
        self.max_snapshot_bytes = max(
            8 * 1024 * 1024,
            int(os.getenv("SENTRY_NEON_MAX_SNAPSHOT_MB", "256")) * 1024 * 1024,
        )

        self._task = None
        self.last_backup_unix = None
        self.last_restore_unix = None
        self.last_check_unix = None
        self.last_error = None
        self.backup_count = 0
        self.restore_count = 0
        self.remote_reachable = False
        self.last_snapshot_size_bytes = None
        self.last_snapshot_stored_bytes = None

    @property
    def postgres_configured(self):
        return bool(self.database_url)

    @property
    def s3_configured(self):
        return all((self.endpoint, self.bucket, self.access_key, self.secret_key, self.object_key))

    @property
    def remote_configured(self):
        return self.postgres_configured or self.s3_configured

    @property
    def local_persistent_path(self):
        p = str(self.db_path)
        return self.db_path.is_absolute() and p not in {"/app/sentry.sqlite3", "/tmp/sentry.sqlite3"}

    @property
    def configured(self):
        return self.local_persistent_path or self.remote_configured

    @property
    def mode(self):
        if self.postgres_configured:
            return "postgres_snapshot"
        if self.s3_configured:
            return "s3_snapshot"
        if self.local_persistent_path:
            return "persistent_path"
        return "ephemeral"

    def _set_error(self, prefix, exc):
        self.last_error = f"{prefix}:{type(exc).__name__}"
        self.remote_reachable = False
        self.last_check_unix = int(time.time())

    def _pg_connect(self):
        import psycopg

        return psycopg.connect(
            self.database_url,
            connect_timeout=12,
            autocommit=True,
            application_name="raf-sentry-persistence",
        )

    @staticmethod
    def _ensure_pg_table(conn):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sentry_sqlite_snapshots (
                snapshot_key TEXT PRIMARY KEY,
                payload BYTEA NOT NULL,
                compression TEXT NOT NULL DEFAULT 'gzip',
                sha256 TEXT NOT NULL,
                size_bytes BIGINT NOT NULL,
                stored_bytes BIGINT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )

    def _restore_from_postgres(self):
        try:
            with self._pg_connect() as conn:
                self._ensure_pg_table(conn)
                row = conn.execute(
                    """
                    SELECT payload, compression, sha256, size_bytes, stored_bytes,
                           EXTRACT(EPOCH FROM updated_at)::bigint
                    FROM sentry_sqlite_snapshots
                    WHERE snapshot_key = %s
                    """,
                    (self.snapshot_key,),
                ).fetchone()

            self.remote_reachable = True
            self.last_check_unix = int(time.time())
            self.last_error = None

            if not row:
                log.info("Neon/Postgres persistence is reachable; no prior SENTRY snapshot exists yet")
                return False

            stored = bytes(row[0])
            compression = row[1]
            expected_hash = row[2]
            expected_size = int(row[3])

            if compression != "gzip":
                raise RuntimeError("unsupported snapshot compression")
            raw = gzip.decompress(stored)
            if len(raw) != expected_size:
                raise RuntimeError("snapshot size mismatch")
            if hashlib.sha256(raw).hexdigest() != expected_hash:
                raise RuntimeError("snapshot checksum mismatch")
            if len(raw) > self.max_snapshot_bytes:
                raise RuntimeError("snapshot exceeds configured safety limit")

            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.db_path.with_suffix(self.db_path.suffix + ".restore")
            tmp.write_bytes(raw)
            try:
                db = sqlite3.connect(str(tmp))
                integrity = db.execute("PRAGMA integrity_check").fetchone()
                db.close()
                if not integrity or integrity[0] != "ok":
                    raise RuntimeError("remote SQLite snapshot failed integrity_check")
                tmp.replace(self.db_path)
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass

            self.last_restore_unix = int(time.time())
            self.restore_count += 1
            self.last_snapshot_size_bytes = len(raw)
            self.last_snapshot_stored_bytes = len(stored)
            log.info(
                "Restored SENTRY SQLite snapshot from Postgres (%s bytes, stored %s bytes)",
                len(raw),
                len(stored),
            )
            return True
        except Exception as exc:
            self._set_error("postgres_restore", exc)
            log.warning("No Postgres snapshot restored (%s)", self.last_error)
            return False

    def _s3_client(self):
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

    def _restore_from_s3(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.db_path.with_suffix(self.db_path.suffix + ".restore")
        try:
            self._s3_client().download_file(self.bucket, self.object_key, str(tmp))
            db = sqlite3.connect(str(tmp))
            row = db.execute("PRAGMA integrity_check").fetchone()
            db.close()
            if not row or row[0] != "ok":
                raise RuntimeError("remote SQLite snapshot failed integrity_check")
            tmp.replace(self.db_path)
            self.last_restore_unix = int(time.time())
            self.restore_count += 1
            self.remote_reachable = True
            self.last_check_unix = int(time.time())
            self.last_error = None
            log.info("Restored durable SENTRY database snapshot from S3-compatible storage")
            return True
        except Exception as exc:
            self._set_error("s3_restore", exc)
            log.warning("No S3 snapshot restored (%s)", self.last_error)
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            return False

    def restore_if_needed(self):
        """Restore only when the local DB is absent/empty, preventing stale overwrite."""
        if not self.remote_configured:
            return False
        if self.db_path.exists() and self.db_path.stat().st_size > 4096:
            return False

        if self.postgres_configured and self._restore_from_postgres():
            return True
        if self.s3_configured and self._restore_from_s3():
            return True
        return False

    def _make_sqlite_snapshot(self):
        if not self.db_path.exists():
            return None, None
        tmp_name = None
        try:
            with tempfile.NamedTemporaryFile(prefix="sentry-backup-", suffix=".sqlite3", delete=False) as tmp:
                tmp_name = tmp.name
            source = sqlite3.connect(str(self.db_path), timeout=15)
            destination = sqlite3.connect(tmp_name)
            try:
                source.backup(destination)
            finally:
                destination.close()
                source.close()

            raw = Path(tmp_name).read_bytes()
            if len(raw) > self.max_snapshot_bytes:
                raise RuntimeError("snapshot exceeds configured safety limit")
            return raw, tmp_name
        except Exception:
            if tmp_name:
                try:
                    Path(tmp_name).unlink(missing_ok=True)
                except Exception:
                    pass
            raise

    def _backup_to_postgres(self, raw):
        compressed = gzip.compress(raw, compresslevel=6)
        digest = hashlib.sha256(raw).hexdigest()
        with self._pg_connect() as conn:
            self._ensure_pg_table(conn)
            conn.execute(
                """
                INSERT INTO sentry_sqlite_snapshots(
                    snapshot_key, payload, compression, sha256, size_bytes, stored_bytes, updated_at
                )
                VALUES(%s, %s, 'gzip', %s, %s, %s, NOW())
                ON CONFLICT(snapshot_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    compression = EXCLUDED.compression,
                    sha256 = EXCLUDED.sha256,
                    size_bytes = EXCLUDED.size_bytes,
                    stored_bytes = EXCLUDED.stored_bytes,
                    updated_at = NOW()
                """,
                (
                    self.snapshot_key,
                    compressed,
                    digest,
                    len(raw),
                    len(compressed),
                ),
            )
        self.last_snapshot_size_bytes = len(raw)
        self.last_snapshot_stored_bytes = len(compressed)

    def _backup_to_s3(self, tmp_name):
        self._s3_client().upload_file(
            tmp_name,
            self.bucket,
            self.object_key,
            ExtraArgs={"ContentType": "application/vnd.sqlite3"},
        )

    def backup_now(self):
        if not self.remote_configured or not self.db_path.exists():
            return False

        tmp_name = None
        try:
            raw, tmp_name = self._make_sqlite_snapshot()
            if raw is None:
                return False

            if self.postgres_configured:
                self._backup_to_postgres(raw)
            elif self.s3_configured:
                self._backup_to_s3(tmp_name)

            self.last_backup_unix = int(time.time())
            self.backup_count += 1
            self.remote_reachable = True
            self.last_check_unix = self.last_backup_unix
            self.last_error = None
            log.info(
                "Durable SENTRY database snapshot saved via %s (%s bytes)",
                self.mode,
                len(raw),
            )
            return True
        except Exception as exc:
            self._set_error("backup", exc)
            log.exception("Durable database backup failed (%s)", self.last_error)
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
        if not self.remote_configured or self._task is not None:
            return

        # Do not wait five minutes for the first durable copy. This also proves
        # DATABASE_URL/S3 credentials actually work before health is inspected.
        await asyncio.to_thread(self.backup_now)
        self._task = asyncio.create_task(self._loop(), name="sentry-db-backup")
        log.info("Durable SQLite replication enabled every %ss via %s", self.interval, self.mode)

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
        healthy = (
            True
            if self.local_persistent_path and not self.remote_configured
            else (self.remote_configured and self.remote_reachable and self.last_error is None)
        )
        return {
            "configured": self.configured,
            "mode": self.mode,
            "remote_snapshot_configured": self.remote_configured,
            "postgres_snapshot_configured": self.postgres_configured,
            "s3_snapshot_configured": self.s3_configured,
            "remote_reachable": self.remote_reachable,
            "backup_interval_seconds": self.interval if self.remote_configured else None,
            "last_backup_unix": self.last_backup_unix,
            "last_restore_unix": self.last_restore_unix,
            "last_check_unix": self.last_check_unix,
            "backup_count": self.backup_count,
            "restore_count": self.restore_count,
            "last_snapshot_size_bytes": self.last_snapshot_size_bytes,
            "last_snapshot_stored_bytes": self.last_snapshot_stored_bytes,
            "healthy": healthy,
            "last_error": self.last_error,
        }


persistence = PersistenceManager()
