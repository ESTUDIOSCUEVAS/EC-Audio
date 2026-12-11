import io
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app


def request(path, body=b"", *, query="", key="a-secret", rights="yes", method="POST"):
    result = {}
    def start(status, headers):
        result.update(status=status, headers=dict(headers))
    stream = app.application({
        "PATH_INFO": path, "REQUEST_METHOD": method, "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
        "HTTP_X_APP_KEY": key, "HTTP_X_AUTHORIZED_MEDIA": rights,
        "HTTP_X_AUDIO_NAME":"Grabaci%C3%B3n.wav"
    }, start)
    try:
        result["body"] = b"".join(stream)
    finally:
        if hasattr(stream, "close"):
            stream.close()
    return result


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"APP_PASSWORD": "a-secret"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_canonical(self):
        valid = ["https://youtu.be/abcdefghijk?t=3",
                 "https://www.youtube.com/watch?v=abcdefghijk&list=abc",
                 "https://m.youtube.com/shorts/abcdefghijk"]
        for url in valid:
            self.assertEqual(app.canonical_url(url), "https://www.youtube.com/watch?v=abcdefghijk")

    def test_invalid_url(self):
        for url in ["http://youtube.com/watch?v=abcdefghijk",
                    "https://evil.com/watch?v=abcdefghijk",
                    "https://youtube.com.evil.com/watch?v=abcdefghijk",
                    "https://evil.com@youtube.com/watch?v=abcdefghijk",
                    "https://youtube.com/playlist?list=abc",
                    "https://youtu.be/notvalid",
                    "https://www.youtube.com:443/watch?v=abcdefghijk",
                    "https://youtube.com/watch?v=abcdefghijk&v=lmnopqrstuv"]:
            with self.subTest(url=url):
                with self.assertRaises(app.Problem):
                    app.canonical_url(url)

    def test_http_security(self):
        body = b'{"url":"https://youtu.be/abcdefghijk","format":"mp3","quality":"192"}'
        self.assertTrue(request("/api/youtube", body, key="wrong")["status"].startswith("401"))
        self.assertTrue(request("/api/youtube", body, rights="no")["status"].startswith("400"))
        self.assertTrue(request("/api/youtube", b"{}")["status"].startswith("400"))
        self.assertTrue(request("/api/local", b"x", query="format=exe&quality=192")["status"].startswith("400"))
        with patch.dict(os.environ, {"APP_PASSWORD":""}):
            self.assertTrue(request("/api/youtube", body)["status"].startswith("503"))

    def test_html_and_health(self):
        self.assertIn(b"EC Audio", request("/", method="GET")["body"])
        health = json.loads(request("/health", method="GET")["body"])
        self.assertTrue(health["configured"])

    def test_youtube_dispatch_simulated(self):
        def fake_download(url, fmt, quality, directory):
            self.assertEqual(url, "https://www.youtube.com/watch?v=abcdefghijk")
            self.assertEqual((fmt, quality), ("mp3", "192"))
            self.directory = directory
            target = directory / "audio.mp3"
            target.write_bytes(b"simulated")
            return target, "Prueba.mp3"
        with patch.object(app, "download_youtube", fake_download):
            body = b'{"url":"https://youtu.be/abcdefghijk","format":"mp3","quality":"192"}'
            result = request("/api/youtube", body)
            self.assertEqual(result["status"], "200 OK")
            self.assertEqual(result["body"], b"simulated")
            self.assertIn("Prueba.mp3", result["headers"]["Content-Disposition"])
            self.assertFalse(self.directory.exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_audio_conversion(self):
        with TemporaryDirectory() as td:
            sample = Path(td)/"sample.wav"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=frequency=440:duration=1",
                           "-c:a","pcm_s16le",str(sample)],check=True)
            for fmt in ("mp3", "m4a", "wav"):
                with self.subTest(fmt=fmt):
                    r = request("/api/local", sample.read_bytes(), query=f"format={fmt}&quality=192")
                    self.assertEqual(r["status"], "200 OK", r["body"][:300])
                    self.assertEqual(r["headers"]["Content-Type"], app.FORMATS[fmt])
                    self.assertIn("Grabaci%C3%B3n."+fmt,r["headers"]["Content-Disposition"])
                    target = Path(td)/("converted."+fmt)
                    target.write_bytes(r["body"])
                    out = subprocess.check_output(["ffprobe","-v","error","-show_entries",
                        "format=duration","-of","json",str(target)])
                    self.assertGreater(float(json.loads(out)["format"]["duration"]), 0.9)
        # Lock is released; another call can acquire it.
        self.assertTrue(app.SLOT.acquire(blocking=False))
        app.SLOT.release()

    def test_reject_invalid_media(self):
        if shutil.which("ffprobe") and shutil.which("ffmpeg"):
            r = request("/api/local", b"not valid media", query="format=mp3&quality=192")
            self.assertTrue(r["status"].startswith("422"))
            self.assertTrue(app.SLOT.acquire(blocking=False))
            app.SLOT.release()


if __name__ == "__main__":
    unittest.main()
