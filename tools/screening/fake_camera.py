"""A stand-in camera for testing without the robot: pictures shown one after another as a live MJPEG stream (or an MP4).

    python -I fake_camera.py --images <folder or list.txt> --port 8554 [--hold 3] [--fps 10]
    python -I fake_camera.py --images <folder or list.txt> --video out.mp4 [--hold 3] [--fps 10]

The stream (http://127.0.0.1:<port>/stream.mjpg) plays at real speed and loops, like a camera: give it to the D1
server as its source (D1 -> Setup -> source) to run the D1's own models on it and the console's screening on the D1's
preview, exactly as with the robot - but nothing reaches a robot.
"""
import argparse
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def frames(paths, size):
    import cv2
    import numpy as np
    W, H = size
    out = []
    for p in paths:
        img = cv2.imread(str(p))
        if img is None:
            continue
        r = min(W / img.shape[1], H / img.shape[0])
        img = cv2.resize(img, (round(img.shape[1] * r), round(img.shape[0] * r)), interpolation=cv2.INTER_AREA)
        canvas = np.zeros((H, W, 3), np.uint8)
        y, x = (H - img.shape[0]) // 2, (W - img.shape[1]) // 2
        canvas[y:y + img.shape[0], x:x + img.shape[1]] = img
        out.append(canvas)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--images", required=True, help="a folder of pictures, or a .txt file with one picture path per line")
    p.add_argument("--port", type=int, default=8554)
    p.add_argument("--video")
    p.add_argument("--hold", type=float, default=3.0, help="seconds each picture is shown")
    p.add_argument("--fps", type=float, default=10.0)
    p.add_argument("--size", default="960x540")
    args = p.parse_args()
    import cv2
    src = Path(args.images)
    paths = sorted(x for x in src.iterdir() if x.suffix.lower() in EXT) if src.is_dir() else \
        [Path(line.strip()) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
    W, H = (int(v) for v in args.size.split("x"))
    pics = frames(paths, (W, H))
    if not pics:
        raise SystemExit("No pictures")
    per = max(1, round(args.hold * args.fps))
    if args.video:
        vw = cv2.VideoWriter(args.video, cv2.VideoWriter_fourcc(*"mp4v"), args.fps, (W, H))
        for img in pics:
            for _ in range(per):
                vw.write(img)
        vw.release()
        print("wrote", args.video, len(pics), "pictures,", len(pics) * per, "frames")
        return
    jpgs = [cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes() for img in pics]
    state = {"i": 0}

    def clock():                               # one shared timeline: every viewer sees the same picture
        n = 0
        while True:
            state["i"] = (n // per) % len(jpgs)
            n += 1
            time.sleep(1 / args.fps)
    threading.Thread(target=clock, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.split("?")[0] != "/stream.mjpg":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    jpg = jpgs[state["i"]]
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                     str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    time.sleep(1 / args.fps)
            except (ConnectionError, OSError):
                return

    print(f"fake camera: http://127.0.0.1:{args.port}/stream.mjpg ({len(jpgs)} pictures, {args.hold}s each)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
