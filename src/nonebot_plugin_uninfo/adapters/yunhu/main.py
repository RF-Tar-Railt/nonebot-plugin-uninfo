from typing import Any

from nonebot.adapters.yunhu import Bot
from nonebot.adapters.yunhu.event import (
    A2UIButtonReportNoticeEvent,
    BotFollowedNoticeEvent,
    BotUnfollowedNoticeEvent,
    ButtonReportNoticeEvent,
    GroupJoinNoticeEvent,
    GroupLeaveNoticeEvent,
    GroupMessageEvent,
    InstructionMessageEvent,
    PrivateMessageEvent,
    ShortcutMenuNoticeEvent,
    TipNoticeEvent,
)
from nonebot.compat import model_dump
from nonebot.exception import ActionFailed

from nonebot_plugin_uninfo.constraint import SupportAdapter, SupportScope
from nonebot_plugin_uninfo.fetch import BasicInfo
from nonebot_plugin_uninfo.fetch import InfoFetcher as BaseInfoFetcher
from nonebot_plugin_uninfo.model import Member, Role, Scene, SceneType, User

ROLES = {
    "owner": ("OWNER", 100),
    "administrator": ("ADMINISTRATOR", 10),
    "admin": ("ADMINISTRATOR", 10),
    "member": ("MEMBER", 1),
    "unknown": ("UNKNOWN", 0),
}


class InfoFetcher(BaseInfoFetcher):
    def extract_user(self, data):
        return User(
            id=data["userId"],
            name=data["nickname"],
            avatar=data["avatarUrl"],
        )

    def extract_scene(self, data):
        if "groupId" in data and data["groupId"]:
            return Scene(
                id=data["groupId"],
                type=SceneType.GROUP,
                name=data["name"],
                avatar=data["groupAvatarUrl"] if "groupAvatarUrl" in data else data["avatarUrl"],
            )
        return Scene(id=data["userId"], type=SceneType.PRIVATE, name=data["nickname"], avatar=data["avatarUrl"])

    def extract_member(self, data: dict[str, Any], user: User | None) -> Member | None:
        roles = []
        if role := data.get("role"):
            roles = [Role(*ROLES.get(role, ROLES["unknown"]), role)]
        return Member(user or self.extract_user(data), nick=data.get("groupNickname") or None, roles=roles)

    async def query_user(self, bot: Bot, user_id: str):
        data = await bot.get_user_info(user_id=user_id)
        if data.data:
            return self.extract_user(model_dump(data.data.user))

    async def query_scene(self, bot: Bot, scene_type: SceneType, scene_id: str, *, parent_scene_id: str | None = None):
        if scene_type == SceneType.PRIVATE:
            if user := await self.query_user(bot, scene_id):
                data = {
                    "userId": user.id,
                    "nickname": user.name,
                    "avatarUrl": user.avatar,
                }
                return self.extract_scene(data)
        elif scene_type == SceneType.GROUP:
            chat = await bot.get_group_info(scene_id)
            if chat.data:
                return self.extract_scene(model_dump(chat.data.group))

    async def query_member(self, bot: Bot, scene_type: SceneType, parent_scene_id: str, user_id: str):
        if scene_type == SceneType.GROUP:
            member = await bot.get_user_info(user_id)
            if member.data:
                return self.extract_member(model_dump(member.data.user), None)

    def query_users(self, bot: Bot):
        raise NotImplementedError

    async def query_scenes(self, bot: Bot, scene_type: SceneType | None = None, *, parent_scene_id: str | None = None):
        if scene_type not in (None, SceneType.GROUP):
            return
        page, count = 1, 0
        while True:
            resp = await bot.get_bot_groups(page=page, size=100)
            if not resp.data or not resp.data.list:
                return
            for group in resp.data.list:
                yield self.extract_scene(model_dump(group))
            count += len(resp.data.list)
            if count >= resp.data.total:
                return
            page += 1

    async def query_members(self, bot: Bot, scene_type: SceneType, parent_scene_id: str):
        if scene_type != SceneType.GROUP:
            return
        page, count = 1, 0
        while True:
            resp = await bot.get_group_members(parent_scene_id, page=page, size=100)
            if not resp.data or not resp.data.list:
                return
            for member in resp.data.list:
                data = model_dump(member)
                data["role"] = data.pop("userLevel", None)
                yield self.extract_member(data, None)
            count += len(resp.data.list)
            if count >= resp.data.total:
                return
            page += 1

    def supply_self(self, bot: Bot) -> BasicInfo:
        return {
            "self_id": bot.self_id,
            "adapter": SupportAdapter.yunhu,
            "scope": SupportScope.yunhu,
        }


fetcher = InfoFetcher(SupportAdapter.yunhu)


@fetcher.supply
async def _(bot: Bot, event: PrivateMessageEvent):
    return {
        "userId": event.event.sender.senderId,
        "nickname": event.event.sender.senderNickname,
        "avatarUrl": event.event.sender.senderAvatarUrl,
    }


@fetcher.supply
async def _(bot: Bot, event: GroupMessageEvent):
    try:
        group = await bot.get_group_info(event.event.chat.chatId)
        if g := group.data:
            group_info = {
                "name": g.group.name,
                "groupAvatarUrl": g.group.avatarUrl,
            }
        else:
            group_info = {}
    except ActionFailed:
        group_info = {}
    return {
        "userId": event.event.sender.senderId,
        "nickname": event.event.sender.senderNickname,
        "avatarUrl": event.event.sender.senderAvatarUrl,
        "role": event.event.sender.senderUserLevel,
        "groupId": event.event.chat.chatId,
        "name": group_info.get("name"),
        "groupAvatarUrl": group_info.get("groupAvatarUrl"),
    }


@fetcher.supply
async def _(bot: Bot, event: InstructionMessageEvent):
    try:
        if event.event.chat.chatType == "group":
            group = await bot.get_group_info(event.event.chat.chatId)
            if g := group.data:
                group_info = {
                    "name": g.group.name,
                    "groupAvatarUrl": g.group.avatarUrl,
                    "groupId": event.event.chat.chatId,
                }
            else:
                group_info = {}
        else:
            group_info = {}
    except ActionFailed:
        group_info = {}
    return {
        "userId": event.event.sender.senderId,
        "nickname": event.event.sender.senderNickname,
        "avatarUrl": event.event.sender.senderAvatarUrl,
        "role": event.event.sender.senderUserLevel if group_info else None,
        "groupId": group_info.get("groupId"),
        "name": group_info.get("name"),
        "groupAvatarUrl": group_info.get("groupAvatarUrl"),
    }


@fetcher.supply
async def _(bot: Bot, event: BotFollowedNoticeEvent | BotUnfollowedNoticeEvent):
    return {
        "userId": event.event.userId,
        "nickname": event.event.nickname,
        "avatarUrl": event.event.avatarUrl,
    }


@fetcher.supply
async def _(bot: Bot, event: GroupJoinNoticeEvent | GroupLeaveNoticeEvent):
    try:
        group = await bot.get_group_info(event.event.chatId)
        if g := group.data:
            group_info = {
                "name": g.group.name,
                "groupAvatarUrl": g.group.avatarUrl,
            }
        else:
            group_info = {}
    except ActionFailed:
        group_info = {}
    return {
        "userId": event.event.userId,
        "nickname": event.event.nickname,
        "avatarUrl": event.event.avatarUrl,
        "groupId": event.event.chatId,
        "name": group_info.get("name"),
        "groupAvatarUrl": group_info.get("groupAvatarUrl"),
    }


@fetcher.supply
async def _(bot: Bot, event: TipNoticeEvent):
    try:
        group = await bot.get_group_info(event.event.chatId)
        if g := group.data:
            group_info = {
                "name": g.group.name,
                "groupAvatarUrl": g.group.avatarUrl,
            }
        else:
            group_info = {}
    except ActionFailed:
        group_info = {}
    return {
        "userId": event.event.userId,
        "nickname": event.event.sender.senderNickname,
        "avatarUrl": event.event.sender.senderAvatarUrl,
        "groupId": event.event.chatId,
        "name": group_info.get("name"),
        "groupAvatarUrl": group_info.get("groupAvatarUrl"),
    }


async def _interaction_info(bot: Bot, user_id: str, chat_type: str, chat_id: str) -> dict[str, Any]:
    """按钮 / 快捷菜单 / A2UI 等交互事件不包含用户资料, 需额外查询"""
    group_info: dict[str, Any] = {}
    if chat_type == "group":
        try:
            group = await bot.get_group_info(chat_id)
            if g := group.data:
                group_info = {
                    "name": g.group.name,
                    "groupAvatarUrl": g.group.avatarUrl,
                    "groupId": chat_id,
                }
        except ActionFailed:
            pass
    user_info: dict[str, Any] = {}
    try:
        user = await bot.get_user_info(user_id)
        if u := user.data:
            user_info = {
                "nickname": u.user.nickname,
                "avatarUrl": u.user.avatarUrl,
            }
    except ActionFailed:
        pass
    return {
        "userId": user_id,
        "nickname": user_info.get("nickname"),
        "avatarUrl": user_info.get("avatarUrl"),
        "groupId": group_info.get("groupId"),
        "name": group_info.get("name"),
        "groupAvatarUrl": group_info.get("groupAvatarUrl"),
    }


@fetcher.supply
async def _(bot: Bot, event: ButtonReportNoticeEvent):
    return await _interaction_info(bot, event.event.userId, event.event.chatType, event.event.chatId)


@fetcher.supply
async def _(bot: Bot, event: ShortcutMenuNoticeEvent | A2UIButtonReportNoticeEvent):
    return await _interaction_info(bot, event.event.userId, event.event.chatType, event.event.chatId)
