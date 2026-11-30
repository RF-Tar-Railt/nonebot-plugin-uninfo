from collections.abc import AsyncGenerator
from datetime import timedelta
from urllib.parse import quote

from nonebot.adapters.matrix.api.model import RawMatrixEvent
from nonebot.adapters.matrix.bot import Bot
from nonebot.adapters.matrix.event import (
    CryptoEvent,
    EncryptedRoomEvent,
    Event,
    InviteEvent,
    LeaveEvent,
    ReactionEvent,
    ReceiptEvent,
    RedactionEvent,
    RoomMemberEvent,
    RoomMessageEvent,
    SyncMetaEvent,
    TypingEvent,
    UnknownRoomEvent,
)

from nonebot_plugin_uninfo.constraint import SupportAdapter, SupportScope
from nonebot_plugin_uninfo.fetch import BasicInfo
from nonebot_plugin_uninfo.fetch import InfoFetcher as BaseInfoFetcher
from nonebot_plugin_uninfo.model import Member, MuteInfo, Role, Scene, SceneType, User


class InfoFetcher(BaseInfoFetcher):
    def get_session_id(self, event: Event) -> str:
        if event.event_id:
            return str(event.event_id)
        raise ValueError("Matrix events without an event ID cannot be cached")

    def extract_user(self, data: dict) -> User:
        return User(
            id=data["user_id"],
            name=data.get("name"),
            avatar=data.get("avatar"),
        )

    def extract_scene(self, data: dict) -> Scene:
        if "room_id" in data:
            scene_type = SceneType.PRIVATE if data.get("is_direct") else SceneType.GROUP
            return Scene(
                id=data["room_id"],
                name=data.get("room_name"),
                type=scene_type,
                avatar=data.get("room_avatar"),
            )
        return Scene(
            id=data["user_id"],
            type=SceneType.PRIVATE,
        )

    def extract_member(self, data: dict, user: User | None) -> Member | None:
        if "room_id" in data and not data.get("is_direct"):
            if user:
                return Member(
                    user,
                    nick=data.get("nick"),
                    roles=data.get("roles", []),
                    mute=data.get("mute"),
                )
            return Member(
                User(
                    id=data["user_id"],
                    name=data.get("name"),
                    avatar=data.get("avatar"),
                ),
                nick=data.get("nick"),
                roles=data.get("roles", []),
                mute=data.get("mute"),
            )
        return None

    def supply_self(self, bot: Bot) -> BasicInfo:
        return {
            "self_id": str(bot.self_id),
            "adapter": SupportAdapter.matrix,
            "scope": SupportScope.matrix,
        }

    async def query_user(self, bot: Bot, user_id: str):
        for room_id, membership in bot._rooms.items():
            if membership != "join":
                continue
            members = await bot.get_room_members(room_id=room_id, membership="join")
            for event in members.chunk:
                if str(event.state_key or "") == user_id:
                    member = _member_from_state(event, bot)
                    if member:
                        return member.user
        return User(id=user_id)

    async def query_scene(
        self,
        bot: Bot,
        scene_type: SceneType,
        scene_id: str,
        *,
        parent_scene_id: str | None = None,
    ):
        if scene_type not in (SceneType.PRIVATE, SceneType.GROUP) or parent_scene_id is not None:
            return None
        if bot._rooms.get(scene_id) != "join":
            return None
        is_direct = scene_id in bot.direct_rooms
        if is_direct != (scene_type == SceneType.PRIVATE):
            return None
        return await _query_room_scene(bot, scene_id, is_direct)

    async def query_member(
        self,
        bot: Bot,
        scene_type: SceneType,
        parent_scene_id: str,
        user_id: str,
    ):
        if scene_type != SceneType.GROUP:
            return None
        if bot._rooms.get(parent_scene_id) != "join" or parent_scene_id in bot.direct_rooms:
            return None
        members = await bot.get_room_members(room_id=parent_scene_id, membership="join")
        for event in members.chunk:
            if str(event.state_key or "") == user_id:
                member = _member_from_state(event, bot)
                if member:
                    state = await bot.get_room_state(room_id=parent_scene_id)
                    member_info = _permission_data(user_id, *_room_permissions(state.events))
                    member.roles = member_info["roles"]
                    member.mute = member_info["mute"]
                return member
        return None

    async def query_users(self, bot: Bot) -> AsyncGenerator[User, None]:
        seen: set[str] = set()
        for room_id, membership in bot._rooms.items():
            if membership != "join":
                continue
            members = await bot.get_room_members(room_id=room_id, membership="join")
            for event in members.chunk:
                member = _member_from_state(event, bot)
                if member and member.id not in seen:
                    seen.add(member.id)
                    yield member.user

    async def query_scenes(
        self,
        bot: Bot,
        scene_type: SceneType | None = None,
        *,
        parent_scene_id: str | None = None,
    ):
        if parent_scene_id is not None:
            return
        if scene_type in (None, SceneType.PRIVATE):
            for room_id in bot.direct_rooms:
                if bot._rooms.get(room_id) == "join":
                    yield await _query_room_scene(bot, room_id, True)
            if scene_type == SceneType.PRIVATE:
                return

        if scene_type in (None, SceneType.GROUP):
            for room_id, membership in bot._rooms.items():
                if membership == "join" and room_id not in bot.direct_rooms:
                    yield await _query_room_scene(bot, room_id, False)

    async def query_members(
        self, bot: Bot, scene_type: SceneType, parent_scene_id: str
    ) -> AsyncGenerator[Member, None]:
        if (
            scene_type != SceneType.GROUP
            or bot._rooms.get(parent_scene_id) != "join"
            or parent_scene_id in bot.direct_rooms
        ):
            return
        members = await bot.get_room_members(room_id=parent_scene_id, membership="join")
        state = await bot.get_room_state(room_id=parent_scene_id)
        room_permissions = _room_permissions(state.events)
        for event in members.chunk:
            member = _member_from_state(event, bot)
            if member:
                member_info = _permission_data(member.id, *room_permissions)
                member.roles = member_info["roles"]
                member.mute = member_info["mute"]
                yield member


fetcher = InfoFetcher(SupportAdapter.matrix)


def _room_permissions(events: list[RawMatrixEvent]) -> tuple[dict, int, set[str]]:
    state = {event.type: event for event in events if event.state_key == ""}
    power_event = state.get("m.room.power_levels")
    power = power_event.content if power_event else {}
    create = state.get("m.room.create")
    creators: set[str] = set()
    if create:
        version = create.content.get("room_version", "1")
        if version.isdecimal() and int(version) >= 12:
            creators = {str(create.sender), *create.content.get("additional_creators", [])}
        elif power_event is None and create.sender:
            # Before v12, only a missing power-level event grants the creator level 100.
            power = {"users": {str(create.sender): 100}}
    event_type = "m.room.encrypted" if "m.room.encryption" in state else "m.room.message"
    required = int(power.get("events", {}).get(event_type, power.get("events_default", 0)))
    return power, required, creators


def _permission_data(user_id: str, power: dict, required: int, creators: set[str]) -> dict:
    if user_id in creators:
        # Uninfo requires an integer; this is a display/sorting sentinel, not a permission limit.
        role = Role("OWNER", 2**53 - 1, "Creator")
        muted = False
    else:
        level = int(power.get("users", {}).get(user_id, power.get("users_default", 0)))
        if level >= 100:
            role = Role("ADMINISTRATOR", level, "Administrator")
        elif level >= 50:
            role = Role("MODERATOR", level, "Moderator")
        else:
            role = Role("MEMBER", level, "User")
        muted = level < required
    # Matrix has no mute expiry; one year is a placeholder, not a server-provided duration.
    return {"roles": [role], "mute": MuteInfo(muted=muted, duration=timedelta(days=365))}


async def _base_data(event: Event, bot: Bot) -> dict:
    is_direct = event.room_id is not None and str(event.room_id) in bot.direct_rooms
    data = {
        "user_id": str(event.sender or ""),
        "is_direct": is_direct,
    }
    if event.room_id:
        data["room_id"] = str(event.room_id)
    if isinstance(event, (RoomMemberEvent, InviteEvent, LeaveEvent)) and event.state_key:
        data["user_id"] = event.state_key
        if event.sender and str(event.sender) != event.state_key:
            data["operator"] = {**data, "user_id": str(event.sender)}
    if not event.room_id or bot._rooms.get(str(event.room_id)) != "join":
        return data
    if not data["user_id"]:
        return data
    state = await bot.get_room_state(room_id=str(event.room_id))
    room_state = {raw.type: raw for raw in state.events if raw.state_key == ""}
    member_events = {raw.state_key: raw for raw in state.events if raw.type == "m.room.member" and raw.state_key}
    room_name = room_state.get("m.room.name")
    members = [
        member
        for user_id, member in member_events.items()
        if member.content.get("membership") == "join" and user_id != str(bot.self_id)
    ]
    if is_direct:
        if members:
            data["room_name"] = members[0].content.get("displayname")
    elif room_name:
        data["room_name"] = room_name.content.get("name")

    member_event = member_events.get(data["user_id"])
    if isinstance(event, RoomMemberEvent) and event.state_key == data["user_id"]:
        displayname = event.content.get("displayname")
        avatar_url = event.content.get("avatar_url")
    elif member_event:
        displayname = member_event.content.get("displayname")
        avatar_url = member_event.content.get("avatar_url")
    else:
        displayname = avatar_url = None
    if displayname:
        data["name"] = displayname
        data["nick"] = displayname
    if avatar_url:
        data["avatar"] = _get_avatar_direct_link(str(avatar_url), bot)

    if not is_direct:
        room_permissions = _room_permissions(state.events)
        data.update(_permission_data(data["user_id"], *room_permissions))
        if "operator" in data:
            data["operator"].update(_permission_data(data["operator"]["user_id"], *room_permissions))
    return data


def _get_avatar_direct_link(avatar_mxc: str, bot: Bot) -> str | None:
    """Convert an MXC avatar URI to a directly usable thumbnail URL."""
    if avatar_mxc.startswith(("https://", "http://")):
        return avatar_mxc
    if not avatar_mxc.startswith("mxc://"):
        return None
    try:
        server_name, media_id = avatar_mxc[6:].split("/", 1)
    except ValueError:
        return None
    if not server_name or not media_id:
        return None
    # The active bot's homeserver serves the thumbnail; the MXC authority and
    # media ID identify the media item.
    path = f"/thumbnail/{quote(server_name, safe='')}/{quote(media_id, safe='')}?width=500&height=500"
    return str(bot.adapter.media_url(bot.bot_info, path))


def _member_from_state(event: Event | RawMatrixEvent, bot: Bot) -> Member | None:
    if event.type != "m.room.member" or event.content.get("membership") != "join" or not event.state_key:
        return None
    displayname = event.content.get("displayname")
    avatar_url = event.content.get("avatar_url")
    return Member(
        User(
            id=event.state_key,
            name=displayname,
            avatar=(_get_avatar_direct_link(str(avatar_url), bot) if avatar_url else None),
        ),
        nick=displayname,
    )


async def _query_room_scene(bot: Bot, room_id: str, is_direct: bool) -> Scene:
    state = await bot.get_room_state(room_id=room_id)
    name = avatar = None
    members = []
    for event in state.events:
        if event.type == "m.room.name":
            name = event.content.get("name")
        elif event.type == "m.room.avatar" and event.content.get("url"):
            avatar = _get_avatar_direct_link(str(event.content["url"]), bot)
        elif event.type == "m.room.member" and event.content.get("membership") == "join":
            if event.state_key and event.state_key != str(bot.self_id):
                members.append(event)
    if is_direct and members:
        name = members[0].content.get("displayname")
    return Scene(
        id=room_id,
        name=name,
        type=SceneType.PRIVATE if is_direct else SceneType.GROUP,
        avatar=avatar,
    )


@fetcher.supply
async def _(bot: Bot, event: RoomMessageEvent | EncryptedRoomEvent):
    return await _base_data(event, bot)


@fetcher.supply
async def _(bot: Bot, event: RoomMemberEvent):
    base = await _base_data(event, bot)
    displayname = event.content.get("displayname")
    avatar_url = event.content.get("avatar_url")
    if displayname:
        base["name"] = displayname
        base["nick"] = displayname
    if avatar_url:
        base["avatar"] = _get_avatar_direct_link(str(avatar_url), bot)

    return base


@fetcher.supply
async def _(bot: Bot, event: ReactionEvent):
    return await _base_data(event, bot)


@fetcher.supply
async def _(bot: Bot, event: RedactionEvent):
    return await _base_data(event, bot)


@fetcher.supply
async def _(bot: Bot, event: InviteEvent):
    base = await _base_data(event, bot)
    if event.state_key:
        base["user_id"] = event.state_key
    return base


@fetcher.supply
async def _(bot: Bot, event: LeaveEvent):
    base = await _base_data(event, bot)
    if event.state_key and str(event.sender or "") != event.state_key:
        base["user_id"] = event.state_key
    return base


@fetcher.supply_wildcard
async def _(bot: Bot, event: Event):
    if isinstance(event, (CryptoEvent, ReceiptEvent, TypingEvent, SyncMetaEvent)):
        return await _base_data(event, bot)
    if isinstance(event, UnknownRoomEvent):
        base = await _base_data(event, bot)
        if event.type == "m.room.name":
            base["room_name"] = event.content.get("name")
        elif event.type == "m.room.avatar":
            avatar_url = event.content.get("url")
            if avatar_url:
                base["room_avatar"] = _get_avatar_direct_link(str(avatar_url), bot)
        return base
    return await _base_data(event, bot)
