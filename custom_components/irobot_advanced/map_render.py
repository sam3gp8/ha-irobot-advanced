"""Parse and draw iRobot UMF maps.

Structure confirmed from a j9 (diagnostics ``map.umf_shape``, 0.7.1)::

    {"maps": [{
        "map_header": {...},
        "points2d": [{"id": "abc123", "coordinates": [x, y]}, ...],
        "poses2d":  [{"id": "...", "coordinates": [x, y], "ori_rad": t}, ...],
        "regions":  [{"id": "1", "name": "...", "region_type": "...",
                      "geometry": {"type": "Polygon", "ids": [[pid, ...]]}}],
        "doors":    [{"geometry": {"type": "LineString", "ids": [pid, pid]}}],
        "borders":  [{"geometry": {"type": "Polygon", "ids": [[pid, ...]]}}],
        "keepoutzones" / "zones" / "observed_zones" / "objects": same ring shape,
        "layers":   [{"layer_type": "...", "geometry": {"point_area": [w, h],
                      "coordinates": [[x, y], ...]}}],
        "typed_poses": {"dock_poses": {"geometry": {"ids": [pose_id]}}, ...},
    }]}

Geometry refers to shared points by id rather than carrying coordinates.
"""

from __future__ import annotations

import io
import math
from typing import Any

CANVAS = 900
PADDING = 30

COLOR_BG = (28, 30, 34)
COLOR_CLOUD = (52, 58, 68)
COLOR_BORDER = (170, 178, 192)
COLOR_DOOR = (28, 30, 34)
COLOR_KEEPOUT = (232, 96, 96)
COLOR_ZONE = (110, 170, 240)
COLOR_ROBOT = (86, 200, 120)
COLOR_DOCK = (240, 190, 70)
COLOR_TEXT = (240, 242, 246)

# Muted, distinguishable room fills.
ROOM_COLORS = [
    (78, 110, 150),
    (96, 132, 98),
    (150, 116, 80),
    (120, 92, 140),
    (70, 128, 128),
    (150, 90, 100),
    (120, 124, 76),
    (88, 100, 160),
    (140, 104, 128),
    (80, 140, 110),
]


def first_map(umf: dict[str, Any]) -> dict[str, Any] | None:
    """The map body of a UMF document, or None if it is not in this shape."""
    maps = umf.get("maps")
    if isinstance(maps, list) and maps and isinstance(maps[0], dict):
        return maps[0]
    return None


def parse_map(body: dict[str, Any]) -> dict[str, Any]:
    """Resolve point ids into coordinates for everything we draw."""
    points = {
        p["id"]: (float(p["coordinates"][0]), float(p["coordinates"][1]))
        for p in body.get("points2d") or []
        if isinstance(p, dict) and _xy(p.get("coordinates"))
    }
    poses = {
        p["id"]: (
            float(p["coordinates"][0]),
            float(p["coordinates"][1]),
            float(p.get("ori_rad") or 0.0),
        )
        for p in body.get("poses2d") or []
        if isinstance(p, dict) and _xy(p.get("coordinates"))
    }

    def rings(item: dict[str, Any]) -> list[list[tuple[float, float]]]:
        ids = (item.get("geometry") or {}).get("ids") or []
        if ids and not isinstance(ids[0], list):
            ids = [ids]
        out = []
        for ring in ids:
            pts = [points[i] for i in ring if i in points]
            if pts:
                out.append(pts)
        return out

    def polys(key: str, **extra_keys: str) -> list[dict[str, Any]]:
        out = []
        for item in body.get(key) or []:
            if not isinstance(item, dict):
                continue
            entry = {"id": str(item.get("id", "")), "rings": rings(item)}
            for name, src in extra_keys.items():
                entry[name] = item.get(src)
            if entry["rings"]:
                out.append(entry)
        return out

    dock = None
    dock_ids = (
        ((body.get("typed_poses") or {}).get("dock_poses") or {}).get("geometry") or {}
    ).get("ids") or []
    for pid in dock_ids:
        if pid in poses:
            dock = poses[pid]
            break
        if pid in points:
            dock = (*points[pid], 0.0)
            break

    clouds = []
    for layer in body.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        geom = layer.get("geometry") or {}
        coords = [tuple(map(float, c)) for c in geom.get("coordinates") or [] if _xy(c)]
        if coords:
            clouds.append(
                {
                    "layer_type": layer.get("layer_type"),
                    "point_area": geom.get("point_area"),
                    "points": coords,
                }
            )

    header = body.get("map_header") or {}
    return {
        "name": header.get("name"),
        "resolution": header.get("resolution"),
        "regions": polys("regions", name="name", region_type="region_type"),
        "borders": polys("borders"),
        "doors": polys("doors"),
        "keepouts": polys("keepoutzones", kind="keepoutzone_type"),
        "zones": polys("zones", name="name"),
        "clouds": clouds,
        "dock": dock,
    }


def render(parsed: dict[str, Any], position: dict[str, Any] | None = None) -> bytes | None:
    """Draw a parsed map as PNG bytes."""
    from PIL import Image, ImageDraw

    fitted = fit(parsed)
    if fitted is None:
        return None
    transform, scale = fitted

    img = Image.new("RGB", (CANVAS, CANVAS), COLOR_BG)
    draw = ImageDraw.Draw(img, "RGBA")

    # Raw scan layers underneath, as faint cells.
    for cloud in parsed["clouds"]:
        area = cloud.get("point_area") or [0.05, 0.05]
        half = max(1.0, float(area[0]) * scale / 2) if _xy(area) else 1.0
        for x, y in cloud["points"]:
            px, py = transform(x, y)
            draw.rectangle([px - half, py - half, px + half, py + half], fill=COLOR_CLOUD)

    for index, region in enumerate(parsed["regions"]):
        color = ROOM_COLORS[index % len(ROOM_COLORS)]
        for ring in region["rings"]:
            if len(ring) >= 3:
                draw.polygon([transform(*p) for p in ring], fill=color)

    for border in parsed["borders"]:
        for ring in border["rings"]:
            if len(ring) >= 2:
                pts = [transform(*p) for p in ring]
                draw.line([*pts, pts[0]], fill=COLOR_BORDER, width=3)

    for door in parsed["doors"]:
        for ring in door["rings"]:
            if len(ring) >= 2:
                draw.line([transform(*p) for p in ring], fill=COLOR_DOOR, width=4)

    for zone in parsed["zones"]:
        for ring in zone["rings"]:
            if len(ring) >= 3:
                draw.polygon(
                    [transform(*p) for p in ring],
                    fill=(*COLOR_ZONE, 60),
                    outline=COLOR_ZONE,
                )

    for zone in parsed["keepouts"]:
        for ring in zone["rings"]:
            if len(ring) >= 3:
                draw.polygon(
                    [transform(*p) for p in ring],
                    fill=(*COLOR_KEEPOUT, 90),
                    outline=COLOR_KEEPOUT,
                )

    for region in parsed["regions"]:
        name = region.get("name")
        ring = max(region["rings"], key=len, default=None)
        if name and ring and len(ring) >= 3:
            cx, cy = _centroid([transform(*p) for p in ring])
            _label(draw, cx, cy, str(name))

    if parsed["dock"]:
        x, y, _ = parsed["dock"]
        px, py = transform(x, y)
        draw.ellipse([px - 9, py - 9, px + 9, py + 9], fill=COLOR_DOCK)

    if position and position.get("x") is not None and position.get("y") is not None:
        px, py = transform(float(position["x"]), float(position["y"]))
        draw.ellipse([px - 11, py - 11, px + 11, py + 11], fill=COLOR_ROBOT)
        theta = position.get("theta")
        if theta is not None:
            rad = math.radians(float(theta))
            draw.line(
                [px, py, px + 22 * math.cos(rad), py - 22 * math.sin(rad)],
                fill=(255, 255, 255),
                width=3,
            )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def fit(parsed: dict[str, Any]):
    """Map-to-image transform shared by the render and the room overlay."""
    all_pts = [
        p
        for key in ("regions", "borders", "keepouts", "zones")
        for item in parsed[key]
        for ring in item["rings"]
        for p in ring
    ]
    if not all_pts:
        all_pts = [p for c in parsed["clouds"] for p in c["points"]]
    if not all_pts:
        return None
    return _transform(all_pts)


def rooms(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Rooms with outlines in map units and in image pixels.

    The pixel outline lines up with :func:`render`'s image, so a card can lay
    clickable shapes over the picture without doing any maths.
    """
    fitted = fit(parsed)
    if fitted is None:
        return []
    transform, _ = fitted
    out = []
    for region in parsed["regions"]:
        ring = max(region["rings"], key=len)
        if len(ring) < 3:
            continue
        pixels = [transform(x, y) for x, y in ring]
        cx, cy = _centroid(pixels)
        out.append(
            {
                "region_id": region["id"],
                "name": region.get("name"),
                "region_type": region.get("region_type"),
                "outline": [[round(x, 3), round(y, 3)] for x, y in ring],
                "outline_px": [[round(x, 1), round(y, 1)] for x, y in pixels],
                "label_px": [round(cx, 1), round(cy, 1)],
            }
        )
    return out


def calibration_points(parsed: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Three map-to-pixel pairs, in the shape the Xiaomi Vacuum Map Card reads."""
    fitted = fit(parsed)
    if fitted is None:
        return None
    transform, _ = fitted
    points = []
    for x, y in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)):
        px, py = transform(x, y)
        points.append({"vacuum": {"x": x, "y": y}, "map": {"x": round(px, 3), "y": round(py, 3)}})
    return points


# ----------------------------------------------------------------- helpers


def _xy(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) >= 2
        and all(isinstance(v, (int, float)) for v in value[:2])
    )


def _transform(points: list[tuple[float, float]]):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 1e-6)
    usable = CANVAS - 2 * PADDING
    scale = usable / span
    off_x = PADDING + (usable - (max_x - min_x) * scale) / 2
    off_y = PADDING + (usable - (max_y - min_y) * scale) / 2

    def transform(x: float, y: float) -> tuple[float, float]:
        # Map frame is Y-up; image frame is Y-down.
        return (off_x + (x - min_x) * scale, CANVAS - (off_y + (y - min_y) * scale))

    return transform, scale


def _centroid(pts: list[tuple[float, float]]) -> tuple[float, float]:
    area = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
        cross = x0 * y1 - x1 * y0
        area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(area) < 1e-9:
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    return (cx / (3 * area), cy / (3 * area))


def _label(draw: Any, x: float, y: float, text: str) -> None:
    try:
        from PIL import ImageFont

        font = ImageFont.load_default(size=16)
    except (ImportError, TypeError):  # Pillow < 10.1 has no size argument
        from PIL import ImageFont

        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    draw.rectangle(
        [x - w / 2 - 4, y - h / 2 - 3, x + w / 2 + 4, y + h / 2 + 5], fill=(0, 0, 0, 120)
    )
    draw.text((x - w / 2, y - h / 2 - box[1]), text, fill=COLOR_TEXT, font=font)
