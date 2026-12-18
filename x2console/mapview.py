"""Map image helpers: recolour AgiBot map PNGs for the web UI's light / dark theme, crop them to the explored area,
convert pixels <-> metres (and to the map pixel the robot's relocalization takes), draw the LiDAR view.

AgiBot 2D maps use three colours: white = unexplored, (224,229,241) = free, (157,166,189) = wall.
Pixel <-> map metres (AimDK convention, y up in metres, v down in pixels):
    u = origin_x + x * res        v = origin_y - y * res        (res = pixels per metre, 20 on the X2)
"""
import io

from PIL import Image, ImageDraw

# (free, wall) per UI theme (TailAdmin palette); unexplored pixels are transparent, so the floor plan sits on the
# page's map background
PALETTES = {
    "light": ((255, 255, 255), (70, 95, 255)),
    "dark": ((29, 41, 57), (117, 146, 255)),
}


def recolor(png_bytes, palette="light"):
    """AgiBot map PNG -> RGBA image in the UI theme's colours (unexplored transparent; an unknown theme = light)."""
    free, wall = PALETTES.get(palette, PALETTES["light"])
    lum = Image.open(io.BytesIO(png_bytes)).convert("L")
    idx = lum.point(lambda v: 0 if v > 250 else (1 if v > 205 else 2))
    pal = idx.convert("P")
    pal.putpalette([0, 0, 0] + list(free) + list(wall) + [0, 0, 0] * 253)
    img = pal.convert("RGBA")
    img.putalpha(idx.point(lambda i: 0 if i == 0 else 255))
    return img


def png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def px_to_m(u, v, meta):
    return (u - meta["ox"]) / meta["res"], (meta["oy"] - v) / meta["res"]


def m_to_px(x, y, meta):
    return meta["ox"] + x * meta["res"], meta["oy"] - y * meta["res"]


def content_box(png_bytes, margin_px):
    """(u0, v0, u1, v1): the explored part of an AgiBot map (every pixel that is not unknown-white) plus a margin,
    clamped to the image; the whole image when nothing is explored."""
    lum = Image.open(io.BytesIO(png_bytes)).convert("L")
    w, h = lum.size
    box = lum.point(lambda v: 255 if v <= 250 else 0).getbbox()
    if not box:
        return 0, 0, w, h
    u0, v0, u1, v1 = box
    return max(0, u0 - margin_px), max(0, v0 - margin_px), min(w, u1 + margin_px), min(h, v1 + margin_px)


def fit_meta(meta, box):
    """Map metadata for the cropped view: same metres, pixels counted from the crop's corner."""
    u0, v0, u1, v1 = box
    return meta | {"w": u1 - u0, "h": v1 - v0, "ox": meta["ox"] - u0, "oy": meta["oy"] - v0,
                   "crop": [u0, v0, u1, v1], "full_w": meta["w"], "full_h": meta["h"]}


def reloc_pixel(x, y, meta):
    """Map metres -> the whole map pixel (u, v) that the robot's /relocalization_pose takes, or None off the map.
    The robot converts back with x = (u - origin_x) / res, y = (origin_y - v) / res (its map_manager log)."""
    u, v = m_to_px(x, y, meta)
    u, v = int(round(u)), int(round(v))
    return (u, v) if 0 <= u < meta["w"] and 0 <= v < meta["h"] else None


def lidar_image(points, size=420, span=8.0):
    """Top view of LiDAR points (sensor frame: +x forward = up, +y left = left), coloured by height."""
    img = Image.new("RGB", (size, size), (5, 7, 13))
    d = ImageDraw.Draw(img)
    c, k = size / 2, size / 2 / span
    for ring in range(2, int(span) + 1, 2):
        d.ellipse([c - ring * k, c - ring * k, c + ring * k, c + ring * k], outline=(19, 32, 51))
    d.line([c, 0, c, size], fill=(19, 32, 51)); d.line([0, c, size, c], fill=(19, 32, 51))
    for x, y, z in points:
        px, py = c - y * k, c - x * k
        if 0 <= px < size and 0 <= py < size:
            t = max(0.0, min(1.0, (z + 1.5) / 3.0))
            d.point((px, py), fill=(int(40 + 200 * t), int(200 - 80 * t), int(250 - 150 * t)))
    d.polygon([(c, c - 7), (c - 5, c + 5), (c + 5, c + 5)], fill=(239, 68, 68))
    return img
