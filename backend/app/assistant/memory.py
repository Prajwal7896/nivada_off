"""Short-lived, citizen-scoped conversation context backed by Redis."""

import json
import logging
import time
from collections import OrderedDict
from uuid import UUID

from backend.app.db import redis_client as redis_store

logger = logging.getLogger(__name__)

CONVERSATION_TTL_SECONDS = 1800
MAX_TURNS = 24
MAX_CONTENT_CHARS = 2000
MAX_SUMMARY_CHARS = 1500
MAX_LOCAL_CONVERSATIONS = 1000


class ConversationStore:
    def __init__(self):
        self._local: OrderedDict[str, tuple[float, dict]] = OrderedDict()

    @staticmethod
    def _key(user_id: int, conversation_id: UUID) -> str:
        return f"assistant:v1:citizen:{user_id}:conversation:{conversation_id}"

    @classmethod
    def _clean(cls, value) -> list[dict[str, str]]:
        if not isinstance(value, list):
            return []

        result = []
        for item in value[-MAX_TURNS:]:
            if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                continue
            content = item.get("content")
            if isinstance(content, str) and content.strip():
                result.append({
                    "role": item["role"],
                    "content": content[:MAX_CONTENT_CHARS],
                })
        return result

    @classmethod
    def _clean_summary(cls, value) -> str:
        if not isinstance(value, str):
            return ""
        return value.strip()[:MAX_SUMMARY_CHARS]

    @classmethod
    def _decode(cls, raw) -> dict:
        decoded = json.loads(raw)

        # Backward compatibility: previous Redis format was a list.
        if isinstance(decoded, list):
            return {"summary": "", "turns": cls._clean(decoded)}

        if isinstance(decoded, dict):
            return {
                "summary": cls._clean_summary(decoded.get("summary")),
                "turns": cls._clean(decoded.get("turns")),
            }

        raise ValueError("Invalid assistant conversation structure")

    async def load_context(self, user_id: int, conversation_id: UUID) -> dict:
        key = self._key(user_id, conversation_id)
        redis = redis_store.redis_client

        if redis is not None:
            try:
                raw = await redis.get(key)
                if raw:
                    context = self._decode(raw)
                    self._remember_local(key, context)
                    return context
            except Exception:
                logger.warning("Assistant context read unavailable", exc_info=True)

        return self._load_local_context(key)

    async def load(self, user_id: int, conversation_id: UUID) -> list[dict[str, str]]:
        return (await self.load_context(user_id, conversation_id))["turns"]

    async def save_context(
        self,
        user_id: int,
        conversation_id: UUID,
        summary: str,
        turns: list[dict[str, str]],
    ) -> None:
        key = self._key(user_id, conversation_id)
        context = {
            "summary": self._clean_summary(summary),
            "turns": self._clean(turns),
        }
        encoded = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
        redis = redis_store.redis_client

        if redis is not None:
            try:
                await redis.set(key, encoded, ex=CONVERSATION_TTL_SECONDS)
                self._remember_local(key, context)
                return
            except Exception:
                logger.warning("Assistant context write unavailable", exc_info=True)

        self._remember_local(key, context)

    async def save(
        self,
        user_id: int,
        conversation_id: UUID,
        turns: list[dict[str, str]],
    ) -> None:
        await self.save_context(user_id, conversation_id, "", turns)

    def _remember_local(self, key: str, context: dict) -> None:
        self._local[key] = (
            time.monotonic() + CONVERSATION_TTL_SECONDS,
            {
                "summary": self._clean_summary(context.get("summary")),
                "turns": self._clean(context.get("turns")),
            },
        )
        self._local.move_to_end(key)

        while len(self._local) > MAX_LOCAL_CONVERSATIONS:
            self._local.popitem(last=False)

    def _load_local_context(self, key: str) -> dict:
        cached = self._local.get(key)
        if cached is None:
            return {"summary": "", "turns": []}

        expires_at, context = cached
        if expires_at <= time.monotonic():
            self._local.pop(key, None)
            return {"summary": "", "turns": []}

        self._local.move_to_end(key)

        # Backward compatibility with legacy local entries containing a list.
        if isinstance(context, list):
            context = {"summary": "", "turns": context}

        if not isinstance(context, dict):
            return {"summary": "", "turns": []}

        return {
            "summary": self._clean_summary(context.get("summary")),
            "turns": self._clean(context.get("turns")),
        }

    def _load_local(self, key: str) -> list[dict[str, str]]:
        return self._load_local_context(key)["turns"]


conversation_store = ConversationStore()


