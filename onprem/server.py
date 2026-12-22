"""Web server: the page and a small JSON API over the engine. Listens on this PC only unless run.py is told otherwise."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

DIST = Path(__file__).resolve().parents[1] / "web" / "dist"   # the built page (web/, npm run build): committed
NOT_BUILT = ("<h1>X2 On-Prem</h1><p>The page has not been built: in the <code>web</code> folder run "
             "<code>npm install</code> and <code>npm run build</code>. The API under /api works without it.</p>")


LOCAL = ("127.0.0.1", "localhost", "[::1]")


def create_app(engine, run_bridge=True, navigator=None, console_url="http://127.0.0.1:8780"):
    from .nav import ConsoleDrive, Navigator
    nav = navigator or Navigator(engine, ConsoleDrive(console_url))
    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(engine.bridge.run()) if run_bridge else None
        try:
            yield
        finally:
            if (nav.status() or {}).get("ended", 1) is None:
                nav.stop("X2 On-Prem closed")
            engine.bridge.stop()
            if task is not None:
                task.cancel()
            engine.close()

    app = FastAPI(title="X2 On-Prem", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def call(fn, *args):
        try:
            return fn(*args)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    if (DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/")
    def index():
        page = DIST / "index.html"
        if not page.exists():
            return HTMLResponse(NOT_BUILT, status_code=503)
        return FileResponse(page, headers={"Cache-Control": "no-store"})

    def motion(request: Request):
        """Anything that leads to walking: only from this PC's own page (its header can't come from another site)."""
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        if host not in LOCAL or request.headers.get("x-x2-onprem") != "1":
            raise HTTPException(403, "Only this PC's On-Prem page may do that")

    def current_map():
        with engine.lock:
            return engine.localizer.name if engine.mode == "localizing" and engine.localizer is not None else None

    @app.get("/api/state")
    def state():
        st = engine.state()
        name = current_map()
        st["nav"] = nav.status()
        st["waypoints"] = nav.waypoints(name) if name else []
        return st

    @app.get("/api/view")
    def view():
        return {**engine.view(), **nav.view_extra()}

    @app.post("/api/nav/waypoints")
    def nav_add(request: Request, body: dict = Body(default={})):
        motion(request)
        return call(nav.add_here, body.get("name", ""))

    @app.post("/api/nav/waypoints/remove")
    def nav_remove(request: Request, body: dict = Body(default={})):
        motion(request)
        return call(nav.remove, body.get("map") or current_map() or "", body.get("name", ""))

    @app.post("/api/nav/go")
    def nav_go(request: Request, body: dict = Body(default={})):
        motion(request)
        return call(nav.go, body.get("name", ""))

    @app.post("/api/nav/stop")
    def nav_stop():
        return nav.stop()        # stopping is always allowed

    @app.get("/api/map.png")
    def map_png():
        got = engine.map_png()
        if got is None:
            raise HTTPException(404, "No map yet")
        png, meta = got
        return Response(png, media_type="image/png", headers={
            "Cache-Control": "no-store", "X-Map-Key": meta["key"], "X-Map-Res": str(meta["res"]),
            "X-Map-Origin-X": f"{meta['origin'][0]:.4f}", "X-Map-Origin-Y": f"{meta['origin'][1]:.4f}",
            "X-Map-Width": str(meta["width"]), "X-Map-Height": str(meta["height"])})

    @app.get("/api/map3d")
    def map3d():
        got = engine.map3d()
        if got is None:
            raise HTTPException(404, "No 3D map")
        key, data = got
        return Response(data, media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store", "X-Map3D-Key": key, "X-Map3D-Count": str(len(data) // 12)})

    @app.get("/api/scan3d")
    def scan3d():
        data = engine.scan3d()
        return Response(data, media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store", "X-Scan3D-Count": str(len(data) // 12)})

    @app.post("/api/mapping/start")
    def mapping_start(body: dict = Body(default={})):
        return call(engine.start_mapping, body.get("name", ""))

    @app.post("/api/mapping/stop")
    def mapping_stop(body: dict = Body(default={})):
        return call(engine.stop_mapping, bool(body.get("save", True)))

    @app.post("/api/localize/start")
    def localize_start(body: dict = Body(default={})):
        return call(engine.start_localizing, body.get("map", ""))

    @app.post("/api/localize/pose")
    def localize_pose(body: dict = Body(default={})):
        try:
            x, y, yaw = float(body["x"]), float(body["y"]), float(body["yaw"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "x, y and yaw (numbers) are needed") from None
        return call(engine.set_pose, x, y, yaw)

    @app.post("/api/localize/auto")
    def localize_auto():
        return call(engine.locate)

    @app.post("/api/localize/stop")
    def localize_stop():
        return call(engine.stop_localizing)

    @app.post("/api/sessions/rebuild")
    def sessions_rebuild(body: dict = Body(default={})):
        return call(engine.rebuild, body.get("session", ""), body.get("map", ""))

    return app
