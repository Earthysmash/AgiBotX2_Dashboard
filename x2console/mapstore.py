"""Copies of the robot's maps on this PC (data/maps): every map the console reads from the robot is saved here, and
maps can be imported from a PNG + JSON pair (the format of the robot's Get2DWholeMap answer, as this folder keeps
them). When the robot's map service is down the console shows these copies - view only: the robot itself can only
localize and navigate on maps its own map service has.
"""
import io
import json
import re
import time
from pathlib import Path

from PIL import Image

KEYS = ("map_id", "map_name", "width", "height", "resolution", "origin_x", "origin_y")


class MapStore:
    def __init__(self, folder: Path):
        self.dir = Path(folder)

    def _paths(self, map_id):
        safe = re.sub(r"[^\w.-]", "_", str(map_id))
        return self.dir / f"{safe}.png", self.dir / f"{safe}.json"

    def save(self, map_id, name, png, meta, source="robot"):
        """meta: the console's {"w", "h", "res", "ox", "oy"} (plus "rotate" if known)."""
        self.dir.mkdir(parents=True, exist_ok=True)
        png_path, json_path = self._paths(map_id)
        info = {"map_id": str(map_id), "map_name": name or str(map_id), "width": int(meta["w"]), "height": int(meta["h"]),
                "resolution": float(meta["res"]), "origin_x": float(meta["ox"]), "origin_y": float(meta["oy"]),
                "rotate_angle": float(meta.get("rotate", 0.0) or 0.0), "source": source, "saved_at": time.time()}
        old = self.load(map_id)
        if old and old["png"] == png and old["info"].get("map_name") == info["map_name"]:
            return False                                   # same map already saved
        png_path.write_bytes(png)
        json_path.write_text(json.dumps(info, indent=2), encoding="utf-8")
        return True

    def load(self, map_id):
        png_path, json_path = self._paths(map_id)
        try:
            info = json.loads(json_path.read_text(encoding="utf-8-sig"))
            png = png_path.read_bytes()
        except (OSError, ValueError):
            return None
        return {"info": info, "png": png,
                "meta": {"w": int(info["width"]), "h": int(info["height"]), "res": float(info["resolution"]),
                         "ox": float(info["origin_x"]), "oy": float(info["origin_y"]),
                         "name": info.get("map_name") or str(map_id), "id": str(map_id), "saved": True}}

    def list(self):
        out = []
        for jp in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []:
            if jp.name == "robot.json":
                continue
            try:
                info = json.loads(jp.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if jp.with_suffix(".png").is_file() and all(k in info for k in KEYS):
                out.append({"id": str(info["map_id"]), "name": info["map_name"], "source": info.get("source", "import"),
                            "saved_at": info.get("saved_at")})
        return sorted(out, key=lambda m: -(m["saved_at"] or 0))

    def import_pair(self, png, info):
        """A map from files: the PNG and its JSON (map_id, map_name, width, height, resolution, origin_x, origin_y)."""
        missing = [k for k in KEYS if k not in info]
        if missing:
            raise ValueError(f"The JSON misses {', '.join(missing)}")
        try:
            w, h = Image.open(io.BytesIO(png)).size
        except Exception as exc:
            raise ValueError("The image is not a PNG the console can read") from exc
        if (w, h) != (int(info["width"]), int(info["height"])):
            raise ValueError(f"The PNG is {w}x{h} px but the JSON says {info['width']}x{info['height']}")
        if not 1 <= float(info["resolution"]) <= 200:
            raise ValueError("Resolution must be pixels per metre (the X2 uses 20)")
        meta = {"w": w, "h": h, "res": info["resolution"], "ox": info["origin_x"], "oy": info["origin_y"],
                "rotate": info.get("rotate_angle", 0.0)}
        self.save(info["map_id"], str(info["map_name"])[:60], png, meta, source="import")
        return str(info["map_id"])

    # last robot answer about its maps, for when its map service is down
    def save_index(self, working, maps):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "robot.json").write_text(json.dumps({"working": working, "maps": maps, "at": time.time()}),
                                            encoding="utf-8")

    def index(self):
        try:
            return json.loads((self.dir / "robot.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
