"""Local copy of the robot's maps, so they outlive iRobot's cloud.

Map geometry (UMF) and room data only exist in iRobot's cloud: the robot does
not hand them out over local MQTT. This keeps the last good copy of every map
in Home Assistant's own storage (``.storage/irobot_advanced.map_cache.<blid>``,
which is part of every HA backup). The coordinator loads it before it talks
to the cloud, prefers it whenever the cloud has nothing newer, and never
deletes a map from it because the cloud stopped listing it.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


class MapCache:
    """Per-robot store of pmap metadata, room details and UMF geometry."""

    def __init__(self, hass: HomeAssistant, blid: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.map_cache.{blid}", private=True
        )
        self.data: dict[str, Any] = {"pmaps": [], "maps": {}}
        self.loaded = False
        self.load_error: str | None = None
        self.last_saved: float | None = None

    async def async_load(self) -> dict[str, Any]:
        try:
            stored = await self._store.async_load()
        except Exception as err:  # a corrupt cache must never block setup
            self.load_error = f"{type(err).__name__}: {err}"[:200]
            _LOGGER.warning("Could not read the saved map copy: %s", err)
            stored = None
        if isinstance(stored, dict):
            self.data = {
                "pmaps": [p for p in stored.get("pmaps") or [] if isinstance(p, dict)],
                "maps": {
                    k: v
                    for k, v in (stored.get("maps") or {}).items()
                    if isinstance(v, dict)
                },
            }
            self.last_saved = stored.get("saved_at")
        self.loaded = True
        return self.data

    @property
    def maps(self) -> dict[str, dict[str, Any]]:
        return self.data["maps"]

    @property
    def pmaps(self) -> list[dict[str, Any]]:
        return self.data["pmaps"]

    async def async_update(
        self,
        pmaps: list[dict[str, Any]],
        details: dict[str, dict[str, Any]],
        umf: dict[str, dict[str, Any]],
        umf_versions: dict[str, str],
    ) -> bool:
        """Merge fresh cloud data in and save if anything changed.

        Maps only ever get added or replaced by a newer copy. A map the cloud
        no longer lists stays, since the cloud vanishing is the case this is
        for.
        """
        changed = False
        maps = self.maps
        now = time.time()

        for pmap_id, body in umf.items():
            entry = maps.setdefault(pmap_id, {})
            version = umf_versions.get(pmap_id)
            if body and (entry.get("umf") != body or entry.get("umf_version") != version):
                entry["umf"] = body
                entry["umf_version"] = version
                entry["umf_saved_at"] = now
                changed = True
        for pmap_id, detail in details.items():
            entry = maps.setdefault(pmap_id, {})
            if detail and entry.get("details") != detail:
                entry["details"] = detail
                changed = True

        if pmaps:
            merged = {(_pmap_id(p)): p for p in self.pmaps if _pmap_id(p)}
            for pmap in pmaps:
                if _pmap_id(pmap):
                    merged[_pmap_id(pmap)] = pmap
            new_list = list(merged.values())
            if new_list != self.pmaps:
                self.data["pmaps"] = new_list
                changed = True

        if changed:
            self.last_saved = now
            await self._store.async_save({**self.data, "saved_at": now})
        return changed

    def summary(self) -> dict[str, Any]:
        """Counts and ages for diagnostics. No ids or geometry."""
        return {
            "loaded": self.loaded,
            "load_error": self.load_error,
            "maps_saved": len(self.maps),
            "maps_with_geometry": sum(1 for m in self.maps.values() if m.get("umf")),
            "maps_with_rooms": sum(1 for m in self.maps.values() if m.get("details")),
            "last_saved_age_s": (
                round(time.time() - self.last_saved) if self.last_saved else None
            ),
        }


def _pmap_id(pmap: dict[str, Any]) -> str | None:
    return pmap.get("pmap_id") or pmap.get("id")
