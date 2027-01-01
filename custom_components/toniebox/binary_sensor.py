"""Binary sensor platform for Toniebox integration."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, TONIEBOX_ONLINE_TIMEOUT_MINUTES, is_tng_box
from .content_tonie import (
    ContentTonieActiveBinarySensor,
    ContentTonieLockBinarySensor,
    ContentTonieTranscodingBinarySensor,
    DiscActiveBinarySensor,
    DiscLockBinarySensor,
)
from .device_info import toniebox_device_info, headphones_device_info, forget_removed_ids


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list = []

    for hh_id, hh in coordinator.data.get("households", {}).items():
        for tb_id, tb in hh.get("tonieboxes", {}).items():
            entities += [
                TonieboxOnlineSensor(coordinator, hh_id, tb_id),
                TonieboxLEDSensor(coordinator, hh_id, tb_id),
                TonieboxOfflineModeSensor(coordinator, hh_id, tb_id),
            ]
            # ICI sensors — TNG boxes only (via real-time push)
            if is_tng_box(tb):
                entities.append(TonieboxChargingSensor(coordinator, hh_id, tb_id))
                entities.append(HeadphonesConnectedSensor(coordinator, hh_id, tb_id))
                entities.append(TonieboxSleepTimerActiveSensor(coordinator, hh_id, tb_id))
                entities.append(TonieboxNewContentSensor(coordinator, hh_id, tb_id))
                if "sleepTimerAlarm" in tb.get("features", []):
                    entities.append(TonieboxAlarmSensor(coordinator, hh_id, tb_id))
    # ── Content Tonie binary sensors ─────────────────────────────────────────
    for hh_id, hh in coordinator.data.get("households", {}).items():
        for ct_id in hh.get("contenttonies", {}):
            entities += [
                ContentTonieActiveBinarySensor(coordinator, hh_id, ct_id),
                ContentTonieLockBinarySensor(coordinator, hh_id, ct_id),
                ContentTonieTranscodingBinarySensor(coordinator, hh_id, ct_id),
            ]
        for disc_id in hh.get("discs", {}):
            entities += [
                DiscActiveBinarySensor(coordinator, hh_id, disc_id),
                DiscLockBinarySensor(coordinator, hh_id, disc_id),
            ]

    async_add_entities(entities)

    # ── Dynamic registration for Content Tonies and Discs ────────────────────
    known_ct_ids: set[tuple[str, str]] = set()
    known_disc_ids: set[tuple[str, str]] = set()
    for hh_id, hh in coordinator.data.get("households", {}).items():
        for ct_id in hh.get("contenttonies", {}):
            known_ct_ids.add((hh_id, ct_id))
        for disc_id in hh.get("discs", {}):
            known_disc_ids.add((hh_id, disc_id))

    @callback
    def _async_add_new_binary_sensor_entities() -> None:
        forget_removed_ids(coordinator, known_ct_ids, "contenttonies", "content_")
        forget_removed_ids(coordinator, known_disc_ids, "discs", "disc_")
        new_entities: list = []
        for hh_id, hh in coordinator.data.get("households", {}).items():
            for ct_id in hh.get("contenttonies", {}):
                if (hh_id, ct_id) not in known_ct_ids:
                    known_ct_ids.add((hh_id, ct_id))
                    new_entities += [
                        ContentTonieActiveBinarySensor(coordinator, hh_id, ct_id),
                        ContentTonieLockBinarySensor(coordinator, hh_id, ct_id),
                        ContentTonieTranscodingBinarySensor(coordinator, hh_id, ct_id),
                    ]
            for disc_id in hh.get("discs", {}):
                if (hh_id, disc_id) not in known_disc_ids:
                    known_disc_ids.add((hh_id, disc_id))
                    new_entities += [
                        DiscActiveBinarySensor(coordinator, hh_id, disc_id),
                        DiscLockBinarySensor(coordinator, hh_id, disc_id),
                    ]
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_binary_sensor_entities))


# ── Toniebox binary sensors ───────────────────────────────────────────────────

class _TbBin(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._tb_id = tb_id

    @property
    def _tb(self) -> dict:
        return (
            self.coordinator.data
            .get("households", {}).get(self._hh_id, {})
            .get("tonieboxes", {}).get(self._tb_id, {})
        )

    @property
    def device_info(self) -> dict:
        return toniebox_device_info(self.coordinator, self._hh_id, self._tb_id)


class TonieboxOnlineSensor(_TbBin):
    """Binary sensor that reflects the Toniebox online state.

    For TNG boxes with ICI, online_state is updated in real-time via MQTT push.
    For classic boxes, falls back to last_seen timestamp comparison.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:wifi"

    _attr_translation_key = "online"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_online"

    @property
    def is_on(self) -> bool:
        # ICI provides reliable real-time state for TNG boxes
        online_state = self._tb.get("online_state")
        if online_state in ("connected", "offline"):
            return online_state == "connected"

        # Fallback: last_seen timestamp for classic boxes or when ICI is unavailable
        last_seen = self._tb.get("last_seen")
        if not last_seen:
            return False
        try:
            if isinstance(last_seen, (int, float)):
                ts = datetime.fromtimestamp(last_seen, tz=timezone.utc)
            else:
                ts = datetime.fromisoformat(str(last_seen))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
            cutoff = datetime.now(timezone.utc) - timedelta(
                minutes=TONIEBOX_ONLINE_TIMEOUT_MINUTES
            )
            return ts > cutoff
        except (ValueError, TypeError, OSError):
            return False


class TonieboxLEDSensor(_TbBin):
    _attr_icon = "mdi:led-on"
    _attr_translation_key = "led_active"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_led_binary"

    @property
    def is_on(self) -> bool:
        return self._tb.get("led", True)


class TonieboxOfflineModeSensor(_TbBin):
    """Whether the box is in offline mode (read-only, set on the box itself)."""

    _attr_icon = "mdi:cloud-off-outline"
    _attr_translation_key = "offline_mode"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_offline_mode"

    @property
    def is_on(self) -> bool:
        return bool(self._tb.get("offline_mode", False))


class TonieboxChargingSensor(_TbBin):
    """Whether a TNG Toniebox is currently charging (via ICI real-time push)."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_icon = "mdi:battery-charging"
    _attr_translation_key = "charging"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_charging"

    @property
    def is_on(self) -> bool | None:
        battery = self._tb.get("battery")
        if isinstance(battery, dict):
            return battery.get("status") == "charging"
        return None


class TonieboxSleepTimerActiveSensor(_TbBin):
    """Whether a sleep timer is currently running on a TNG Toniebox (via ICI)."""

    _attr_icon = "mdi:timer-outline"
    _attr_translation_key = "sleeptimer_active"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_sleeptimer_active"

    @property
    def is_on(self) -> bool:
        timer = self._tb.get("sleep_timer")
        return isinstance(timer, dict) and timer.get("state") == "on"

    @property
    def extra_state_attributes(self):
        timer = self._tb.get("sleep_timer") or {}
        until = timer.get("until")
        sleep_until = None
        if timer.get("state") == "on" and isinstance(until, (int, float)):
            sleep_until = datetime.fromtimestamp(until, tz=timezone.utc).isoformat()
        return {"sleep_until": sleep_until, "duration_seconds": timer.get("duration"), "alarm": timer.get("alarm")}


class TonieboxNewContentSensor(_TbBin):
    """Whether the Tonie on the box has newer content than what is playing."""

    _attr_icon = "mdi:update"
    _attr_translation_key = "new_content"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_new_content"

    @property
    def is_on(self) -> bool:
        fresh = self._tb.get("fresh_tonie")
        placed = (self._tb.get("placement") or {}).get("tonie") or {}
        return bool(fresh) and fresh == placed.get("id")


class TonieboxAlarmSensor(_TbBin):
    """Whether an alarm or alarm preview is sounding on the box right now."""

    _attr_icon = "mdi:alarm-bell"
    _attr_translation_key = "alarm_sounding"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_alarm_sounding"

    @property
    def is_on(self) -> bool:
        return bool(self._tb.get("alarm_tone"))


class HeadphonesConnectedSensor(_TbBin):
    """Whether headphones are connected to a TNG Toniebox (via ICI)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:headphones"
    _attr_translation_key = "headphones_connected"

    def __init__(self, coordinator, hh_id, tb_id):
        super().__init__(coordinator, hh_id, tb_id)
        self._attr_unique_id = f"tb_{tb_id}_headphones_connected"

    @property
    def device_info(self) -> dict:
        return headphones_device_info(self.coordinator, self._hh_id, self._tb_id)

    @property
    def is_on(self) -> bool | None:
        hp = self._tb.get("headphones")
        if not isinstance(hp, dict):
            return False
        return len(hp.get("connected", [])) > 0

    @property
    def extra_state_attributes(self):
        hp = self._tb.get("headphones")
        if not isinstance(hp, dict):
            return {}
        connected = hp.get("connected", [])
        if connected and isinstance(connected[0], dict):
            return {"type": connected[0].get("type")}
        return {}
