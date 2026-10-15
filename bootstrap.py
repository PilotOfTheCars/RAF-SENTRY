"""RAF SENTRY process bootstrap.

Restore the durable SQLite snapshot before bot.py imports any module-level
SQLite stores. This avoids relying on Python's optional sitecustomize hook.
"""
import runpy

from sentry.persistence import persistence

persistence.restore_if_needed()
print(
    f"SENTRY persistence bootstrap: mode={persistence.mode} "
    f"restored={persistence.restore_count > 0} "
    f"remote_reachable={persistence.remote_reachable}",
    flush=True,
)

runpy.run_path("/app/bot.py", run_name="__main__")
