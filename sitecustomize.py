"""Early process hook: restore SENTRY's durable SQLite snapshot before imports open it."""
from sentry.persistence import persistence

# Python imports sitecustomize during interpreter startup. On ephemeral hosts this
# happens before bot.py constructs any SQLite-backed stores.
persistence.restore_if_needed()
