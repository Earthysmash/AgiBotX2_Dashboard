import tempfile
import threading
import time
import unittest
from pathlib import Path
from flask import Flask
from survey import SurveyPhotos, register_survey


class LatestFrame:
    def __init__(self, image, at=None):
        self.cv = threading.Condition()
        self.value = image
        self.at = time.monotonic() if at is None else at


class SurveyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.survey = SurveyPhotos(self.tmp.name)
        self.latest = LatestFrame(b'\xff\xd8jpeg-data')
        app = Flask(__name__)
        register_survey(app, self.survey, self.latest)
        self.client = app.test_client()

    def test_capture_review_and_auth(self):
        url = '/api/survey/capture'
        self.assertEqual(self.client.post(url, json={'label': 'Lobby'}).status_code, 403)
        response = self.client.post(url, json={'label': 'Lobby'}, headers={'X-D1-Survey': '1'})
        self.assertEqual(response.status_code, 201)
        item = response.get_json()
        self.assertEqual(item['label'], 'Lobby')
        listing = self.client.get('/api/survey').get_json()
        self.assertEqual(listing['total'], 1)
        self.assertEqual(self.client.get('/survey/' + item['id'] + '.jpg').status_code, 200)

    def test_requires_fresh_frame_and_note(self):
        self.latest.at = 0
        response = self.client.post('/api/survey/capture', json={'label': 'Lobby'},
                                    headers={'X-D1-Survey': '1'})
        self.assertEqual(response.status_code, 409)
        self.latest.at = time.monotonic()
        response = self.client.post('/api/survey/capture', json={'label': ' '},
                                    headers={'X-D1-Survey': '1'})
        self.assertEqual(response.status_code, 400)


if __name__ == '__main__':
    unittest.main()
