"""Survey photo capture and review for manually guided walkthroughs."""
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


class SurveyPhotos:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.items = []
        log = self.folder / 'survey.jsonl'
        if log.is_file():
            for line in log.read_text(encoding='utf-8').splitlines():
                try:
                    item = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if isinstance(item, dict) and self._valid_id(item.get('id')):
                    self.items.append(item)

    @staticmethod
    def _valid_id(value):
        return (isinstance(value, str) and len(value) == 32 and
                all(c in '0123456789abcdef' for c in value))

    def capture(self, image, label):
        if not isinstance(image, bytes) or not image.startswith(b'\xff\xd8'):
            raise ValueError('No current JPEG frame is available')
        label = str(label).strip()[:80]
        if not label:
            raise ValueError('Enter a survey point or note')
        item = dict(id=uuid.uuid4().hex, label=label,
                    time=datetime.now(timezone.utc).isoformat())
        with self.lock:
            path = self.folder / (item['id'] + '.jpg')
            path.write_bytes(image)
            with (self.folder / 'survey.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps(item, ensure_ascii=False) + '\n')
            self.items.append(item)
            return dict(item)

    def snapshot(self):
        with self.lock:
            return dict(total=len(self.items), photos=[dict(item) for item in reversed(self.items[-50:])])


def register_survey(app, survey, latest):
    from flask import abort, jsonify, request, send_from_directory

    @app.get('/api/survey')
    def list_photos():
        return jsonify(survey.snapshot())

    @app.post('/api/survey/capture')
    def capture_photo():
        if request.headers.get('X-D1-Survey') != '1':
            abort(403)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='Expected JSON object'), 400
        with latest.cv:
            image = latest.value
            latest_at = latest.at
        if image is None or time.monotonic() - latest_at > 5:
            return jsonify(error='No fresh camera frame; wait for LIVE status'), 409
        try:
            return jsonify(survey.capture(image, data.get('label', ''))), 201
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

    @app.get('/survey/<photo_id>.jpg')
    def photo_file(photo_id):
        if not survey._valid_id(photo_id):
            abort(404)
        return send_from_directory(str(survey.folder.resolve()), photo_id + '.jpg')
