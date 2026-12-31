"""Offline checks. All media bytes come from FFmpeg's built-in test sources."""

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app
import engine

# Synthetic URL shapes only. These links are never opened.
SAMPLES = {
    "YouTube": "www.youtube.com/shorts/abcd0123456",
    "Instagram": "www.instagram.com/reel/example/",
    "Facebook": "www.facebook.com/reel/123456789012",
    "TikTok": "www.tiktok.com/@creator/video/1111111111111111111",
    "X / Twitter": "x.com/name/status/1234",
    "Reddit": "www.reddit.com/r/media/comments/ab1234/title/",
    "Pinterest": "in.pinterest.com/pin/12345678/",
    "Vimeo": "vimeo.com/123456",
    "Dailymotion": "dai.ly/x82142",
    "Twitch": "clips.twitch.tv/SampleClip",
    "Bluesky": "bsky.app/profile/example.com/post/12345678",
    "LinkedIn": "www.linkedin.com/posts/test_activity-12345678-abcd/",
    "Snapchat": "www.snapchat.com/spotlight/W7sdf",
    "Tumblr": "creator.tumblr.com/post/123456/sample",
    "Bilibili": "www.bilibili.com/video/BV10000000/",
    "Flickr": "www.flickr.com/photos/someone/1234567/",
    "Imgur": "imgur.com/abcd123",
    "Loom": "www.loom.com/share/" + "0" * 32,
    "Streamable": "streamable.com/abc12",
    "Likee": "likee.video/v/123456",
    "Weibo": "weibo.com/12345/abcdefg",
    "VK": "vk.com/video1234_4321",
}


class Links(unittest.TestCase):
    def test_examples_cover_every_site(self):
        self.assertEqual(set(SAMPLES), set(engine.SITES))
        for name, url in SAMPLES.items():
            with self.subTest(site=name):
                self.assertEqual(engine.resolve_post("https://" + url)[0], name)

    def test_post_from_playlist(self):
        url = "https://www.youtube.com/watch?v=abcd0123456"
        self.assertEqual(engine.resolve_post(url + "&list=something&index=3"), ("YouTube", url))

    def test_invalid_inputs(self):
        for url in [
            None,
            [],
            "file:///etc/hosts",
            "http://youtube.com/watch?v=abcd0123456",
            "https://127.0.0.1/test",
            "https://example.com/clip.mp4",
            "https://www.instagram.com/user/",
            "https://www.youtube.com/playlist?list=abc",
            "https://user:password@www.instagram.com/reel/example/",
            "https://www.instagram.com:123/reel/example/",
            "https://youtube.com.example.org/watch?v=abcd0123456",
            "https://example.org@127.0.0.1/a",
            "https://vimeo.com/123456\nextra",
            "https://vimeo.com/123" + "a" * 2048,
            "https://[broken",
        ]:
            with self.subTest(url=url), self.assertRaises(engine.MediaError):
                engine.resolve_post(url)

    def test_safe_title(self):
        self.assertEqual(engine.safe_title("../../name/clip\n:. "), "name clip")
        self.assertEqual(engine.safe_title("../.."), "Untitled")
        self.assertLessEqual(len(engine.safe_title("ह" * 300).encode()), 175)

    def test_output_choices(self):
        for fmt, choices in engine.QUALITY.items():
            for quality in choices:
                engine.validate(fmt, quality)
        for fmt, quality in (("mp3", "1080"), ("mp4", "-y"), ([], "320"), ("exe", "best")):
            with self.assertRaises(engine.MediaError):
                engine.validate(fmt, quality)

    def test_command_is_limited_to_one_item(self):
        url = "https://vimeo.com/123456"
        args = engine.source_command(url, "mp4", "720")
        self.assertEqual(args[-2:], ["--", url])
        self.assertIn("--ignore-config", args)
        self.assertIn("--no-plugin-dirs", args)
        self.assertIn("--no-playlist", args)
        self.assertIn("default,-generic", args)
        self.assertEqual(args[args.index("--playlist-end") + 1], "1")
        self.assertNotIn("--cookies", args)

    def test_cancel_stops_a_running_process(self):
        cancel = threading.Event()
        timer = threading.Timer(0.25, cancel.set)
        with tempfile.TemporaryDirectory() as tmp:
            timer.start()
            try:
                with self.assertRaises(engine.Cancelled):
                    engine.run(
                        [sys.executable, "-c", "import time; time.sleep(10)"],
                        Path(tmp),
                        cancel,
                        lambda line: None,
                        timeout=3,
                    )
            finally:
                timer.cancel()


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
class MediaRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        cls.source = root / "portrait.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=540x960:rate=12:duration=1",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=500:duration=1",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                "-shortest",
                str(cls.source),
            ],
            check=True,
        )
        cls.server = app.Server(0, root)
        cls.addClassCleanup(cls.server.server_close)
        serve(cls.server)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, path, data=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
        hdrs = {"X-PocketFetch": self.server.token}
        if isinstance(data, dict):
            hdrs["Content-Type"] = "application/json"
            data = json.dumps(data)
        hdrs.update(headers or {})
        try:
            conn.request("GET" if data is None else "POST", path, body=data, headers=hdrs)
            response = conn.getresponse()
            return response.status, response.read(), response.getheader("Content-Disposition", "")
        finally:
            conn.close()

    def wait_for(self, key):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            jobs = json.loads(self.request("/api/jobs")[1])["jobs"]
            job = next(j for j in jobs if j["id"] == key)
            if job["stage"] in app.FINAL:
                return job
            time.sleep(0.12)
        self.fail("Job did not finish")

    def test_local_exports_and_cleanup(self):
        for fmt, q, codec in [("mp4", "480", "aac"), ("mp3", "192", "mp3"), ("m4a", "128", "aac")]:
            with self.subTest(fmt=fmt):
                status, body, _ = self.request(
                    "/api/file",
                    self.source.read_bytes(),
                    {"X-Filename": "my%20clip.mp4", "X-Format": fmt, "X-Quality": q},
                )
                self.assertEqual(status, 202, body)
                key = json.loads(body)["id"]
                job = self.wait_for(key)
                self.assertEqual(job["stage"], "done", job)
                self.assertNotIn("folder", job)
                self.assertNotIn("url", job)
                status, content, name = self.request("/file/" + key)
                self.assertEqual(status, 200)
                self.assertIn("my%20clip." + fmt, name)
                self.assertEqual(len(content), job["size"])
                output = Path(self.tmp.name) / ("check." + fmt)
                output.write_bytes(content)
                video, audio, duration = engine.probe(output, threading.Event())
                self.assertAlmostEqual(duration, 1, delta=0.2)
                self.assertEqual(audio["codec_name"], codec)
                if fmt == "mp4":
                    self.assertEqual(video["width"], 480)
                    self.assertEqual(video["codec_name"], "h264")
                else:
                    self.assertIsNone(video)
                self.assertEqual(self.request("/api/remove", {"id": key})[0], 200)
                self.assertEqual(self.request("/file/" + key)[0], 404)
                self.assertFalse((Path(self.tmp.name) / key).exists())

    def test_bad_file_and_expiry(self):
        status, body, _ = self.request(
            "/api/file",
            b"not a media file",
            {"X-Filename": "bad.mp4", "X-Format": "mp4", "X-Quality": "best"},
        )
        self.assertEqual(status, 202)
        key = json.loads(body)["id"]
        self.assertEqual(self.wait_for(key)["stage"], "failed")
        self.assertEqual(self.request("/file/" + key)[0], 404)
        self.server.jobs.items[key].finished -= app.RETENTION + 1
        self.server.jobs.expire()
        self.assertNotIn(key, self.server.jobs.items)

    def test_local_boundary(self):
        self.assertEqual(self.request("/")[0], 200)
        for key, value in [
            ("X-PocketFetch", "wrong"),
            ("Origin", "https://other.example"),
            ("Host", "other.example"),
            ("Sec-Fetch-Site", "cross-site"),
        ]:
            self.assertEqual(self.request("/api/jobs", headers={key: value})[0], 403)
        self.assertEqual(self.request("/../app.py")[0], 404)
        self.assertEqual(self.request("/file/../../app.py")[0], 404)
        self.assertEqual(
            self.request(
                "/api/link", {"url": "https://localhost/test", "fmt": "mp4", "quality": "best"}
            )[0],
            400,
        )

    def test_real_downloader_against_local_fixture(self):
        # This test alone swaps in a loopback fixture and yt-dlp's generic reader.
        # No public site, external account, credentials or third-party video is used.
        files = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietFiles, directory=self.tmp.name))
        self.addCleanup(files.server_close)
        serve(files)
        self.addCleanup(files.shutdown)
        local = f"http://127.0.0.1:{files.server_port}/portrait.mp4"
        command = engine.source_command

        def fixture_args(url, fmt, q):
            args = command(url, fmt, q)
            args[args.index("default,-generic")] = "generic"
            return args

        with (
            patch.object(engine, "resolve_post", return_value=("Fixture", local)),
            patch.object(engine, "source_command", side_effect=fixture_args),
            patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}),
        ):
            status, body, _ = self.request(
                "/api/link", {"url": "https://vimeo.com/123456", "fmt": "mp4", "quality": "best"}
            )
            self.assertEqual(status, 202, body)
            key = json.loads(body)["id"]
            job = self.wait_for(key)
        self.assertEqual(job["stage"], "done", job)
        self.assertEqual(job["title"], "portrait")
        self.assertEqual(self.request("/file/" + key)[0], 200)
        self.assertEqual(self.request("/api/remove", {"id": key})[0], 200)


if __name__ == "__main__":
    unittest.main()
