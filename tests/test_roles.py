from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from nonebot.adapters.discord.api.types import ChannelType
from nonebot.adapters.discord.event import GuildMessageCreateEvent
from nonebot.adapters.qq.event import MessageCreateEvent
from nonebot.compat import type_validate_python

from nonebot_plugin_uninfo.adapters.discord.main import fetcher as discord
from nonebot_plugin_uninfo.adapters.qq.main import fetcher as qq


class TestRoles(IsolatedAsyncioTestCase):
    async def test_qq_custom_role_channel_management(self):
        bot = AsyncMock(self_id="1001")
        bot.get_guild_roles.return_value = SimpleNamespace(roles=[])
        bot.get_guild.return_value = SimpleNamespace(name="Guild", icon=None)
        bot.get_channel.return_value = SimpleNamespace(name="Channel", type=0)

        for permissions, expected in [(5, "MEMBER"), (7, "CHANNEL_ADMINISTRATOR")]:
            with self.subTest(permissions=permissions):
                bot.get_channel_roles_permissions.return_value = SimpleNamespace(permissions=permissions)
                event = type_validate_python(
                    MessageCreateEvent,
                    {
                        "id": "1",
                        "guild_id": "100",
                        "channel_id": str(permissions),
                        "author": {"id": "42", "username": "Alice"},
                        "member": {"roles": ["10001"], "joined_at": "2024-01-01T00:00:00Z"},
                        "content": "hello",
                    },
                )
                session = await qq.fetch(bot, event)
                assert session.member is not None
                assert [role.id for role in session.member.roles] == [expected]

    async def test_discord_owner_is_determined_by_guild_owner_id(self):
        bot = AsyncMock(self_id="1002")
        bot.get_guild.return_value = SimpleNamespace(id=100, owner_id=42, name="Guild", icon=None)
        bot.get_channel.return_value = SimpleNamespace(name="Channel", type=ChannelType.GUILD_TEXT, icon=None)
        bot.get_guild_roles.return_value = [SimpleNamespace(id=123, name="Admin", permissions="40")]

        for user_id, roles in [(42, []), (43, [123])]:
            with self.subTest(user_id=user_id):
                event = type_validate_python(
                    GuildMessageCreateEvent,
                    {
                        "id": "1",
                        "guild_id": "100",
                        "channel_id": "200",
                        "author": {"id": str(user_id), "username": "Alice", "discriminator": "0", "avatar": None},
                        "member": {"roles": roles, "joined_at": "2024-01-01T00:00:00Z", "flags": 0},
                        "content": "hello",
                        "timestamp": "2024-01-01T00:00:00Z",
                        "edited_timestamp": None,
                        "tts": False,
                        "mention_everyone": False,
                        "mentions": [],
                        "mention_roles": [],
                        "attachments": [],
                        "embeds": [],
                        "pinned": False,
                        "type": 0,
                    },
                )
                session = await discord.fetch(bot, event)
                assert session.member is not None
                ids = {role.id for role in session.member.roles}
                if user_id == 42:
                    assert "OWNER" in ids
                else:
                    assert "OWNER" not in ids
                    assert {"ADMINISTRATOR", "123"} <= ids
