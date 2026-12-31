from __future__ import annotations

import asyncio
import copyreg
import inspect
import logging
import sys
import threading
from datetime import datetime
from functools import lru_cache
from typing import Callable, List, Optional, Tuple, Union

from errbot.backends.base import (
    AWAY,
    DND,
    OFFLINE,
    ONLINE,
    Identifier,
    Message,
    Person,
    Presence,
    Room,
    RoomNotJoinedError,
    RoomOccupant,
)
from errbot.core import ErrBot
from errbot.rendering import text, xhtml, xhtmlim

log = logging.getLogger(__name__)

try:
    from slixmpp import JID, ClientXMPP
    from slixmpp.exceptions import IqError

    try:
        from slixmpp.exceptions import IqTimeout
    except ImportError:  # pragma: no cover - older slixmpp or minimal test stubs
        IqTimeout = TimeoutError

except ImportError:
    log.exception("Could not start the XMPP backend")
    log.fatal(
        """
    If you intend to use the XMPP backend please install the support for XMPP with:
    pip install errbot[XMPP]
    """
    )
    sys.exit(-1)

# LRU to cache the JID queries.
IDENTIFIERS_LRU = 1024


def _log_future_exception(fut, description: str) -> None:
    try:
        exc = fut.exception()
    except asyncio.CancelledError:
        return
    if exc is not None:
        log.error("Error in %s: %s", description, exc, exc_info=exc)


def _schedule_coroutine(
    loop: asyncio.AbstractEventLoop | None,
    coro,
    description: str,
):
    if loop is None or loop.is_closed():
        coro.close()
        log.warning("Cannot schedule %s: XMPP event loop is closed.", description)
        return None
    if not loop.is_running():
        coro.close()
        log.debug("Skipping %s: XMPP event loop is not running.", description)
        return None
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if running_loop is loop:
        task = loop.create_task(coro)
        task.add_done_callback(lambda t: _log_future_exception(t, description))
        return task

    fut = asyncio.run_coroutine_threadsafe(coro, loop)
    fut.add_done_callback(lambda f: _log_future_exception(f, description))
    return fut


def _run_loop_callback(
    loop: asyncio.AbstractEventLoop, func: Callable, args: tuple, kwargs: dict
) -> None:
    try:
        result = func(*args, **kwargs)
        if inspect.iscoroutine(result):
            _schedule_coroutine(loop, result, repr(func))
    except Exception:
        log.exception("Error executing %r on XMPP event loop", func)


def _is_on_loop_thread(
    loop: asyncio.AbstractEventLoop, loop_thread_id: Optional[int]
) -> bool:
    if loop_thread_id is not None:
        return threading.get_ident() == loop_thread_id
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


def _call_on_loop(
    loop: asyncio.AbstractEventLoop,
    loop_thread_id: Optional[int],
    func: Callable,
    *args,
    **kwargs,
) -> None:
    if loop.is_closed():
        log.warning("Cannot schedule %r: XMPP event loop is closed.", func)
        return
    if loop.is_running() and not _is_on_loop_thread(loop, loop_thread_id):
        loop.call_soon_threadsafe(_run_loop_callback, loop, func, args, kwargs)
    else:
        result = func(*args, **kwargs)
        if inspect.iscoroutine(result):
            _schedule_coroutine(loop, result, repr(func))


class ThreadSafeClientXMPP(ClientXMPP):
    """ClientXMPP subclass that marshals off-thread sends onto its asyncio event loop."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._loop_thread_id: Optional[int] = None

    def send(self, *args, **kwargs) -> None:
        _call_on_loop(self.loop, self._loop_thread_id, super().send, *args, **kwargs)

    def send_raw(self, *args, **kwargs) -> None:
        _call_on_loop(
            self.loop, self._loop_thread_id, super().send_raw, *args, **kwargs
        )


class XMPPIdentifier(Identifier):
    """
    This class is the parent and the basic contract of all the ways the backends
    are identifying a person on their system.
    """

    def __init__(self, node, domain, resource):
        if not node:
            raise Exception("An XMPPIdentifier needs to have a node.")
        if not domain:
            raise Exception("An XMPPIdentifier needs to have a domain.")
        self._node = node
        self._domain = domain
        self._resource = resource
        self._email = ""

    @property
    def node(self) -> str:
        return self._node

    @property
    def domain(self) -> str:
        return self._domain

    @property
    def resource(self) -> str:
        return self._resource

    @property
    def person(self) -> str:
        return self._node + "@" + self._domain

    @property
    def nick(self) -> str:
        return self._node

    @property
    def fullname(self) -> None:
        return None  # Not supported by default on XMPP.

    @property
    def email(self):
        return self._email

    @property
    def client(self):
        return self._resource

    def __str__(self):
        answer = self._node + "@" + self._domain  # don't call .person: see below
        if self._resource:
            answer += "/" + self._resource
        return answer

    def __unicode__(self):
        return str(self.__str__())

    def __eq__(self, other):
        if not isinstance(other, XMPPIdentifier):
            log.debug("Weird, you are comparing an XMPPIdentifier to a %s", type(other))
            return False
        return (
            self._domain == other._domain
            and self._node == other._node
            and self._resource == other._resource
        )


class XMPPPerson(XMPPIdentifier, Person):
    aclattr = XMPPIdentifier.person

    def __eq__(self, other):
        if not isinstance(other, XMPPPerson):
            log.debug("Weird, you are comparing an XMPPPerson to a %s", type(other))
            return False
        return self._domain == other._domain and self._node == other._node


class XMPPRoom(XMPPIdentifier, Room):
    def __init__(self, room_jid, bot: ErrBot):
        self._bot = bot
        self.xep0045 = self._bot.conn.client.plugin["xep_0045"]
        self._configure_future = None
        node, domain, resource = split_identifier(room_jid)
        super().__init__(node, domain, resource)

    def join(
        self, username: Optional[str] = None, password: Optional[str] = None
    ) -> None:
        """
        Join the room.

        If the room does not exist yet, this will automatically call
        :meth:`create` on it first.
        """
        room = str(self)
        self._bot.conn.call_on_loop(
            self.xep0045.join_muc, room, username, password=password
        )
        self._bot.conn.add_event_handler(
            f"muc::{room}::got_online", self._bot.user_joined_chat
        )
        self._bot.conn.add_event_handler(
            f"muc::{room}::got_offline", self._bot.user_left_chat
        )
        self.configure()
        self._bot.callback_room_joined(self, self._bot.bot_identifier)
        log.info("Joined room %s.", room)

    def _our_nick(self, room: str) -> str:
        nicks = getattr(self.xep0045, "our_nicks", None)
        if nicks is None:
            nicks = self.xep0045.ourNicks
        if hasattr(self.xep0045, "multi_from"):
            room_nicks = nicks.get(None) or {}
            if room not in room_nicks:
                raise KeyError(room)
            return room_nicks[room]
        if room not in nicks:
            raise KeyError(room)
        return nicks[room]

    def leave(self, reason: Optional[str] = None) -> None:
        """
        Leave the room.

        :param reason:
            An optional string explaining the reason for leaving the room
        """
        if reason is None:
            reason = ""
        room = str(self)
        if self._configure_future is not None:
            self._configure_future.cancel()
            self._configure_future = None
        try:
            nick = self._our_nick(room)
            self._bot.conn.call_on_loop(
                self.xep0045.leave_muc, room=room, nick=nick, msg=reason
            )

            self._bot.conn.del_event_handler(
                f"muc::{room}::got_online", self._bot.user_joined_chat
            )
            self._bot.conn.del_event_handler(
                f"muc::{room}::got_offline", self._bot.user_left_chat
            )
            log.info("Left room %s.", room)
            self._bot.callback_room_left(self, self._bot.bot_identifier)
        except KeyError:
            log.debug("Trying to leave %s while not in this room.", room)

    def create(self) -> None:
        """
        Not supported on this back-end (Slixmpp doesn't support it).
        Will join the room to ensure it exists, instead.
        """
        logging.warning(
            "XMPP back-end does not support explicit creation, joining room "
            "instead to ensure it exists."
        )
        self.join(username=str(self))

    def destroy(self) -> None:
        """
        Destroy the room.

        Calling this on a non-existing room is a no-op.
        """
        self._bot.conn.call_on_loop(self.xep0045.destroy, str(self))
        log.info("Destroyed room %s.", self)

    @property
    def exists(self) -> bool:
        """
        Boolean indicating whether this room already exists or not.

        :getter:
            Returns `True` if the room exists, `False` otherwise.
        """
        logging.warning(
            "XMPP back-end does not support determining if a room exists. Returning the result of joined instead."
        )
        return self.joined

    @property
    def joined(self) -> bool:
        """
        Boolean indicating whether this room has already been joined.

        :getter:
            Returns `True` if the room has been joined, `False` otherwise.
        """
        return str(self) in self.xep0045.get_joined_rooms()

    @property
    def topic(self) -> Optional[str]:
        """
        The room topic.

        :getter:
            Returns the topic (a string) if one is set, `None` if no
            topic has been set at all.
        :raises:
            :class:`~RoomNotJoinedError` if the room has not yet been joined.
        """
        if not self.joined:
            raise RoomNotJoinedError("Must be in a room in order to see the topic.")
        try:
            return self._bot._room_topics[str(self)]
        except KeyError:
            return None

    @topic.setter
    def topic(self, topic: str) -> None:
        """
        Set the room's topic.

        :param topic:
            The topic to set.
        """
        # Not supported by Slixmpp at the moment :(
        raise NotImplementedError(
            "Setting the topic is not supported on this back-end."
        )

    @property
    def occupants(self) -> List[XMPPRoomOccupant]:
        """
        The room's occupants.

        :getter:
            Returns a list of :class:`~errbot.backends.base.MUCOccupant` instances.
        :raises:
            :class:`~MUCNotJoinedError` if the room has not yet been joined.
        """
        room = str(self)
        try:
            nicks = self.xep0045.get_roster(room)
        except (KeyError, ValueError):
            raise RoomNotJoinedError("Must be in a room in order to see occupants.")
        room_node, room_domain, _ = split_identifier(room)
        occupants = [
            XMPPRoomOccupant(room_node, room_domain, nick, self) for nick in nicks
        ]
        return occupants

    def invite(self, *args) -> None:
        """
        Invite one or more people into the room.

        :param args:
            One or more JID's to invite into the room.
        """
        room = str(self)
        for jid in args:
            self._bot.conn.call_on_loop(self.xep0045.invite, room, jid)
            log.info("Invited %s to %s.", jid, room)

    async def _configure_async(self, room: str, timeout: float = 10.0) -> None:
        loop = asyncio.get_running_loop()
        affiliation = None
        deadline = loop.time() + timeout
        while affiliation is None and loop.time() < deadline:
            await asyncio.sleep(0.5)
            try:
                nick = self._our_nick(room)
            except KeyError:
                continue
            affiliation = self.xep0045.get_jid_property(
                room=room, nick=nick, jid_property="affiliation"
            )

        if affiliation == "owner":
            log.debug("Configuring room %s: we have owner affiliation.", room)
            form = await self.xep0045.get_room_config(room)
            if hasattr(self.xep0045, "set_room_config"):
                await self.xep0045.set_room_config(room, form)
            else:
                res = self.xep0045.configure_room(room, form)
                if inspect.isawaitable(res):
                    await res
        else:
            log.debug(
                "Not configuring room %s: we don't have owner affiliation (affiliation=%s)",
                room,
                affiliation,
            )

    def configure(self) -> None:
        """
        Configure the room.

        Currently this simply sets the default room configuration as
        received by the server. May be extended in the future to set
        a custom room configuration instead.
        """
        room = str(self)
        loop = getattr(self._bot.conn.client, "loop", None)
        self._configure_future = _schedule_coroutine(
            loop, self._configure_async(room), f"XEP-0045 configure({room})"
        )


class XMPPRoomOccupant(XMPPPerson, RoomOccupant):
    def __init__(self, node, domain, resource, room):
        super().__init__(node, domain, resource)
        self._room = room

    @property
    def person(self):
        return str(self)  # this is the full identifier.

    @property
    def real_jid(self) -> str:
        """
        The JID of the room occupant, they used to login.
        Will only work if the errbot is moderator in the MUC or it is not anonymous.
        """
        room_jid = self._node + "@" + self._domain
        jid = JID(self._room.xep0045.get_jid_property(room_jid, self.resource, "jid"))
        return jid.bare

    @property
    def room(self) -> XMPPRoom:
        return self._room

    nick = XMPPPerson.resource


class XMPPConnection:
    def __init__(
        self,
        jid,
        password,
        feature=None,
        keepalive=None,
        ca_cert=None,
        server=None,
        use_ipv6=None,
        bot=None,
        ssl_version=None,
    ):
        if feature is None:
            feature = {}
        self._bot = bot
        self.connected = False
        self.server = server
        self._loop_thread_id: Optional[int] = None
        self.client = ThreadSafeClientXMPP(
            jid, password, plugin_config={"feature_mechanisms": feature}
        )
        # Ensure the slixmpp event loop is initialized on the main thread.
        _ = self.client.loop
        self.client.register_plugin("xep_0030")  # Service Discovery
        self.client.register_plugin("xep_0045")  # Multi-User Chat
        self.client.register_plugin("xep_0199")  # XMPP Ping
        self.client.register_plugin("xep_0203")  # XMPP Delayed messages
        self.client.register_plugin("xep_0249")  # XMPP direct MUC invites

        if keepalive is not None:
            self.client.whitespace_keepalive = (
                True  # Just in case Slixmpp's default changes to False in the future
            )
            self.client.whitespace_keepalive_interval = keepalive

        if use_ipv6 is not None:
            self.client.use_ipv6 = use_ipv6

        if ssl_version:
            self.client.ssl_version = ssl_version

        self.client.ca_certs = ca_cert  # Used for TLS certificate validation

        self.client.add_event_handler("session_start", self.session_start)

    def session_start(self, _):
        self.client.send_presence()
        self.client.get_roster()

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self.client.loop

    def call_on_loop(self, func: Callable, *args, **kwargs) -> None:
        _call_on_loop(self.loop, self._loop_thread_id, func, *args, **kwargs)

    def connect(self) -> XMPPConnection:
        if not self.connected:
            if self.server is not None:
                if isinstance(self.server, (tuple, list)):
                    self.call_on_loop(self.client.connect, *self.server)
                else:
                    self.call_on_loop(self.client.connect, self.server)
            else:
                self.call_on_loop(self.client.connect)
            self.connected = True
        return self

    def disconnect(self) -> None:
        self.call_on_loop(self.client.disconnect, wait=True)
        self.connected = False

    def serve_forever(self) -> None:
        self._loop_thread_id = threading.get_ident()
        if hasattr(self.client, "_loop_thread_id"):
            self.client._loop_thread_id = self._loop_thread_id
        try:
            self.loop.run_forever()
        finally:
            self._loop_thread_id = None
            if hasattr(self.client, "_loop_thread_id"):
                self.client._loop_thread_id = None

    def add_event_handler(self, name: str, cb: Callable) -> None:
        self.call_on_loop(self.client.add_event_handler, name, cb)

    def del_event_handler(self, name: str, cb: Callable) -> None:
        self.call_on_loop(self.client.del_event_handler, name, cb)


XMPP_TO_ERR_STATUS = {
    "available": ONLINE,
    "away": AWAY,
    "dnd": DND,
    "unavailable": OFFLINE,
}


def split_identifier(txtrep: str) -> Tuple[str, str, str]:
    split_jid = txtrep.split("@", 1)
    node, domain = "@".join(split_jid[:-1]), split_jid[-1]
    if domain.find("/") != -1:
        domain, resource = domain.split("/", 1)
    else:
        resource = None

    return node, domain, resource


class XMPPBackend(ErrBot):
    room_factory = XMPPRoom
    roomoccupant_factory = XMPPRoomOccupant

    def __init__(self, config):
        super().__init__(config)
        identity = config.BOT_IDENTITY

        self.jid = identity["username"]  # backward compatibility
        self.password = identity["password"]
        self.server = identity.get("server", None)
        self.feature = config.__dict__.get("XMPP_FEATURE_MECHANISMS", {})
        self.keepalive = config.__dict__.get("XMPP_KEEPALIVE_INTERVAL", None)
        self.ca_cert = config.__dict__.get(
            "XMPP_CA_CERT_FILE", "/etc/ssl/certs/ca-certificates.crt"
        )
        self.xhtmlim = config.__dict__.get("XMPP_XHTML_IM", False)
        self.use_ipv6 = config.__dict__.get("XMPP_USE_IPV6", None)
        self.ssl_version = config.__dict__.get("XMPP_SSL_VERSION", None)

        # generic backend compatibility
        self.bot_identifier = self._build_person(self.jid)

        self.conn = self.create_connection()
        self.conn.add_event_handler("message", self.incoming_message)
        self.conn.add_event_handler("session_start", self.connected)
        self.conn.add_event_handler("disconnected", self.disconnected)
        # presence related handlers
        self.conn.add_event_handler("got_online", self.contact_online)
        self.conn.add_event_handler("got_offline", self.contact_offline)
        self.conn.add_event_handler("changed_status", self.user_changed_status)
        # MUC subject events
        self.conn.add_event_handler("groupchat_subject", self.chat_topic)
        self._room_topics = {}
        self.md_xhtml = xhtml()
        self.md_text = text()
        self._register_identifiers_pickling()

    __bot_instance: Optional[XMPPBackend] = None

    @staticmethod
    def _unpickle_identifier(kind: str, identifier_str: str):
        if kind == "person":
            return XMPPPerson(*split_identifier(identifier_str))
        bot = XMPPBackend.__bot_instance
        if bot is None:
            raise RuntimeError(
                "XMPPBackend must be initialized before unpickling XMPP room identifiers."
            )
        if kind == "room":
            return bot.query_room(identifier_str)
        if kind == "occupant":
            return bot._build_room_occupant(identifier_str)
        raise ValueError(f"Unknown XMPP identifier kind: {kind!r}")

    @staticmethod
    def _pickle_identifier(identifier):
        if isinstance(identifier, XMPPRoomOccupant):
            return XMPPBackend._unpickle_identifier, ("occupant", str(identifier))
        if isinstance(identifier, XMPPRoom):
            return XMPPBackend._unpickle_identifier, ("room", str(identifier))
        return XMPPBackend._unpickle_identifier, ("person", str(identifier))

    def _register_identifiers_pickling(self) -> None:
        """Register custom pickling for XMPP identifiers."""
        XMPPBackend.__bot_instance = self
        for cls in (XMPPPerson, XMPPRoom, XMPPRoomOccupant):
            copyreg.pickle(
                cls, XMPPBackend._pickle_identifier, XMPPBackend._unpickle_identifier
            )

    def create_connection(self) -> XMPPConnection:
        return XMPPConnection(
            jid=self.jid,  # textual and original representation
            password=self.password,
            feature=self.feature,
            keepalive=self.keepalive,
            ca_cert=self.ca_cert,
            server=self.server,
            use_ipv6=self.use_ipv6,
            bot=self,
            ssl_version=self.ssl_version,
        )

    def _build_room_occupant(self, txtrep: str) -> XMPPRoomOccupant:
        node, domain, resource = split_identifier(txtrep)
        return self.roomoccupant_factory(
            node, domain, resource, self.query_room(node + "@" + domain)
        )

    def _build_person(self, txtrep: str) -> XMPPPerson:
        return XMPPPerson(*split_identifier(txtrep))

    def incoming_message(self, xmppmsg: dict) -> None:
        """Callback for message events"""
        if xmppmsg["type"] == "error":
            log.warning("Received error message: %s", xmppmsg)
            return

        msg = Message(xmppmsg["body"])
        if "html" in xmppmsg.keys():
            msg.html = xmppmsg["html"]
        log.debug("incoming_message from: %s", msg.frm)
        if xmppmsg["type"] == "groupchat":
            msg.frm = self._build_room_occupant(xmppmsg["from"].full)
            msg.to = msg.frm.room
        else:
            msg.frm = self._build_person(xmppmsg["from"].full)
            msg.to = self._build_person(xmppmsg["to"].full)

        msg.nick = xmppmsg["mucnick"]
        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        delay = xmppmsg["delay"]._get_attr(
            "stamp"
        )  # this is a bug in sleekxmpp it should be ['from']
        msg.delayed = bool(delay and delay != now)
        self.callback_message(msg)

    def _idd_from_event(self, event) -> Union[XMPPRoomOccupant, XMPPPerson]:
        txtrep = event["from"].full
        return (
            self._build_room_occupant(txtrep)
            if "muc" in event
            else self._build_person(txtrep)
        )

    def contact_online(self, event) -> None:
        log.debug("contact_online %s.", event)
        self.callback_presence(
            Presence(identifier=self._idd_from_event(event), status=ONLINE)
        )

    def contact_offline(self, event) -> None:
        log.debug("contact_offline %s.", event)
        self.callback_presence(
            Presence(identifier=self._idd_from_event(event), status=OFFLINE)
        )

    def user_joined_chat(self, event) -> None:
        log.debug("user_join_chat %s", event)
        self.callback_presence(
            Presence(identifier=self._idd_from_event(event), status=ONLINE)
        )

    def user_left_chat(self, event) -> None:
        log.debug("user_left_chat %s", event)
        self.callback_presence(
            Presence(identifier=self._idd_from_event(event), status=OFFLINE)
        )

    def chat_topic(self, event) -> None:
        log.debug("chat_topic %s.", event)
        room = event.values["mucroom"]
        topic = event.values["subject"]
        if topic == "":
            topic = None
        self._room_topics[room] = topic
        room = XMPPRoom(event.values["mucroom"], self)
        self.callback_room_topic(room)

    def user_changed_status(self, event) -> None:
        log.debug("user_changed_status %s.", event)
        errstatus = XMPP_TO_ERR_STATUS.get(event["type"], None)
        message = event["status"]
        if not errstatus:
            errstatus = event["type"]
        self.callback_presence(
            Presence(
                identifier=self._idd_from_event(event),
                status=errstatus,
                message=message,
            )
        )

    def connected(self, data) -> None:
        """Callback for connection events"""
        self.connect_callback()

    def disconnected(self, data) -> None:
        """Callback for disconnection events"""
        self.disconnect_callback()

    def send_message(self, msg: Message) -> None:
        super().send_message(msg)

        log.debug("send_message to %s", msg.to)

        # We need to unescape the unicode characters (not the markup incompatible ones)
        mhtml = (
            xhtmlim.unescape(self.md_xhtml.convert(msg.body)) if self.xhtmlim else None
        )

        self.conn.call_on_loop(
            self.conn.client.send_message,
            mto=str(msg.to),
            mbody=self.md_text.convert(msg.body),
            mhtml=mhtml,
            mtype="chat" if msg.is_direct else "groupchat",
        )

    def change_presence(self, status: str = ONLINE, message: str = "") -> None:
        log.debug("Change bot status to %s, message %s.", status, message)
        self.conn.call_on_loop(
            self.conn.client.send_presence, pshow=status, pstatus=message
        )

    def serve_forever(self) -> None:
        self.conn.connect()

        try:
            self.conn.serve_forever()
        finally:
            log.debug("Trigger disconnect callback")
            self.disconnect_callback()
            log.debug("Trigger shutdown")
            self.shutdown()

    def _get_disco_info(self, xep0030, txtrep: str):
        if inspect.iscoroutinefunction(xep0030.get_info):
            loop = getattr(self.conn.client, "loop", None)
            if loop is None or loop.is_closed() or not loop.is_running():
                return None
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None
            if running_loop is loop:
                log.debug(
                    "Skipping synchronous xep_0030.get_info for %s on event loop thread.",
                    txtrep,
                )
                return None
            fut = asyncio.run_coroutine_threadsafe(
                xep0030.get_info(jid=txtrep, timeout=5), loop
            )
            return fut.result(timeout=5)
        result = xep0030.get_info(jid=txtrep)
        if inspect.iscoroutine(result):
            result.close()
            return None
        return result

    @lru_cache(IDENTIFIERS_LRU)
    def build_identifier(
        self, txtrep: str
    ) -> Union[XMPPRoomOccupant, XMPPRoom, XMPPPerson]:
        log.debug("build identifier for %s", txtrep)
        try:
            xep0030 = self.conn.client.plugin["xep_0030"]
            info = self._get_disco_info(xep0030, txtrep)
            disco_info = info["disco_info"] if info else None
            if disco_info:
                for category, typ, _, name in disco_info["identities"]:
                    if category == "conference":
                        log.debug("This is a room ! %s", txtrep)
                        return self.query_room(txtrep)
                    if (
                        category == "client"
                        and "http://jabber.org/protocol/muc" in disco_info["features"]
                    ):
                        log.debug("This is room occupant ! %s", txtrep)
                        return self._build_room_occupant(txtrep)
        except (IqError, IqTimeout, TimeoutError) as iq:
            log.debug("xep_0030 is probably not implemented on this server. %s.", iq)

        xep0045 = self.conn.client.plugin["xep_0045"]
        joined_rooms = xep0045.get_joined_rooms()
        if txtrep in joined_rooms:
            log.debug("This is a joined room ! %s", txtrep)
            return self.query_room(txtrep)
        if "/" in txtrep and txtrep.split("/", 1)[0] in joined_rooms:
            log.debug("This is a joined room occupant ! %s", txtrep)
            return self._build_room_occupant(txtrep)

        log.debug("This is a person ! %s", txtrep)
        return self._build_person(txtrep)

    def build_reply(
        self,
        msg: Message,
        text: str = None,
        private: bool = False,
        threaded: bool = False,
    ) -> Message:
        response = self.build_message(text)
        response.frm = self.bot_identifier

        if msg.is_group and not private:
            # stripped returns the full bot@conference.domain.tld/chat_username
            # but in case of a groupchat, we should only try to send to the MUC address
            # itself (bot@conference.domain.tld)
            response.to = XMPPRoom(msg.frm.node + "@" + msg.frm.domain, self)
        elif msg.is_direct:
            # preserve from in case of a simple chat message.
            # it is either a user to user or user_in_chatroom to user case.
            # so we need resource.
            response.to = msg.frm
        elif (
            hasattr(msg.to, "person")
            and msg.to.person == self.bot_config.BOT_IDENTITY["username"]
        ):
            # This is a direct private message, not initiated through a MUC. Use
            # stripped to remove the resource so that the response goes to the
            # client with the highest priority
            response.to = XMPPPerson(msg.frm.node, msg.frm.domain, None)
        else:
            # This is a private message that was initiated through a MUC. Don't use
            # stripped here to retain the resource, else the XMPP server doesn't
            # know which user we're actually responding to.
            response.to = msg.frm
        return response

    @property
    def mode(self):
        return "xmpp"

    def rooms(self) -> List[XMPPRoom]:
        """
        Return a list of rooms the bot is currently in.

        :returns:
            A list of :class:`~errbot.backends.base.XMPPMUCRoom` instances.
        """
        xep0045 = self.conn.client.plugin["xep_0045"]
        return [XMPPRoom(room, self) for room in xep0045.get_joined_rooms()]

    def query_room(self, room) -> XMPPRoom:
        """
        Query a room for information.

        :param room:
            The JID/identifier of the room to query for.
        :returns:
            An instance of :class:`~XMPPMUCRoom`.
        """
        return XMPPRoom(room, self)

    def prefix_groupchat_reply(self, message: Message, identifier: Identifier):
        super().prefix_groupchat_reply(message, identifier)
        message.body = f"@{identifier.nick} {message.body}"

    def __hash__(self):
        return 0
