"""Regression for #39: Satori private message-deleted must not poison user cache."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from nonebot_plugin_uninfo.constraint import SupportAdapter
from nonebot_plugin_uninfo.fetch import BasicInfo, InfoFetcher as BaseInfoFetcher
from nonebot_plugin_uninfo.model import Scene, SceneType, User


class _StubSatoriFetcher(BaseInfoFetcher):
    """Mirrors the Satori get_session_id override without importing the adapter."""

    def get_session_id(self, event) -> str:
        base = super().get_session_id(event)
        user = getattr(event, "user", None)
        user_id = getattr(user, "id", None) if user is not None else None
        if user_id is None:
            try:
                user_id = event.get_user_id()
            except Exception:
                return base
        return f"{base}_{user_id}"

    def extract_user(self, data):
        return User(id=data["user_id"], name=data.get("name"), nick=data.get("nickname"))

    def extract_scene(self, data):
        return Scene(id=data["user_id"], type=SceneType.PRIVATE)

    def extract_member(self, data, user: User | None):
        return None

    def supply_self(self, bot) -> BasicInfo:
        return BasicInfo(self_id=bot.self_id, adapter=SupportAdapter.satori, scope="satori")

    async def query_user(self, bot, user_id: str):
        return None

    async def query_scene(self, bot, scene_type: SceneType, scene_id: str, parent_scene_id=None):
        return None

    async def query_member(self, bot, scene_type: SceneType, parent_scene_id: str, user_id: str):
        return None

    async def query_users(self, bot):
        if False:
            yield None

    async def query_scenes(self, bot, scene_type: SceneType | None = None, parent_scene_id=None):
        if False:
            yield None

    async def query_members(self, bot, scene_type: SceneType, parent_scene_id: str):
        if False:
            yield None


class TestSatoriSessionId(TestCase):
    def test_session_id_includes_event_user(self):
        fetcher = _StubSatoriFetcher(SupportAdapter.satori)
        deleted = SimpleNamespace(
            user=SimpleNamespace(id="bot-1", name="Bot"),
            get_session_id=lambda: "private:user-9",
            get_user_id=lambda: "bot-1",
        )
        created = SimpleNamespace(
            user=SimpleNamespace(id="user-9", name="Alice"),
            get_session_id=lambda: "private:user-9",
            get_user_id=lambda: "user-9",
        )
        self.assertEqual(fetcher.get_session_id(deleted), "private:user-9_bot-1")
        self.assertEqual(fetcher.get_session_id(created), "private:user-9_user-9")
        self.assertNotEqual(fetcher.get_session_id(deleted), fetcher.get_session_id(created))


class TestSatoriSessionCache(IsolatedAsyncioTestCase):
    async def test_private_message_deleted_does_not_poison_user_session(self):
        from nonebot_plugin_uninfo import fetch as fetch_mod

        fetcher = _StubSatoriFetcher(SupportAdapter.satori)

        async def endpoint(bot, event):
            user = event.user
            return {
                "self_id": bot.self_id,
                "adapter": "Satori",
                "scope": "satori",
                "user_id": user.id,
                "name": user.name,
                "nickname": getattr(user, "nick", None),
            }

        fetcher.wildcard = endpoint
        bot = AsyncMock(self_id="bot-1")

        deleted = SimpleNamespace(
            user=SimpleNamespace(id="bot-1", name="Bot", nick=None),
            get_session_id=lambda: "private:user-9",
            get_user_id=lambda: "bot-1",
        )
        created = SimpleNamespace(
            user=SimpleNamespace(id="user-9", name="Alice", nick=None),
            get_session_id=lambda: "private:user-9",
            get_user_id=lambda: "user-9",
        )

        with patch.object(fetch_mod.conf, "uninfo_cache", True), patch.object(
            fetch_mod.conf, "uninfo_cache_expire", 60
        ):
            sess_deleted = await fetcher.fetch(bot, deleted)
            self.assertEqual(sess_deleted.user.id, "bot-1")

            sess_created = await fetcher.fetch(bot, created)
            self.assertEqual(sess_created.user.id, "user-9")
            self.assertIsNot(sess_created, sess_deleted)

            sess_created_again = await fetcher.fetch(bot, created)
            self.assertIs(sess_created_again, sess_created)
