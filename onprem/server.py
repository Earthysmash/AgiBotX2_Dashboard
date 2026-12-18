"""Web server: the page and a small JSON API over the engine. Listens on this PC only unless run.py is told otherwise."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

DIST = Path(__file__).resolve().parents[1] / "web" / "dist"   # the built page (web/, npm run build): committed
NOT_BUILT = ("<h1>X2 On-Prem</h1><p>The page has not been built: in the <code>web</code> folder run "
             "<code>npm install</code> and <code>npm run build</code>. The API under /api works without it.</p>")


def create_app(engine, run_bridge=True):
    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(engine.bridge.run()) if run_bridge else None
        try:
            yield
        finally:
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

    @app.get("/api/state")
    def state():
        return engine.state()

    @app.get("/api/view")
    def view():
        return engine.view()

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
