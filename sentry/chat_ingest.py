"""Early GeoFS /update chat capture hook for the bot-only simulation archive."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

from sentry.chat_store import chat_archive
from sentry.headless_probe import headless_probe

# A single worker preserves GeoFS message order and prevents false collection-gap
# detection if several /update responses arrive while a database write is slow.
_CHAT_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sentry-chat")


def install_chat_hook():
    if getattr(headless_probe, "_sentry_chat_hooked", False):
        return
    original_consume = headless_probe._consume

    def consume_with_chat(data, source):
        if source == "update" and chat_archive.enabled and isinstance(data, dict):
            messages = data.get("chatMessages")
            if isinstance(messages, list) and messages:
                snapshot = {
                    "chatMessages": [dict(item) for item in messages if isinstance(item, dict)],
                    "lastMsgId": data.get("lastMsgId"),
                    "serverTime": data.get("serverTime"),
                }
                try:
                    loop = asyncio.get_running_loop()
                    loop.run_in_executor(_CHAT_EXECUTOR, chat_archive.ingest_response, snapshot)
                except RuntimeError:
                    chat_archive.ingest_response(snapshot)
        return original_consume(data, source)

    headless_probe._consume = consume_with_chat
    headless_probe._sentry_chat_hooked = True
