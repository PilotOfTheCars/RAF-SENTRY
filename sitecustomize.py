"""Early process hook: restore SENTRY's durable SQLite snapshot before imports open it."""
from sentry.persistence import persistence

# Python imports sitecustomize during interpreter startup. On ephemeral hosts this
# happens before bot.py constructs any SQLite-backed stores.
restored = persistence.restore_if_needed()
if persistence.remote_configured:
    # Deliberately contains no URL, credentials, bucket names, or database secrets.
    print(
        f"SENTRY persistence bootstrap: mode={persistence.mode} "
        f"restored={restored} remote_reachable={persistence.remote_reachable}",
        flush=True,
    )
