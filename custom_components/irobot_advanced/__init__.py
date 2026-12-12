"""The iRobot Advanced integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_APP_ID,
    CONF_ENABLE_CLOUD,
    DEFAULT_APP_ID,
    DOMAIN,
    SERVICE_CLEAN_ROOMS,
    SERVICE_EMPTY_BIN,
    SERVICE_GET_LIVE_CONFIG,
    SERVICE_LOCATE,
    SERVICE_REFRESH_MAPS,
    SERVICE_SET_SCHEDULE,
    WEEKDAYS,
)
from .coordinator import IRobotCoordinator
from .frontend import async_register_frontend, async_remove_frontend
from .log_buffer import async_setup_log_capture, async_teardown_log_capture
from .schedule import (
    ScheduleSlot,
    build_legacy,
    build_v2,
    has_room_targeting,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.VACUUM,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.CAMERA,
    Platform.IMAGE,
]

CLEAN_ROOMS_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_ids,
        vol.Required("regions"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("pmap_id"): cv.string,
        vol.Optional("two_pass", default=False): cv.boolean,
    }
)

SET_SCHEDULE_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_ids,
        vol.Optional("use_v2", default=False): cv.boolean,
        vol.Required("schedule"): vol.All(
            cv.ensure_list,
            [
                vol.Schema(
                    {
                        vol.Required("day"): vol.In(WEEKDAYS),
                        vol.Required("enabled"): cv.boolean,
                        vol.Optional("hour", default=10): vol.All(int, vol.Range(0, 23)),
                        vol.Optional("minute", default=0): vol.All(int, vol.Range(0, 59)),
                        vol.Optional("pmap_id"): cv.string,
                        vol.Optional("regions", default=list): vol.All(
                            cv.ensure_list, [cv.string]
                        ),
                    }
                )
            ],
        ),
    }
)

SIMPLE_SCHEMA = vol.Schema({vol.Required("entity_id"): cv.entity_ids})


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old config entries forward.

    v1 -> v2: cloud access used a manually captured bearer token. That
    mechanism is gone -- the integration now signs in with the account email
    and password and refreshes on its own. The token is dropped and cloud
    features are switched off; local control is unaffected, and the user can
    re-enable the cloud from the options flow at any time.
    """
    if entry.version > 2:
        # Downgraded from a newer release -- refuse rather than corrupt data.
        return False

    if entry.version == 1:
        data = dict(entry.data)
        had_token = bool(data.pop("cloud_token", None))
        data.pop("cloud_base", None)
        data[CONF_ENABLE_CLOUD] = False
        data.setdefault(CONF_APP_ID, DEFAULT_APP_ID)

        hass.config_entries.async_update_entry(entry, data=data, version=2)

        if had_token:
            _LOGGER.warning(
                "%s: the stored cloud token was discarded. Cloud features now "
                "use your iRobot account sign-in -- re-enable them from the "
                "integration options to restore maps and snapshots",
                entry.title,
            )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one robot."""
    # Start capturing logs before anything else so setup-time errors (e.g. a
    # robot that won't connect) are included in the diagnostics download.
    async_setup_log_capture(hass)

    coordinator = IRobotCoordinator(hass, entry)

    try:
        await coordinator.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(f"Cannot reach robot at {coordinator.host}") from err

    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_frontend(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _async_register_services(hass)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator: IRobotCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_stop()
        if not hass.data[DOMAIN]:
            async_remove_frontend(hass)
            async_teardown_log_capture(hass)
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_CLEAN_ROOMS):
        return

    def _coordinators_for(call: ServiceCall) -> list[IRobotCoordinator]:
        registry = er.async_get(hass)
        found: list[IRobotCoordinator] = []
        for entity_id in call.data["entity_id"]:
            entry = registry.async_get(entity_id)
            if entry and entry.config_entry_id in hass.data.get(DOMAIN, {}):
                found.append(hass.data[DOMAIN][entry.config_entry_id])
        return found

    async def _clean_rooms(call: ServiceCall) -> None:
        for coordinator in _coordinators_for(call):
            pmap_id = call.data.get("pmap_id")
            if not pmap_id:
                known = coordinator.regions
                pmap_id = known[0]["pmap_id"] if known else None
            if not pmap_id:
                _LOGGER.error("No pmap_id known -- enable cloud access or pass one")
                continue
            regions = [
                {"region_id": str(rid), "type": "rid"} for rid in call.data["regions"]
            ]
            # The app sends the map's user version with room cleans; robots
            # with several maps can ignore a command without it.
            pmap = next(
                (p for p in coordinator.pmaps if (p.get("pmap_id") or p.get("id")) == pmap_id),
                {},
            )
            coordinator.local.clean_regions(
                pmap_id, regions, user_pmapv_id=pmap.get("user_pmapv_id")
            )

    async def _set_schedule(call: ServiceCall) -> None:
        slots = [
            ScheduleSlot(
                day=item["day"],
                enabled=item["enabled"],
                hour=item.get("hour", 10),
                minute=item.get("minute", 0),
                pmap_id=item.get("pmap_id"),
                regions=[str(r) for r in item.get("regions", [])],
            )
            for item in call.data["schedule"]
        ]
        # Room targeting needs v2; without it, prefer the universally accepted
        # legacy format. The service can force v2 explicitly.
        use_v2 = call.data.get("use_v2") or has_room_targeting(slots)
        for coordinator in _coordinators_for(call):
            if use_v2:
                coordinator.local.set_preference(cleanSchedule2=build_v2(slots))
            else:
                coordinator.local.set_preference(cleanSchedule=build_legacy(slots))

    async def _empty_bin(call: ServiceCall) -> None:
        for coordinator in _coordinators_for(call):
            coordinator.local.send_command("evac")

    async def _locate(call: ServiceCall) -> None:
        for coordinator in _coordinators_for(call):
            coordinator.local.send_command("find")

    async def _refresh_maps(call: ServiceCall) -> None:
        for coordinator in _coordinators_for(call):
            await coordinator.async_refresh_maps()

    async def _get_live_config(call: ServiceCall) -> ServiceResponse:
        """Resolve KVS viewer config so an external tool can open the stream."""
        results: dict[str, Any] = {}
        for coordinator in _coordinators_for(call):
            if coordinator.live_view is None:
                results[coordinator.blid] = {"error": "cloud access not enabled"}
                continue
            config = await coordinator.live_view.async_get_go2rtc_config()
            results[coordinator.blid] = config or {"error": "live view unavailable"}
        return {"robots": results}

    hass.services.async_register(DOMAIN, SERVICE_CLEAN_ROOMS, _clean_rooms, CLEAN_ROOMS_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_SCHEDULE, _set_schedule, SET_SCHEDULE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_EMPTY_BIN, _empty_bin, SIMPLE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_LOCATE, _locate, SIMPLE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_REFRESH_MAPS, _refresh_maps, SIMPLE_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_LIVE_CONFIG,
        _get_live_config,
        SIMPLE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
