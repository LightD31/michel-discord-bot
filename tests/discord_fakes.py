"""Stand-ins for the Discord objects an extension handler touches.

A handler's tests call the command's callback directly with these
(:func:`run`), injecting an in-memory repository through the extension's
``_repo()``. Each fake records what the handler did to it (messages sent,
edits, DMs, roles), so a test asserts on the outcome rather than on calls.
Only what the handlers use is modelled; add to it as tests need more.
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any

from interactions import Permissions
from interactions.client.errors import Forbidden, NotFound

_ids = itertools.count(1000)


def discord_error(cls: type = Forbidden, status: int = 403) -> Exception:
    """A Discord HTTP error as interactions.py raises it (Forbidden, NotFound…)."""
    return cls(SimpleNamespace(status=status, reason=cls.__name__), response_data={})


def not_found() -> Exception:
    return discord_error(NotFound, 404)


class FakeUser:
    def __init__(self, uid: int | None = None, name: str = "membre", *, bot: bool = False):
        self.id = uid if uid is not None else next(_ids)
        self.username = name
        self.display_name = name
        self.global_name = name
        self.mention = f"<@{self.id}>"
        self.bot = bot
        self.avatar_url = f"https://cdn.example/{self.id}.png"
        self.dms: list[str] = []
        self.dm_messages: list[FakeMessage] = []  # the same DMs, embeds and buttons included
        self.dm_kwargs: list[dict[str, Any]] = []
        self.dms_closed = False

    async def send(self, content: str | None = None, **kwargs: Any) -> FakeMessage:
        if self.dms_closed:
            raise discord_error()
        self.dms.append(content or "")
        message = FakeMessage(content=content, **kwargs)
        self.dm_messages.append(message)
        self.dm_kwargs.append(kwargs)
        return message

    def __eq__(self, other: object) -> bool:
        return getattr(other, "id", None) == self.id

    def __hash__(self) -> int:
        return hash(self.id)


class FakeRole:
    def __init__(
        self,
        rid: int | None = None,
        name: str = "rôle",
        *,
        position: int = 1,
        mentionable=False,
        permissions: Permissions = Permissions.NONE,
        managed: bool = False,
    ):
        self.id = rid if rid is not None else next(_ids)
        self.name = name
        self.position = position
        self.mentionable = mentionable
        self.permissions = permissions
        self.managed = managed
        self.color = None
        self.mention = f"<@&{self.id}>"


class FakeMember(FakeUser):
    """A member of a guild: roles, and the permissions they hold (everywhere)."""

    def __init__(
        self,
        uid: int | None = None,
        name: str = "membre",
        *,
        guild: FakeGuild | None = None,
        roles: list[FakeRole] | None = None,
        permissions: Permissions = Permissions.NONE,
        bot: bool = False,
    ):
        super().__init__(uid, name, bot=bot)
        self.guild = guild
        self.roles = list(roles or [])
        self.guild_permissions = permissions
        self.timeouts: list[Any] = []

    @property
    def top_role(self) -> FakeRole:
        return max(self.roles, key=lambda r: r.position, default=FakeRole(position=0))

    def has_permission(self, *permissions: Permissions) -> bool:
        if Permissions.ADMINISTRATOR in self.guild_permissions:
            return True
        return all(p in self.guild_permissions for p in permissions)

    def has_role(self, *roles: Any) -> bool:
        wanted = {int(getattr(r, "id", r)) for r in roles}
        return any(r.id in wanted for r in self.roles)

    async def add_role(self, role: Any, reason: str | None = None) -> None:
        rid = int(getattr(role, "id", role))
        if not self.has_role(rid):
            self.roles.append(role if isinstance(role, FakeRole) else FakeRole(rid))

    async def remove_role(self, role: Any, reason: str | None = None) -> None:
        rid = int(getattr(role, "id", role))
        self.roles = [r for r in self.roles if r.id != rid]

    async def timeout(
        self, communication_disabled_until: Any = None, reason: str | None = None
    ) -> None:
        self.timeouts.append(communication_disabled_until)


class FakeMessage:
    def __init__(
        self,
        mid: int | None = None,
        *,
        content: str | None = None,
        embeds: list[Any] | None = None,
        embed: Any = None,
        author: Any = None,
        channel: FakeChannel | None = None,
        components: Any = None,
        flags: Any = 0,
        **_: Any,
    ):
        self.id = mid if mid is not None else next(_ids)
        self.flags = int(flags or 0)  # MessageFlags.IS_COMPONENTS_V2 for a V2 card
        self.content = content
        self.embeds = list(embeds or ([embed] if embed is not None else []))
        self.components = components
        self.author = author
        self.channel = channel
        self.guild = getattr(channel, "guild", None)
        self.reactions: list[Any] = []
        self.added_reactions: list[str] = []
        self.edits: list[dict[str, Any]] = []
        self.replies: list[str] = []
        self.reply_kwargs: list[dict[str, Any]] = []
        self.deleted = False

    async def edit(self, **kwargs: Any) -> FakeMessage:
        self.edits.append(kwargs)
        if "embeds" in kwargs:
            self.embeds = list(kwargs["embeds"] or [])
        if "embed" in kwargs:
            self.embeds = [kwargs["embed"]]
        if "content" in kwargs:
            self.content = kwargs["content"]
        if "components" in kwargs:
            self.components = kwargs["components"]
        if "flags" in kwargs:
            self.flags = int(kwargs["flags"] or 0)
        return self

    async def reply(self, content: str | None = None, **kwargs: Any) -> FakeMessage:
        self.replies.append(content or "")
        self.reply_kwargs.append(kwargs)
        return FakeMessage(content=content, channel=self.channel)

    async def add_reaction(self, emoji: Any) -> None:
        self.added_reactions.append(str(emoji))

    async def clear_all_reactions(self) -> None:
        self.reactions = []

    async def delete(self, **_: Any) -> None:
        self.deleted = True

    async def create_thread(self, name: str, **_: Any) -> FakeThread:
        if self.channel is None:
            raise not_found()
        thread = FakeThread(self.id, name, parent=self.channel)
        if self.channel.guild is not None:
            self.channel.guild.add_channel(thread)
        return thread


class FakeChannel:
    def __init__(
        self,
        cid: int | None = None,
        name: str = "général",
        *,
        guild: FakeGuild | None = None,
        nsfw: bool = False,
    ):
        self.id = cid if cid is not None else next(_ids)
        self.name = name
        self.mention = f"<#{self.id}>"
        self.guild = guild
        self.nsfw = nsfw
        self.sent: list[FakeMessage] = []
        self.messages: dict[int, FakeMessage] = {}
        # Per-member permissions in this channel; members not listed hold their guild ones.
        self.overrides: dict[int, Permissions] = {}
        self.type = 0  # a text channel
        self.purges: list[dict[str, Any]] = []
        self.purge_result = 0  # how many messages a purge reports deleted
        self.edits: list[dict[str, Any]] = []
        self.edit_error: Exception | None = None  # raised by edit(), e.g. discord_error()
        self.permission_changes: list[dict[str, Any]] = []

    @property
    def texts(self) -> list[str]:
        """The text of every message sent here, in order."""
        return [m.content or "" for m in self.sent]

    @property
    def untouched(self) -> bool:
        """Nothing was sent, purged, edited or overwritten here."""
        return not (self.sent or self.purges or self.edits or self.permission_changes)

    async def send(self, content: str | None = None, **kwargs: Any) -> FakeMessage:
        message = FakeMessage(content=content, channel=self, **kwargs)
        message.sent_with = kwargs  # allowed_mentions, components…
        self.sent.append(message)
        self.messages[message.id] = message
        return message

    async def fetch_message(self, message_id: Any) -> FakeMessage | None:
        """``None`` when it is gone, as interactions.py answers a 404 (it doesn't raise)."""
        return self.messages.get(int(message_id))

    def permissions_for(self, member: Any) -> Permissions:
        if member.id in self.overrides:
            return self.overrides[member.id]
        return getattr(member, "guild_permissions", Permissions.NONE)

    async def purge(self, **kwargs: Any) -> int:
        self.purges.append(kwargs)
        return self.purge_result

    async def edit(self, **kwargs: Any) -> FakeChannel:
        if self.edit_error is not None:
            raise self.edit_error
        self.edits.append(kwargs)
        return self

    async def add_permission(self, target: Any, **kwargs: Any) -> None:
        self.permission_changes.append({"target": target, **kwargs})


class FakeThread(FakeChannel):
    """A thread opened on a message (Discord gives it the message's id)."""

    def __init__(self, cid: int, name: str, *, parent: FakeChannel):
        super().__init__(cid, name)
        self.parent = parent
        self.archived = self.locked = False

    async def edit(self, **kwargs: Any) -> FakeThread:
        self.edits.append(kwargs)
        self.archived = kwargs.get("archived", self.archived)
        self.locked = kwargs.get("locked", self.locked)
        return self


class RoleList(dict):
    """``guild.roles`` / ``guild.members`` as Discord gives them (lists), still keyed by id."""

    def __iter__(self):
        return iter(list(self.values()))


class FakeGuild:
    def __init__(self, gid: int = 1, name: str = "Serveur"):
        self.id = gid
        self.name = name
        self.members: RoleList = RoleList()
        self.roles: RoleList = RoleList()
        self.channels: dict[int, FakeChannel] = {}
        self.bans: list[tuple[Any, dict[str, Any]]] = []
        self.kicks: list[tuple[Any, dict[str, Any]]] = []
        self.unbans: list[tuple[Any, dict[str, Any]]] = []
        self.member_fetches = 0
        self.me = self.add_member(FakeMember(99, "Michel", bot=True, roles=[FakeRole(position=50)]))

    def add_member(self, member: FakeMember) -> FakeMember:
        member.guild = self
        self.members[member.id] = member
        return member

    def add_channel(self, channel: FakeChannel) -> FakeChannel:
        channel.guild = self
        self.channels[channel.id] = channel
        return channel

    def get_member(self, uid: Any) -> FakeMember | None:
        return self.members.get(int(uid))

    async def fetch_member(self, uid: Any) -> FakeMember | None:
        self.member_fetches += 1
        return self.members.get(int(uid))

    def get_role(self, rid: Any) -> FakeRole | None:
        return self.roles.get(int(rid))

    def add_role(self, role: FakeRole) -> FakeRole:
        self.roles[role.id] = role
        return role

    async def fetch_role(self, rid: Any) -> FakeRole | None:
        return self.get_role(rid)

    def is_owner(self, uid: Any) -> bool:
        return int(uid) == getattr(self, "owner_id", -1)

    def get_channel(self, cid: Any) -> FakeChannel | None:
        return self.channels.get(int(cid))

    async def fetch_channel(self, cid: Any) -> FakeChannel | None:
        return self.get_channel(cid)

    async def ban(self, user: Any, **kwargs: Any) -> None:
        self.bans.append((user, kwargs))

    async def kick(self, user: Any, **kwargs: Any) -> None:
        self.kicks.append((user, kwargs))

    async def unban(self, user: Any, **kwargs: Any) -> None:
        self.unbans.append((user, kwargs))


class FakeBot:
    def __init__(self, *guilds: FakeGuild | None):
        self.user = FakeUser(99, "Michel", bot=True)
        self.guilds = [g for g in guilds if g is not None]
        self.users: dict[int, FakeUser] = {}
        self.fetched_channels: list[int] = []  # every fetch_channel, found or not
        self.is_ready = True

    def _channels(self) -> dict[int, FakeChannel]:
        return {cid: ch for guild in self.guilds for cid, ch in guild.channels.items()}

    def get_channel(self, cid: Any) -> FakeChannel | None:
        return self._channels().get(int(cid))

    async def fetch_channel(self, cid: Any) -> FakeChannel | None:
        self.fetched_channels.append(int(cid))
        return self.get_channel(cid)

    def get_guild(self, gid: Any) -> FakeGuild | None:
        return next((g for g in self.guilds if g.id == int(gid)), None)

    async def fetch_guild(self, gid: Any) -> FakeGuild | None:
        return self.get_guild(gid)

    def get_user(self, uid: Any) -> FakeUser | None:
        uid = int(uid)
        for guild in self.guilds:
            if uid in guild.members:
                return guild.members[uid]
        return self.users.get(uid)

    async def fetch_user(self, uid: Any, **_: Any) -> FakeUser | None:
        return self.get_user(uid)

    async def fetch_member(self, uid: Any, gid: Any, **_: Any) -> FakeMember | None:
        guild = self.get_guild(gid)
        return guild.get_member(uid) if guild else None


def two_guilds_bot() -> FakeBot:
    """Guilds 1 and 2: channels 10–19 are guild 1's, 20–29 guild 2's; any other is unknown."""
    bot = FakeBot()
    for gid in (1, 2):
        guild = FakeGuild(gid)
        for n in range(10):
            guild.add_channel(FakeChannel(gid * 10 + n))
        bot.guilds.append(guild)
    return bot


class FakeCtx:
    """A slash, component or modal context: who, where, and every reply it got."""

    def __init__(
        self,
        author: FakeMember | FakeUser | None = None,
        channel: FakeChannel | None = None,
        *,
        bot: FakeBot | None = None,
        message: Any = None,
        custom_id: str = "",
        guild_id: int | None = None,
        locale: str | None = None,
    ):
        """*author* defaults to a plain member (id 7); *guild_id* places a context
        with no channel in a guild, *locale* is the member's Discord language."""
        self.author = self.user = author if author is not None else FakeUser(7, "membre")
        self.channel = channel
        self.guild = channel.guild if channel is not None else None
        self.guild_id = self.guild.id if self.guild is not None else guild_id
        self.locale = locale
        self.channel_id = channel.id if channel is not None else None
        self.bot = self.client = bot or FakeBot(self.guild)
        self.message = message
        self.custom_id = custom_id
        self.replies: list[dict[str, Any]] = []
        self.deferred: bool | None = None
        self.origin_edits: list[dict[str, Any]] = []
        self.modals: list[Any] = []

    async def send(self, content: str | None = None, **kwargs: Any) -> FakeMessage:
        self.replies.append({"content": content, **kwargs})
        message = FakeMessage(content=content, channel=self.channel, author=self.bot.user, **kwargs)
        if self.channel is not None and not kwargs.get("ephemeral"):
            self.channel.messages[message.id] = message
        return message

    respond = send

    async def send_modal(self, modal: Any) -> None:
        self.modals.append(modal)

    async def defer(self, ephemeral: bool = False, **_: Any) -> None:
        self.deferred = ephemeral

    async def edit_origin(self, **kwargs: Any) -> None:
        self.origin_edits.append(kwargs)

    async def edit(self, *_: Any, **kwargs: Any) -> None:
        self.origin_edits.append(kwargs)

    @property
    def texts(self) -> list[str]:
        """The text of every reply, in order (empty for embed-only replies)."""
        return [reply.get("content") or "" for reply in self.replies]

    @property
    def last(self) -> str:
        return self.texts[-1] if self.replies else ""

    @property
    def sent(self) -> list[tuple[str | None, dict[str, Any]]]:
        """Each reply as ``(content, the other arguments)``."""
        return [
            (reply.get("content"), {k: v for k, v in reply.items() if k != "content"})
            for reply in self.replies
        ]


async def run(command: Any, ext: Any, ctx: FakeCtx, *args: Any, **options: Any) -> Any:
    """Call a slash command, subcommand, button or modal callback as interactions.py would."""
    callback = getattr(command, "callback", command)
    return await callback(ext, ctx, *args, **options)


def bare_extension(cls: type, bot: Any = None, **attributes: Any) -> Any:
    """An extension instance without interactions' wiring (no client, no listeners)."""
    ext = object.__new__(cls)
    ext.bot = bot
    for name, value in attributes.items():
        setattr(ext, name, value)
    return ext


__all__ = [
    "FakeBot",
    "FakeChannel",
    "FakeCtx",
    "FakeGuild",
    "FakeMember",
    "FakeMessage",
    "FakeRole",
    "FakeThread",
    "FakeUser",
    "bare_extension",
    "discord_error",
    "not_found",
    "run",
    "two_guilds_bot",
]
