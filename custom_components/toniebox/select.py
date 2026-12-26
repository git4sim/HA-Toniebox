"""Select platform — enum settings for Tonieboxes + language select for Content Tonies."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .content_tonie import ContentTonieLanguageSelect
from .device_info import toniebox_device_info, forget_removed_ids

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TbSelectDesc:
    key: str
    name: str
    icon: str
    options: list[str]
    data_key: str         # key in coordinator tb-dict
    api_key: str          # key sent to PATCH API
    feature_required: str = ""
    feature_excluded: str = ""
    default: str = ""


_TB_SELECTS: list[_TbSelectDesc] = [
    # ledLevel — older boxes only (no tngSettings)
    _TbSelectDesc(
        key="led_level",
        name="LED Brightness",
        icon="mdi:led-on",
        options=["on", "off", "dimmed"],
        data_key="led_level",
        api_key="ledLevel",
        feature_excluded="tngSettings",
        default="on",
    ),
    # skippingDirection — applies to boxes WITH tngSettings
    _TbSelectDesc(
        key="skipping_direction",
        name="Ear Direction for Skipping",
        icon="mdi:gesture-tap",
        options=["right", "left"],
        data_key="skipping_direction",
        api_key="skippingDirection",
        feature_required="tngSettings",
        default="right",
    ),
    # tapDirection — older boxes only
    _TbSelectDesc(
        key="tap_direction",
        name="Tap Direction",
        icon="mdi:gesture-tap",
        options=["left", "right"],
        data_key="tap_direction",
        api_key="tapDirection",
        feature_excluded="tngSettings",
        default="left",
    ),
    # ageMode — only on boxes with "ageMode" feature
    _TbSelectDesc(
        key="age_mode",
        name="Age Mode",
        icon="mdi:baby-face-outline",
        options=["1+", "3+"],
        data_key="age_mode",
        api_key="ageMode",
        feature_required="ageMode",
        default="3+",
    ),
    # language — only on boxes with "language" feature
    _TbSelectDesc(
        key="language",
        name="Box Language",
        icon="mdi:translate",
        options=["de", "en", "en-us", "fr"],
        data_key="language",
        api_key="language",
        feature_required="language",
        default="de",
    ),
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list = []

    for hh_id, hh in coordinator.data.get("households", {}).items():
        # Toniebox selects
        for tb_id, tb in hh.get("tonieboxes", {}).items():
            features = tb.get("features", [])
            for desc in _TB_SELECTS:
                if desc.feature_required and desc.feature_required not in features:
                    continue
                if desc.feature_excluded and desc.feature_excluded in features:
                    continue
                entities.append(TonieboxSelect(coordinator, hh_id, tb_id, desc))
            if "sleepTimerAlarm" in features:
                entities.append(TonieboxAlarmToneSelect(coordinator, hh_id, tb_id))

    async_add_entities(entities)

    # ── Content Tonie languages (only Tonies that have a choice) ──────────────
    # Earlier versions gave every Tonie a selector that was disabled by default.
    ent_reg = er.async_get(hass)
    for ct_id, (_, languages) in coordinator.tonie_languages.items():
        entity_id = ent_reg.async_get_entity_id("select", DOMAIN, f"content_{ct_id}_language")
        if not entity_id:
            continue
        if len(languages) < 2:
            ent_reg.async_remove(entity_id)
        elif ent_reg.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            ent_reg.async_update_entity(entity_id, disabled_by=None)

    known_ct_ids: set[tuple[str, str]] = set()

    @callback
    def _async_add_new_select_entities() -> None:
        forget_removed_ids(coordinator, known_ct_ids, "contenttonies", "content_")
        new_entities: list = []
        for hh_id, hh in coordinator.data.get("households", {}).items():
            for ct_id in hh.get("contenttonies", {}):
                _, languages = coordinator.tonie_languages.get(ct_id, (None, []))
                if len(languages) > 1 and (hh_id, ct_id) not in known_ct_ids:
                    known_ct_ids.add((hh_id, ct_id))
                    new_entities.append(ContentTonieLanguageSelect(coordinator, hh_id, ct_id))
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_select_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_select_entities))


# ── Toniebox enum selects ─────────────────────────────────────────────────────

class TonieboxSelect(CoordinatorEntity, SelectEntity):
    """A writable enum setting of a Toniebox."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, hh_id: str, tb_id: str, desc: _TbSelectDesc) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._tb_id = tb_id
        self._desc = desc
        self._attr_unique_id = f"tb_{tb_id}_{desc.key}"
        self._attr_translation_key = desc.key
        self._attr_icon = desc.icon
        self._attr_options = desc.options
        self._optimistic: str | None = None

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

    @callback
    def _handle_coordinator_update(self) -> None:
        self._optimistic = None
        super()._handle_coordinator_update()

    @property
    def current_option(self) -> str | None:
        if self._optimistic is not None:
            return self._optimistic
        val = self._tb.get(self._desc.data_key)
        if val is not None and str(val) in self._desc.options:
            return str(val)
        return self._desc.default if self._desc.default else self._desc.options[0]

    async def async_select_option(self, option: str) -> None:
        self._optimistic = option
        self.async_write_ha_state()
        await self.coordinator.client.patch_toniebox(
            self._hh_id, self._tb_id, {self._desc.api_key: option}
        )
        await self.coordinator.async_request_refresh()


# ── Alarm tone (local setting) ────────────────────────────────────────────────

class TonieboxAlarmToneSelect(CoordinatorEntity, SelectEntity, RestoreEntity):
    """Tone used by the preview button and by sleep timer alarms without a tone."""

    _attr_has_entity_name = True
    _attr_translation_key = "alarm_tone"
    _attr_icon = "mdi:music-note"

    def __init__(self, coordinator, hh_id: str, tb_id: str) -> None:
        super().__init__(coordinator)
        self._hh_id = hh_id
        self._tb_id = tb_id
        self._attr_unique_id = f"tb_{tb_id}_alarm_tone"

    @property
    def device_info(self) -> dict:
        return toniebox_device_info(self.coordinator, self._hh_id, self._tb_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_extra_data()
        # Restore by key: labels depend on the account language.
        if last and (key := last.as_dict().get("tone")):
            self.coordinator.selected_tone[self._tb_id] = key

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        # Unlike the attributes, this is also saved while unavailable.
        return RestoredExtraData({"tone": self.coordinator.alarm_tone_for(self._tb_id)})

    @property
    def _labels(self) -> dict[str, str]:
        """Tone key → unique label."""
        key = self.coordinator.alarm_tone_for(self._tb_id)
        tones = {key: key} | self.coordinator.alarm_tones
        labels = list(tones.values())
        return {
            k: label if labels.count(label) == 1 else f"{label} ({k})"
            for k, label in tones.items()
        }

    @property
    def options(self) -> list[str]:
        return list(self._labels.values())

    @property
    def current_option(self) -> str:
        return self._labels[self.coordinator.alarm_tone_for(self._tb_id)]

    @property
    def extra_state_attributes(self) -> dict:
        return {"tone": self.coordinator.alarm_tone_for(self._tb_id)}

    async def async_select_option(self, option: str) -> None:
        for key, label in self._labels.items():
            if label == option:
                self.coordinator.selected_tone[self._tb_id] = key
        self.async_write_ha_state()
