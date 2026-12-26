"""Button platform — buttons on their respective devices."""
from __future__ import annotations

from dataclasses import dataclass, field
from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, is_tng_box
from .content_tonie import ContentTonieTuneRemoveButton
from .device_info import creative_tonie_device_info, toniebox_device_info, household_device_info, forget_removed_ids


@dataclass
class _BtnDesc(ButtonEntityDescription):
    action: str = ""
    args: dict = field(default_factory=dict)
    disabled_default: bool = False


_TONIE_BUTTONS = [
    _BtnDesc(key="clear",         name="Clear All Chapters",  translation_key="clear_chapters",  icon="mdi:delete-sweep",               action="clear", disabled_default=True),
    _BtnDesc(key="sort_title",    name="Sort by Title",        translation_key="sort_by_title",    icon="mdi:sort-alphabetical-ascending", action="sort", args={"sort_by": "title"}),
    _BtnDesc(key="sort_filename", name="Sort by Filename",     translation_key="sort_by_filename", icon="mdi:sort-variant",               action="sort", args={"sort_by": "filename"}),
    _BtnDesc(key="sort_date",     name="Sort by Date",         translation_key="sort_by_date",     icon="mdi:sort-calendar-ascending",    action="sort", args={"sort_by": "date"}),
    _BtnDesc(key="sort_random",   name="Shuffle Chapters",     translation_key="sort_by_random",   icon="mdi:shuffle",                    action="sort", args={"sort_by": "random"}),
    _BtnDesc(key="refresh",       name="Refresh",              translation_key="refresh",          icon="mdi:refresh",                    action="refresh"),
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list = []

    for hh_id, hh in coordinator.data.get("households", {}).items():
        # Household-level: global refresh button
        entities.append(HouseholdRefreshButton(coordinator, hh_id))

        # Per Creative Tonie: sort + clear + refresh buttons
        for t_id in hh.get("creativetonies", {}):
            for desc in _TONIE_BUTTONS:
                entities.append(CreativeTonieButton(coordinator, hh_id, t_id, desc))

        # Per Toniebox: refresh + reset buttons
        for tb_id, tb in hh.get("tonieboxes", {}).items():
            entities.append(TonieboxRefreshButton(coordinator, hh_id, tb_id))
            entities.append(TonieboxResetButton(coordinator, hh_id, tb_id))
            if is_tng_box(tb):
                entities.append(TonieboxRestartButton(coordinator, hh_id, tb_id))
                if "sleepTimerAlarm" in tb.get("features", []):
                    entities.append(TonieboxPreviewAlarmButton(coordinator, hh_id, tb_id))
                    entities.append(TonieboxStopPreviewButton(coordinator, hh_id, tb_id))

    # ── Content Tonie buttons ─────────────────────────────────────────────────
    for hh_id, hh in coordinator.data.get("households", {}).items():
        for ct_id in hh.get("contenttonies", {}):
            entities.append(ContentTonieTuneRemoveButton(coordinator, hh_id, ct_id))

    async_add_entities(entities)

    # ── Dynamic registration for Content Tonies ───────────────────────────────
    known_ct_ids: set[tuple[str, str]] = set()
    for hh_id, hh in coordinator.data.get("households", {}).items():
        for ct_id in hh.get("contenttonies", {}):
            known_ct_ids.add((hh_id, ct_id))

    @callback
    def _async_add_new_button_entities() -> None:
        forget_removed_ids(coordinator, known_ct_ids, "contenttonies", "content_")
        new_entities: list = []
        for hh_id, hh in coordinator.data.get("households", {}).items():
            for ct_id in hh.get("contenttonies", {}):
                if (hh_id, ct_id) not in known_ct_ids:
                    known_ct_ids.add((hh_id, ct_id))
                    new_entities.append(ContentTonieTuneRemoveButton(coordinator, hh_id, ct_id))
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_button_entities))


# ── Household refresh button (on Hub device) ──────────────────────────────────

class HouseholdRefreshButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "refresh_all"
    _attr_icon = "mdi:cloud-sync"

    def __init__(self, coordinator, hh_id: str) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._attr_unique_id = f"hh_{hh_id}_refresh"

    @property
    def device_info(self) -> dict:
        return household_device_info(self.coordinator, self._hh_id)

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


# ── Creative Tonie buttons ────────────────────────────────────────────────────

class CreativeTonieButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, hh_id: str, t_id: str, desc: _BtnDesc) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._t_id = t_id
        self.entity_description = desc
        self._attr_unique_id = f"ct_{t_id}_btn_{desc.key}"
        if desc.disabled_default:
            self._attr_entity_registry_enabled_default = False

    @property
    def device_info(self) -> dict:
        return creative_tonie_device_info(self.coordinator, self._hh_id, self._t_id)

    async def async_press(self) -> None:
        client = self.coordinator.client
        action = self.entity_description.action
        if action == "clear":
            await client.clear_chapters(self._hh_id, self._t_id)
        elif action == "sort":
            await client.sort_chapters(self._hh_id, self._t_id, self.entity_description.args.get("sort_by", "title"))
        await self.coordinator.async_request_refresh()


# ── Toniebox refresh button ───────────────────────────────────────────────────

class TonieboxRefreshButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator, hh_id: str, tb_id: str) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._tb_id = tb_id
        self._attr_unique_id = f"tb_{tb_id}_btn_refresh"

    @property
    def device_info(self) -> dict:
        return toniebox_device_info(self.coordinator, self._hh_id, self._tb_id)

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


# ── Toniebox settings reset button ────────────────────────────────────────────

class TonieboxResetButton(CoordinatorEntity, ButtonEntity):
    """Resets all Toniebox settings to factory defaults (except name & language)."""
    _attr_has_entity_name = True
    _attr_translation_key = "factory_reset"
    _attr_icon = "mdi:restore"
    _attr_entity_registry_enabled_default = False  # deliberately hidden by default — destructive action

    def __init__(self, coordinator, hh_id: str, tb_id: str) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._tb_id = tb_id
        self._attr_unique_id = f"tb_{tb_id}_btn_reset"

    @property
    def device_info(self) -> dict:
        return toniebox_device_info(self.coordinator, self._hh_id, self._tb_id)

    async def async_press(self) -> None:
        await self.coordinator.client.patch_toniebox(
            self._hh_id, self._tb_id, {"reset": True}
        )
        await self.coordinator.async_request_refresh()


# ── Toniebox 2 live buttons ───────────────────────────────────────────────────

class _LiveButton(CoordinatorEntity, ButtonEntity):
    """Button that sends a live command to a Toniebox 2."""
    _attr_has_entity_name = True

    def __init__(self, coordinator, hh_id: str, tb_id: str) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._tb_id = tb_id
        self._attr_unique_id = f"tb_{tb_id}_btn_{self._attr_translation_key}"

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

    def _send(self) -> bool:
        raise NotImplementedError

    async def async_press(self) -> None:
        if not self._send():
            raise HomeAssistantError("No live connection to the Tonie Cloud")


class TonieboxRestartButton(_LiveButton):
    """Start the Tonie from the beginning, loading any newer content."""
    _attr_translation_key = "restart_playback"
    _attr_icon = "mdi:restart"

    def _send(self) -> bool:
        return self.coordinator.ici_restart_playback(self._tb)


class TonieboxPreviewAlarmButton(_LiveButton):
    """Play the picked alarm tone on the box."""
    _attr_translation_key = "preview_alarm"
    _attr_icon = "mdi:alarm-note"

    def _send(self) -> bool:
        return self.coordinator.ici_preview_alarm(self._tb_id, self._tb.get("mac_address") or "")


class TonieboxStopPreviewButton(_LiveButton):
    """Stop a running alarm preview."""
    _attr_translation_key = "stop_alarm_preview"
    _attr_icon = "mdi:alarm-note-off"

    def _send(self) -> bool:
        return self.coordinator.ici_stop_alarm_preview(self._tb.get("mac_address") or "")
