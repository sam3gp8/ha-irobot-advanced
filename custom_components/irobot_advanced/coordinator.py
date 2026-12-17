"""Update coordinator: local push + cloud poll."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .auth import InvalidCredentialsError, IRobotAuth
from .cloud_client import CloudAuthError, IRobotCloudClient
from .const import (
    CONF_APP_ID,
    CONF_BLID,
    CONF_CLOUD_PASSWORD,
    CONF_CLOUD_USERNAME,
    CONF_COUNTRY,
    CONF_ENABLE_CLOUD,
    CONF_ROBOT_PASSWORD,
    DEFAULT_APP_ID,
    DOMAIN,
)
from .live_view import LiveViewSession
from .local_client import RoombaLocalClient, async_discover
from .map_cache import MapCache

_LOGGER = logging.getLogger(__name__)

CLOUD_INTERVAL = timedelta(minutes=15)


class IRobotCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Owns the local MQTT session and periodically refreshes cloud data."""

    @staticmethod
    def _shared_auth(hass: HomeAssistant, options: dict) -> IRobotAuth:
        """One login per account, not one per robot.

        Three robots on the same account share a single set of STS
        credentials and a single refresh cycle.
        """
        registry: dict[str, IRobotAuth] = hass.data.setdefault(f"{DOMAIN}_auth", {})
        key = options[CONF_CLOUD_USERNAME].strip().lower()
        auth = registry.get(key)
        if auth is None or auth._password != options[CONF_CLOUD_PASSWORD]:
            auth = IRobotAuth(
                session=async_get_clientsession(hass),
                username=options[CONF_CLOUD_USERNAME],
                password=options[CONF_CLOUD_PASSWORD],
                country_code=options.get(CONF_COUNTRY, "US"),
                app_id=options.get(CONF_APP_ID) or DEFAULT_APP_ID,
            )
            registry[key] = auth
        return auth

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.data[CONF_BLID]}",
            update_interval=CLOUD_INTERVAL,
        )
        self.entry = entry
        self.blid: str = entry.data[CONF_BLID]
        self.host: str = entry.data["host"]

        self.local = RoombaLocalClient(
            host=self.host,
            blid=self.blid,
            password=entry.data[CONF_ROBOT_PASSWORD],
            on_state=self._handle_local_state,
            on_position=self._handle_position,
            on_auth_failed=self._handle_local_auth_failed,
        )
        # Outcome of the last automatic local-credentials check (no secrets).
        self.local_recovery: dict[str, Any] | None = None
        self._recovery_task: asyncio.Task | None = None
        self._last_recovery = 0.0

        self.auth: IRobotAuth | None = None
        self.cloud: IRobotCloudClient | None = None
        self.live_view: LiveViewSession | None = None
        options = {**entry.data, **entry.options}
        if options.get(CONF_ENABLE_CLOUD) and options.get(CONF_CLOUD_USERNAME):
            self.auth = self._shared_auth(hass, options)
            session = async_get_clientsession(hass)
            self.cloud = IRobotCloudClient(session, self.auth)
            self.live_view = LiveViewSession(session, self.blid, self.auth)

        self.position: dict[str, Any] = {}
        self.pmaps: list[dict[str, Any]] = []
        self.pmap_details: dict[str, dict[str, Any]] = {}
        # Full UMF geometry per map, keyed by pmap id. Fetched separately from
        # ``active_pmapv_details`` (which carries room names but, as far as we
        # know, not their outlines) and only again when the active version
        # changes, since the payload is large.
        self.pmap_umf: dict[str, dict[str, Any]] = {}
        self._pmap_umf_version: dict[str, str] = {}
        self.pmap_umf_status: dict[str, str] = {}
        # Last good copy of every map, kept in HA storage so the map and rooms
        # survive the cloud going away. Loaded in async_start.
        self.map_cache = MapCache(hass, self.blid)
        self.missions: list[dict[str, Any]] = []
        self.obstacles: list[dict[str, Any]] = []
        self.cloud_error: str | None = None
        self._last_omap_spatial: dict[str, Any] | None = None
        # Set up without waiting on the cloud: the first refresh is local only
        # and the cloud is fetched in the background once entities exist.
        self._skip_cloud_once = True

    # ------------------------------------------------------------------ setup

    async def async_start(self) -> None:
        await self._async_load_map_cache()
        await self.local.async_connect()

    async def _async_load_map_cache(self) -> None:
        """Fill the map state from the saved copy before the cloud is asked."""
        cache = await self.map_cache.async_load()
        self.pmaps = list(cache["pmaps"])
        for pmap_id, saved in cache["maps"].items():
            if saved.get("details"):
                self.pmap_details[pmap_id] = saved["details"]
            if saved.get("umf"):
                self.pmap_umf[pmap_id] = saved["umf"]
                if saved.get("umf_version"):
                    self._pmap_umf_version[pmap_id] = str(saved["umf_version"])
                self.pmap_umf_status[pmap_id] = "saved copy"
        if cache["maps"]:
            _LOGGER.debug(
                "Loaded %d saved map(s) for %s", len(cache["maps"]), self.blid
            )

    async def async_stop(self) -> None:
        await self.local.async_disconnect()

    # ------------------------------------------------------------- local push

    def _handle_local_state(self, state: dict[str, Any]) -> None:
        # Not async_set_updated_data: that also restarts the cloud refresh
        # timer, and the robot pushes far more often than every 15 minutes, so
        # the cloud refresh (maps, missions, token renewal) would never run.
        self.data = state
        self.async_update_listeners()

    def _handle_position(self, payload: dict[str, Any]) -> None:
        pose = payload.get("pose") or payload
        self.position = {
            "x": pose.get("point", {}).get("x", pose.get("x")),
            "y": pose.get("point", {}).get("y", pose.get("y")),
            "theta": pose.get("theta"),
        }
        self.async_update_listeners()

    # ------------------------------------------------------- room cleaning

    def map_version(self, pmap_id: str) -> str | None:
        """The map version the robot itself holds, else the cloud's user version.

        The robot reports ``pmaps: [{pmap_id: version}]``; a room clean naming a
        different version than the robot's is ignored.
        """
        for item in self.reported.get("pmaps") or []:
            if isinstance(item, dict) and pmap_id in item:
                return str(item[pmap_id])
        pmap = next(
            (p for p in self.pmaps if (p.get("pmap_id") or p.get("id")) == pmap_id), {}
        )
        version = pmap.get("user_pmapv_id") or pmap.get("active_pmapv_id")
        return str(version) if version else None

    async def async_clean_rooms(self, pmap_id: str, region_ids: list[str]) -> None:
        """Start a room clean, ending a mission the robot is still holding first.

        After a Dock press mid-run the robot sits at ``cycle: clean`` /
        ``phase: charge``: the old mission is still open and a new ``start``
        is ignored. A ``stop`` closes it.
        """
        mission = self.mission
        if mission.get("cycle") not in (None, "none") and mission.get("phase") in (
            "charge",
            "stop",
            "pause",
            "hmUsrDock",
            "dockend",
        ):
            self.local.send_command("stop")
            await asyncio.sleep(2)
        self.local.clean_regions(
            pmap_id,
            [{"region_id": str(rid), "type": "rid"} for rid in region_ids],
            user_pmapv_id=self.map_version(pmap_id),
        )

    # ------------------------------------------------- local auth self-heal

    def _handle_local_auth_failed(self, rc: int) -> None:
        """The robot refused our BLID/password. Find out why, at most every 10 min."""
        if self._recovery_task is not None and not self._recovery_task.done():
            return
        if time.monotonic() - self._last_recovery < 600:
            return
        self._last_recovery = time.monotonic()
        self._recovery_task = self.hass.async_create_background_task(
            self._async_recover_local_auth(rc), f"{DOMAIN}_local_auth_{self.blid}"
        )

    async def _async_recover_local_auth(self, rc: int) -> None:
        """Re-check the robot's address on the LAN and its password in the cloud.

        A refused login means either the robot's local password changed (it
        rotates after a factory reset or re-provisioning, and the cloud login
        response always carries the current one) or the saved IP now belongs to
        a different robot. Either is fixed by updating the entry, which reloads
        the integration with the new values.
        """
        result: dict[str, Any] = {"rc": rc, "time": time.time()}
        new_data: dict[str, Any] = {}

        try:
            found = await async_discover()
        except OSError as err:
            found = []
            result["discovery_error"] = type(err).__name__
        ours = next((r for r in found if r.get("blid") == self.blid), None)
        result["robots_on_lan"] = len(found)
        result["found_on_lan"] = ours is not None
        if ours and ours.get("ip"):
            result["ip_matches"] = ours["ip"] == self.host
            if ours["ip"] != self.host:
                new_data["host"] = ours["ip"]
        result["saved_ip_is_other_robot"] = any(
            r.get("ip") == self.host and r.get("blid") != self.blid for r in found
        )

        if self.auth is not None:
            try:
                await self.auth.async_login()  # fresh robot list
                info = self.auth.robots.get(self.blid) or {}
                result["cloud_has_robot"] = bool(info)
                password = info.get("password") or info.get("robot_password")
                if password:
                    result["password_matches_cloud"] = (
                        password == self.entry.data[CONF_ROBOT_PASSWORD]
                    )
                    if password != self.entry.data[CONF_ROBOT_PASSWORD]:
                        new_data[CONF_ROBOT_PASSWORD] = password
                else:
                    result["cloud_password_present"] = False
            except Exception as err:  # never let the self-heal raise
                result["cloud_error"] = type(err).__name__

        result["fixed"] = sorted(k if k == "host" else "robot_password" for k in new_data)
        self.local_recovery = result
        if new_data:
            _LOGGER.warning(
                "%s: local login was refused; updating %s from %s and reloading",
                self.robot_name,
                " and ".join(result["fixed"]),
                "the LAN and the iRobot cloud" if len(new_data) > 1
                else "the LAN" if "host" in new_data else "the iRobot cloud",
            )
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, **new_data}
            )
        else:
            _LOGGER.error(
                "%s: local login was refused and no newer address or password "
                "was found (%s). Close the iRobot app, check no other Roomba "
                "integration uses this robot, or re-run the password exchange",
                self.robot_name,
                ", ".join(f"{k}={v}" for k, v in result.items() if k != "time"),
            )

    # ------------------------------------------------------------ cloud poll

    async def _async_update_data(self) -> dict[str, Any]:
        """Refresh cloud-only data. Local state arrives out-of-band via push."""
        if self._skip_cloud_once:
            self._skip_cloud_once = False
        elif self.cloud is not None:
            try:
                await self._async_refresh_cloud()
                self.cloud_error = None
            except InvalidCredentialsError as err:
                # Password changed on the account -- ask the user to re-enter it
                # rather than silently degrading.
                raise ConfigEntryAuthFailed(str(err)) from err
            except CloudAuthError as err:
                self.cloud_error = str(err)
                _LOGGER.warning("Cloud auth failed for %s: %s", self.blid, err)
            except (aiohttp.ClientError, TimeoutError) as err:
                self.cloud_error = str(err)
                _LOGGER.debug("Cloud refresh failed for %s: %s", self.blid, err)

        return self.local.state or self.data or {}

    async def _async_refresh_cloud(self) -> None:
        assert self.cloud is not None
        pmaps = await self.cloud.async_get_pmaps(self.blid)
        if pmaps:
            # Keep saved maps the cloud stopped listing; cloud copies win.
            fresh = {p.get("pmap_id") or p.get("id") for p in pmaps}
            self.pmaps = list(pmaps) + [
                p for p in self.pmaps if (p.get("pmap_id") or p.get("id")) not in fresh
            ]
        # An empty answer is not a reason to forget the saved maps.

        for pmap in pmaps or []:
            pmap_id = pmap.get("pmap_id") or pmap.get("id")
            if not pmap_id:
                continue
            # Real pmap shape carries the active version inline; the details may
            # already include regions. Fall back to the versioned UMF endpoint
            # only if we still have no detail.
            detail = pmap.get("active_pmapv_details")
            versions = [
                str(v)
                for v in (
                    pmap.get("active_pmapv_id"),
                    pmap.get("user_pmapv_id"),
                    pmap.get("robot_pmapv_id"),
                )
                if v
            ]
            if versions:
                await self._async_refresh_umf(pmap_id, list(dict.fromkeys(versions)))
            if not detail:
                detail = self.pmap_umf.get(pmap_id)
            if detail:
                self.pmap_details[pmap_id] = detail

        await self._async_save_maps()

        self.missions = await self.cloud.async_get_mission_history(self.blid)
        self.obstacles = await self.cloud.async_get_obstacle_snapshots(self.blid)
        # Keep the last omap spatial sample for diagnostics field-name capture.
        self._last_omap_spatial = getattr(
            self.cloud, "last_omap_spatial", None
        )

    async def _async_refresh_umf(self, pmap_id: str, versions: list[str]) -> None:
        """Fetch the map's UMF geometry when its version has changed.

        The active version 404s on some maps (seen on a j9 in 0.7.1), so the
        user and robot versions are tried after it.
        """
        assert self.cloud is not None
        if self._pmap_umf_version.get(pmap_id) in versions and pmap_id in self.pmap_umf:
            self.pmap_umf_status[pmap_id] = "ok (saved copy is current)"
            return
        errors = []
        for version in versions:
            try:
                umf = await self.cloud.async_get_pmap_umf(self.blid, pmap_id, version)
            except Exception as err:  # keep the rest of the refresh going
                status = getattr(err, "status", None)
                errors.append(f"{type(err).__name__}{f' {status}' if status else ''}")
                _LOGGER.debug("UMF fetch failed for %s@%s: %s", pmap_id, version, err)
                continue
            if isinstance(umf, dict) and umf:
                self.pmap_umf[pmap_id] = umf
                self._pmap_umf_version[pmap_id] = version
                rank = versions.index(version) + 1
                self.pmap_umf_status[pmap_id] = "ok" if rank == 1 else f"ok (version {rank})"
                return
            errors.append(f"empty {type(umf).__name__}")
        status = "error: " + "; ".join(errors)
        if pmap_id in self.pmap_umf:
            status += "; using saved copy"
        self.pmap_umf_status[pmap_id] = status

    async def _async_save_maps(self) -> None:
        """Write anything new to the local map copy. Never raises."""
        try:
            await self.map_cache.async_update(
                self.pmaps, self.pmap_details, self.pmap_umf, self._pmap_umf_version
            )
        except Exception as err:
            _LOGGER.warning("Could not save the local map copy: %s", err)

    @property
    def robot_pmap_ids(self) -> list[str]:
        """Maps the robot itself holds (``pmaps: [{id: version}]``)."""
        return [
            str(k)
            for item in self.reported.get("pmaps") or []
            if isinstance(item, dict)
            for k in item
        ]

    @property
    def primary_pmap_id(self) -> str | None:
        """The map the robot is on, else the first whose geometry loaded."""
        for pmap_id in self.robot_pmap_ids:
            if self.pmap_umf.get(pmap_id):
                return pmap_id
        for pmap in self.pmaps:
            pmap_id = pmap.get("pmap_id") or pmap.get("id")
            if self.pmap_umf.get(pmap_id):
                return pmap_id
        return None

    @property
    def primary_umf(self) -> dict[str, Any] | None:
        pmap_id = self.primary_pmap_id
        return self.pmap_umf.get(pmap_id) if pmap_id else None

    async def async_refresh_maps(self) -> None:
        if self.cloud is None:
            raise RuntimeError("Cloud access is not enabled for this robot")
        await self._async_refresh_cloud()
        self.async_update_listeners()

    # ---------------------------------------------------------------- helpers

    @property
    def reported(self) -> dict[str, Any]:
        return self.data or {}

    @property
    def mission(self) -> dict[str, Any]:
        return self.reported.get("cleanMissionStatus", {}) or {}

    @property
    def robot_name(self) -> str:
        """The robot's own name.

        Deliberately NOT called `name` -- DataUpdateCoordinator assigns
        `self.name` in its constructor, so a read-only `name` property here
        breaks setup with "property has no setter".
        """
        return self.reported.get("name") or f"Roomba {self.blid[-6:]}"

    @property
    def sku(self) -> str | None:
        return self.reported.get("sku")

    @property
    def regions(self) -> list[dict[str, Any]]:
        """Flatten every named region across all known maps."""
        out: list[dict[str, Any]] = []
        # Rooms on maps the robot no longer holds can't be cleaned; the cloud
        # keeps old maps (a j9 listed 3 while holding 1).
        on_robot = set(self.robot_pmap_ids)
        for pmap_id, detail in self.pmap_details.items():
            if on_robot and pmap_id not in on_robot:
                continue
            regions = (
                detail.get("regions")
                or detail.get("rooms")
                or (detail.get("active_pmapv_details") or {}).get("regions")
                or []
            )
            for region in regions:
                if not isinstance(region, dict):
                    continue
                out.append(
                    {
                        "pmap_id": pmap_id,
                        "region_id": str(
                            region.get("region_id", region.get("id", ""))
                        ),
                        "name": region.get("name")
                        or region.get("region_name"),
                        "type": region.get("region_type", region.get("type")),
                    }
                )
        return out
