"""ICI MQTT v5 client for real-time Toniebox data (TNG/TB2 only).

Connects to the Tonie Cloud ICI broker via MQTT v5 over WebSocket Secure (WSS)
and receives real-time push updates for battery, online state, and headphones.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
import uuid as uuid_lib
from typing import Any, Callable

import paho.mqtt.client as mqtt

from .const import (
    ICI_HOST,
    ICI_PORT,
    ICI_TOPIC_ALARM,
    ICI_TOPIC_BATTERY,
    ICI_TOPIC_BEDTIME,
    ICI_TOPIC_CHANGED,
    ICI_TOPIC_FRESH,
    ICI_TOPIC_HEADPHONES,
    ICI_TOPIC_ONLINE,
    ICI_TOPIC_PLAYBACK,
    ICI_TOPIC_SETTINGS,
    ICI_TOPIC_VOLUME,
    is_tng_box,
)

_LOGGER = logging.getLogger(__name__)

# Topics we subscribe to for each Toniebox
_SUBSCRIBE_TOPICS = [
    ICI_TOPIC_BATTERY,
    ICI_TOPIC_ONLINE,
    ICI_TOPIC_HEADPHONES,
    ICI_TOPIC_SETTINGS,
    ICI_TOPIC_PLAYBACK,
    ICI_TOPIC_VOLUME,
    ICI_TOPIC_BEDTIME,
    ICI_TOPIC_FRESH,
    ICI_TOPIC_ALARM,
    ICI_TOPIC_CHANGED,
]


def _stop_client(client: mqtt.Client) -> None:
    """Disconnect a paho client and stop its network thread (blocking)."""
    client.disconnect()
    client.loop_stop()


class TonieboxIciClient:
    """MQTT v5 client for ICI real-time push data."""

    def __init__(
        self,
        on_message_callback: Callable[[str, str, dict[str, Any]], None],
        loop: asyncio.AbstractEventLoop | None = None,
        on_auth_failed: Callable[[], Any] | None = None,
    ) -> None:
        self._on_message_callback = on_message_callback
        self._loop = loop
        self._on_auth_failed = on_auth_failed
        self._client: mqtt.Client | None = None
        self._connected = False
        self._boxes: list[dict] = []
        self._user_uuid: str | None = None
        self._last_token: str | None = None
        self._auth_failed = False
        # Auth rejections since the last successful CONNECT. The first one is
        # usually just the expired token paho auto-reconnected with.
        self._auth_failures = 0

    @property
    def connected(self) -> bool:
        """Return True if currently connected to the ICI broker."""
        return self._connected

    async def connect(
        self,
        user_uuid: str,
        access_token: str,
        boxes: list[dict],
    ) -> None:
        """Connect to ICI broker and subscribe to topics for all TNG boxes."""
        self._user_uuid = user_uuid
        self._last_token = access_token
        self._boxes = [b for b in boxes if is_tng_box(b)]

        if self._client is not None:
            await self.disconnect()

        if not self._boxes:
            _LOGGER.debug("No TNG Tonieboxes found, skipping ICI connection")
            return

        if not self._loop:
            self._loop = asyncio.get_running_loop()

        random_id = str(uuid_lib.uuid4())
        client_id = f"{user_uuid}_ha_toniebox_{random_id}"

        def _setup_and_connect():
            """Set up MQTT client (blocking TLS calls) and connect.

            Builds the client on a local variable and only publishes it to
            self._client once fully configured, so a concurrent connect/
            reconnect for this instance can't observe (or race on) a
            partially-configured client via the shared attribute.
            """
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
                transport="websockets",
                protocol=mqtt.MQTTv5,
            )
            client.ws_set_options(path="/")
            # tls_set() never accepts an ssl_context kwarg in any paho-mqtt
            # version — tls_set_context() is the correct API for supplying a
            # pre-built ssl.SSLContext (here from create_default_context()
            # for full cert verification).
            client.tls_set_context(ssl.create_default_context())
            client.username_pw_set(username=user_uuid, password=access_token)
            client.reconnect_delay_set(min_delay=5, max_delay=120)
            client.on_connect = self._on_connect
            client.on_message = self._on_message
            client.on_disconnect = self._on_disconnect
            client.connect_async(ICI_HOST, ICI_PORT, keepalive=60)
            return client

        try:
            client = await self._loop.run_in_executor(None, _setup_and_connect)
            # Use the local reference: paho callbacks or disconnect() may reset
            # self._client to None at any time.
            self._client = client
            client.loop_start()
            _LOGGER.debug("ICI MQTT connection initiated for %d TNG boxes", len(self._boxes))
        except Exception:
            _LOGGER.warning("Failed to connect to ICI broker", exc_info=True)

    async def disconnect(self) -> None:
        """Disconnect from ICI broker."""
        client, self._client = self._client, None
        self._connected = False
        if client:
            # loop_stop() joins paho's network thread and blocks until it
            # exits, so run the teardown in the executor like connect does.
            loop = self._loop or asyncio.get_running_loop()
            try:
                await loop.run_in_executor(None, _stop_client, client)
            except Exception:
                _LOGGER.debug("Error during ICI disconnect", exc_info=True)

    async def _handle_auth_failure(self, refresh: bool) -> None:
        """Clean up after an MQTT auth failure and optionally ask for a fresh token.

        Without the refresh, ICI would sit idle until the next scheduled token
        refresh. It is skipped when a freshly refreshed token was rejected too,
        so a broker that keeps rejecting us can't drive a tight refresh loop.
        """
        await self.disconnect()
        if refresh and self._on_auth_failed:
            try:
                result = self._on_auth_failed()
                if result is not None:
                    await result
            except Exception:
                _LOGGER.debug("ICI on_auth_failed callback raised", exc_info=True)

    def publish_command(self, mac: str, command_type: str, payload: dict[str, Any]) -> bool:
        """Publish an app-control command to a Toniebox (QoS 1).

        Mirrors what the official Tonies app sends. Topic:
            external/toniebox/{MAC}/app-control/{command_type}
        The MAC must match the case used for subscriptions (upper-case, as the
        broker delivers state topics on the upper-case MAC). Returns True if the
        publish was handed to paho, False if we're not connected.
        """
        if not self._client or not self._connected:
            _LOGGER.warning("ICI not connected — cannot send command %s", command_type)
            return False
        topic = f"external/toniebox/{mac}/app-control/{command_type}"
        try:
            info = self._client.publish(topic, json.dumps(payload), qos=1)
            _LOGGER.debug("ICI PUBLISH %s: %s (rc=%s)", topic, payload, info.rc)
            return info.rc == mqtt.MQTT_ERR_SUCCESS
        except Exception:
            _LOGGER.warning("Failed to publish ICI command to %s", topic, exc_info=True)
            return False

    async def reconnect(self, new_token: str) -> None:
        """Reconnect with a new access token."""
        if not self._user_uuid or not self._boxes:
            return
        await self.disconnect()
        await self.connect(self._user_uuid, new_token, self._boxes)

    def on_token_refreshed(self, new_token: str) -> None:
        """Called by TonieCloudClient when the token is refreshed."""
        if not self._user_uuid or not self._loop:
            return
        # Update _last_token immediately so any in-flight _on_disconnect reconnect
        # uses the fresh token rather than the expired one.
        self._last_token = new_token
        self._auth_failed = False
        asyncio.run_coroutine_threadsafe(self.reconnect(new_token), self._loop)

    # ── paho-mqtt callbacks (called from network thread) ──────────────────────

    # Reason code strings that indicate an authentication/authorisation failure.
    _AUTH_FAILURE_CODES = frozenset({
        "Bad user name or password",
        "Not authorized",
        "Not Authorized",
    })

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        rc_str = str(reason_code)
        if rc_str == "Success":
            self._connected = True
            self._auth_failed = False
            self._auth_failures = 0
            _LOGGER.info("ICI MQTT connected")
            self._subscribe_all(client)
        elif rc_str in self._AUTH_FAILURE_CODES:
            self._connected = False
            if not self._auth_failed:
                self._auth_failed = True
                self._auth_failures += 1
                first = self._auth_failures == 1
                if first:
                    _LOGGER.debug(
                        "ICI MQTT token rejected (%s), most likely expired. "
                        "Refreshing the access token and reconnecting.",
                        rc_str,
                    )
                else:
                    _LOGGER.warning(
                        "ICI MQTT authentication failed (%s) even after a token "
                        "refresh. Reconnection suspended until the next token refresh.",
                        rc_str,
                    )
                # Synchronously tell paho to stop retrying — calling disconnect()
                # from within _on_connect is safe and prevents further attempts
                # before the async cleanup below has a chance to run.
                client.disconnect()
                if self._loop:
                    asyncio.run_coroutine_threadsafe(
                        self._handle_auth_failure(refresh=first), self._loop
                    )
        else:
            self._connected = False
            _LOGGER.warning("ICI MQTT connection failed: %s", rc_str)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self._connected = False
        _LOGGER.debug("ICI MQTT disconnected: %s", reason_code)
        # Don't reconnect on auth failure — wait for on_token_refreshed() to resume.
        if self._auth_failed:
            return
        # Schedule reconnect unless we intentionally disconnected (client set to None)
        if self._client and self._loop and self._last_token:
            _LOGGER.debug("ICI MQTT scheduling reconnect after unexpected disconnect")
            asyncio.run_coroutine_threadsafe(self.reconnect(self._last_token), self._loop)

    def _on_message(self, client, userdata, msg):
        topic = msg.topic
        # Topic format: external/toniebox/{MAC}/{subtopic}
        parts = topic.split("/", 3)
        if len(parts) < 4 or parts[0] != "external" or parts[1] != "toniebox":
            return

        mac = parts[2]
        subtopic = parts[3]

        try:
            payload = json.loads(msg.payload.decode("utf-8")) if msg.payload else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            _LOGGER.debug("ICI: unparseable payload on %s", topic)
            return

        _LOGGER.debug("ICI message: %s/%s → %s", mac, subtopic, payload)

        if self._loop and self._on_message_callback:
            self._loop.call_soon_threadsafe(
                self._on_message_callback, mac, subtopic, payload
            )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _subscribe_all(self, client: mqtt.Client | None) -> None:
        """Subscribe to all relevant topics for all TNG boxes."""
        if client is None:
            return
        for box in self._boxes:
            mac = box.get("macAddress") or box.get("mac_address", "")
            if not mac:
                continue
            name = box.get("name", "?")
            for subtopic in _SUBSCRIBE_TOPICS:
                full_topic = f"external/toniebox/{mac}/{subtopic}"
                client.subscribe(full_topic, qos=1)
                _LOGGER.debug("ICI subscribed: %s (%s)", full_topic, name)
