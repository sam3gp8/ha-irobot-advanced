"""Diagnostics dump for bug reports."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BLID,
    CONF_CLOUD_PASSWORD,
    CONF_CLOUD_USERNAME,
    CONF_ROBOT_PASSWORD,
    DOMAIN,
)
from .coordinator import IRobotCoordinator
from .log_buffer import async_get_log_snapshot

REDACT_CONFIG = {
    CONF_ROBOT_PASSWORD,
    CONF_CLOUD_USERNAME,
    CONF_CLOUD_PASSWORD,
    CONF_BLID,
    "host",
    "hostname",
}

REDACT_STATE = {
    "blid",
    "mac",
    "netinfo",
    "wlcfg",
    "ssid",
    "bssid",
    "hostname",
    "password",
    "cloudEnv",
    "svcEndpoints",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    coordinator: IRobotCoordinator = hass.data[DOMAIN][entry.entry_id]

    return {
        "entry": async_redact_data(dict(entry.data), REDACT_CONFIG),
        # Recent log messages and errors from the integration, so a bug report
        # carries the trail that led to a problem. Free-text log lines are
        # scrubbed of known secret values, since key-based redaction cannot
        # reach an identifier embedded in a message string.
        "logs": _scrub_logs(async_get_log_snapshot(hass), _secret_values(entry)),
        "options": async_redact_data(dict(entry.options), REDACT_CONFIG),
        "local": {
            "connected": coordinator.local.connected,
            "state": async_redact_data(coordinator.reported, REDACT_STATE),
            "position": coordinator.position,
            "last_refusal": coordinator.local.last_refusal,
            # What we sent, next to what the robot says it last received.
            "sent_commands": coordinator.local.sent,
            "robot_last_command": async_redact_data(
                coordinator.reported.get("lastCommand") or {}, REDACT_STATE
            ),
            "robot_pmaps": coordinator.reported.get("pmaps"),
            # Result of the automatic BLID/password/IP check after a refused
            # login. Booleans and counts only.
            "auth_recovery": coordinator.local_recovery,
        },
        "cloud": {
            "enabled": coordinator.cloud is not None,
            "error": coordinator.cloud_error,
            "region": coordinator.auth.region if coordinator.auth else None,
            "api_stage": coordinator.auth.api_stage if coordinator.auth else None,
            # Full account logins since Home Assistant started. More than a
            # handful an hour means something keeps throwing credentials away.
            "login_count": coordinator.auth.login_count if coordinator.auth else None,
            "last_login": (
                coordinator.auth.last_login.isoformat()
                if coordinator.auth and coordinator.auth.last_login
                else None
            ),
            "denied_count": coordinator.auth.denied_count if coordinator.auth else None,
            "last_denied": _strip_ids(coordinator.auth.last_denied, coordinator)
            if coordinator.auth
            else None,
            "pmap_count": len(coordinator.pmaps),
            "region_count": len(coordinator.regions),
            "mission_count": len(coordinator.missions),
            "obstacle_count": len(coordinator.obstacles),
        },
        # How far the live-camera (KVS) viewer handshake gets on this account.
        # Secrets, ARNs and the BLID are stripped inside the probe.
        "live_view": await _live_view_probe(coordinator),
        # Which map sources work on this account, and the structure (never the
        # values) of the UMF geometry, so a room-level map can be drawn.
        "map": await _map_probe(coordinator),
        # The local copy of the maps that keeps them working without the cloud.
        "map_cache": coordinator.map_cache.summary(),
        # Shapes only -- useful for fixing the heuristic parsers without
        # anyone having to paste their map data into an issue. Goes one level
        # deeper into the structures we're still nailing down (region objects,
        # mission timeline) so their field names are visible without the data.
        "shapes": {
            "pmap_keys": sorted({k for p in coordinator.pmaps for k in p}),
            "mission_keys": sorted(
                {k for m in coordinator.missions[:5] for k in m}
            ),
            "umf_top_level_keys": sorted(
                {k for umf in coordinator.pmap_details.values() for k in umf}
            ),
            "region_object_keys": _first_child_keys(
                coordinator.pmap_details.values(), "regions"
            ),
            "zone_object_keys": _first_child_keys(
                coordinator.pmap_details.values(), "zones"
            ),
            "mission_timeline_keys": _first_timeline_keys(coordinator.missions),
            # Obstacle-avoidance summary per mission. The app's obstacle photos
            # are tied to missions, so this is the next lead after omaps came
            # back empty. Strings are reduced to their length so no URLs or ids
            # leave the dump; numbers and booleans are kept.
            "odoa_feats_samples": _odoa_samples(coordinator.missions),
            "omap_keys": _omap_shape(coordinator),
            # Service names the robot advertises. Keys only -- the values can
            # carry deployment/account identifiers and stay redacted.
            "svc_endpoint_names": _svc_endpoint_names(coordinator),
        },
    }


async def _live_view_probe(coordinator: IRobotCoordinator) -> dict[str, Any]:
    if coordinator.live_view is None:
        return {"enabled": False}
    try:
        probe = await coordinator.live_view.async_probe(coordinator.reported)
    except Exception as err:  # diagnostics must not raise
        return {"enabled": True, "error": type(err).__name__}
    return {"enabled": True, **probe}


def _strip_ids(text: str | None, coordinator: IRobotCoordinator) -> str | None:
    if not text:
        return text
    return text.replace(coordinator.blid, "<blid>")


async def _map_probe(coordinator: IRobotCoordinator) -> dict[str, Any]:
    cloud = coordinator.cloud
    if cloud is None:
        return {"enabled": False}
    maps: list[dict[str, Any]] = []
    for index, pmap in enumerate(coordinator.pmaps):
        pmap_id = pmap.get("pmap_id") or pmap.get("id")
        entry: dict[str, Any] = {
            "index": index,
            "umf_status": coordinator.pmap_umf_status.get(pmap_id, "not fetched"),
        }
        umf = coordinator.pmap_umf.get(pmap_id)
        if umf:
            entry["umf_shape"] = _shape(umf)
        if pmap_id:
            entry["rendered"] = await _rendered_probe(cloud, pmap_id)
        maps.append(entry)
    return {"enabled": True, "maps": maps}


async def _rendered_probe(cloud: Any, map_id: str) -> dict[str, Any]:
    try:
        image = await cloud.async_get_rendered_map(map_id)
    except Exception as err:  # diagnostics must not raise
        return {"ok": False, "error": f"{type(err).__name__}: {err}"[:200]}
    if not isinstance(image, (bytes, bytearray)):
        return {"ok": False, "error": f"unexpected {type(image).__name__}"}
    kind = (
        "png" if image[:8] == b"\x89PNG\r\n\x1a\n"
        else "jpeg" if image[:3] == b"\xff\xd8\xff"
        else "json" if image[:1] in (b"{", b"[")
        else "unknown"
    )
    return {"ok": kind in ("png", "jpeg"), "bytes": len(image), "kind": kind}


def _shape(node: Any, depth: int = 0) -> Any:
    """Structure of a JSON value with every value replaced by its type.

    Lists show their length and the shape of their first item; strings show
    only their length, so room names and ids never leave the machine. Short
    numeric pairs are kept as ``"num"`` too, which is enough to see where the
    coordinate arrays are.
    """
    if depth > 8:
        return "..."
    if isinstance(node, dict):
        return {
            (str(k) if len(str(k)) <= 32 else f"<key {len(str(k))}>"): _shape(v, depth + 1)
            for k, v in list(node.items())[:40]
        }
    if isinstance(node, list):
        if not node:
            return []
        return {"list_len": len(node), "first": _shape(node[0], depth + 1)}
    if isinstance(node, bool):
        return "bool"
    if isinstance(node, (int, float)):
        return "num"
    if isinstance(node, str):
        return f"str[{len(node)}]"
    if node is None:
        return None
    return type(node).__name__


def _secret_values(entry: ConfigEntry) -> list[str]:
    """Collect secret strings that may appear verbatim inside log messages."""
    secret_keys = (
        CONF_BLID,
        CONF_ROBOT_PASSWORD,
        CONF_CLOUD_USERNAME,
        CONF_CLOUD_PASSWORD,
        "host",
        "hostname",
    )
    values: list[str] = []
    for source in (entry.data, entry.options):
        for key in secret_keys:
            value = source.get(key)
            # Only scrub reasonably long, distinctive values -- a 1-2 char host
            # fragment would clobber unrelated text.
            if isinstance(value, str) and len(value) >= 4:
                values.append(value)
    # Longest first so a value that contains another is masked before its
    # substring turns into "**REDACTED**".
    return sorted(set(values), key=len, reverse=True)


def _scrub_logs(snapshot: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    """Replace known secret values inside captured log text."""
    if not secrets:
        return snapshot

    def _scrub_entry(entry: dict[str, Any]) -> dict[str, Any]:
        scrubbed = dict(entry)
        for field in ("message", "exception"):
            text = scrubbed.get(field)
            if isinstance(text, str):
                for secret in secrets:
                    text = text.replace(secret, "**REDACTED**")
                scrubbed[field] = text
        return scrubbed

    snapshot["errors"] = [_scrub_entry(e) for e in snapshot.get("errors", [])]
    snapshot["recent"] = [_scrub_entry(e) for e in snapshot.get("recent", [])]
    return snapshot


def _svc_endpoint_names(coordinator: IRobotCoordinator) -> Any:
    """Which services the robot advertises, without exposing their URLs."""
    svc = coordinator.reported.get("svcEndpoints")
    if isinstance(svc, dict):
        return sorted(svc.keys())
    if isinstance(svc, str):
        return {"type": "string", "length": len(svc)}
    return None


def _omap_shape(coordinator: IRobotCoordinator) -> dict[str, Any]:
    """Capture omap + spatial-data shape so obstacle fields can be confirmed."""
    cloud = coordinator.cloud
    if cloud is None:
        return {"available": False}
    # Best-effort synchronous snapshot from whatever the coordinator cached.
    debug = getattr(cloud, "last_omap_debug", None)
    sample = getattr(coordinator, "_last_omap_spatial", None)
    if not isinstance(sample, dict):
        return {
            "available": False,
            "note": "no omap spatial fetched",
            "omap_list": debug,
        }
    return {
        "omap_list": debug,
        "available": True,
        "spatial_top_level_keys": sorted(sample.keys()),
        "object_container_keys": sorted(
            k for k in sample
            if isinstance(sample.get(k), list)
        ),
    }


def _first_child_keys(details: Any, list_key: str) -> list[str]:
    """Keys of the first object inside ``detail[list_key]`` across maps."""
    for detail in details:
        items = detail.get(list_key) or []
        for item in items:
            if isinstance(item, dict):
                return sorted(item.keys())
    return []


def _first_timeline_keys(missions: Any) -> list[str]:
    """Keys of the first mission-timeline entry, where obstacles may live."""
    for mission in missions[:10]:
        timeline = mission.get("timeline")
        if isinstance(timeline, list) and timeline and isinstance(timeline[0], dict):
            return sorted(timeline[0].keys())
        if isinstance(timeline, dict):
            return sorted(timeline.keys())
    return []


def _odoa_samples(missions: Any) -> list[Any]:
    """Structure of ``odoaFeats`` on the most recent missions that carry it."""
    out: list[Any] = []
    for mission in missions or []:
        feats = mission.get("odoaFeats") if isinstance(mission, dict) else None
        if feats:
            out.append(_value_shape(feats))
        if len(out) >= 3:
            break
    return out


def _value_shape(value: Any, depth: int = 0) -> Any:
    """Keep the structure, numbers and booleans; hide strings and deep nesting."""
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        return {k: _value_shape(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, list):
        shaped = [_value_shape(v, depth + 1) for v in value[:5]]
        if len(value) > 5:
            shaped.append(f"... {len(value) - 5} more")
        return shaped
    if isinstance(value, str):
        return f"str({len(value)})"
    return value
