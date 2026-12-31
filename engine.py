"""Local media engine. Each job owns one temporary folder and one tool at a time."""

import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from yt_dlp.extractor import get_info_extractor

# Map product names to known post extractors. Do not treat a profile or playlist
# as a request to save the first thing in someone's feed.
SITES = {
    "YouTube": (("youtube.com", "youtu.be", "youtube-nocookie.com"), ("Youtube",)),
    "Instagram": (("instagram.com",), ("Instagram",)),
    "Facebook": (("facebook.com",), ("Facebook", "FacebookReel")),
    "TikTok": (("tiktok.com",), ("TikTok", "TikTokVM")),
    "X / Twitter": (("x.com", "twitter.com"), ("Twitter",)),
    "Reddit": (("reddit.com", "redditmedia.com"), ("Reddit",)),
    "Pinterest": (
        (
            "pinterest.com",
            "pinterest.in",
            "pinterest.co.uk",
            "pinterest.de",
            "pinterest.ca",
            "pinterest.fr",
            "pinterest.it",
            "pinterest.com.au",
            "pinterest.es",
            "pinterest.jp",
            "pinterest.co.kr",
            "pinterest.com.mx",
            "pinterest.com.br",
            "pinterest.nz",
            "pinterest.ph",
            "pinterest.ch",
            "pinterest.at",
            "pinterest.cl",
            "pinterest.pt",
            "pinterest.ru",
        ),
        ("Pinterest",),
    ),
    "Vimeo": (("vimeo.com",), ("Vimeo",)),
    "Dailymotion": (("dailymotion.com", "dai.ly"), ("Dailymotion",)),
    "Twitch": (("twitch.tv",), ("TwitchClips", "TwitchVod")),
    "Bluesky": (("bsky.app",), ("Bluesky",)),
    "LinkedIn": (("linkedin.com",), ("LinkedIn",)),
    "Snapchat": (("snapchat.com",), ("SnapchatSpotlight",)),
    "Tumblr": (("tumblr.com",), ("Tumblr",)),
    "Bilibili": (("bilibili.com",), ("BiliBili",)),
    "Flickr": (("flickr.com",), ("Flickr",)),
    "Imgur": (("imgur.com",), ("Imgur",)),
    "Loom": (("loom.com",), ("Loom",)),
    "Streamable": (("streamable.com",), ("Streamable",)),
    "Likee": (("likee.video",), ("Likee",)),
    "Weibo": (("weibo.com", "weibo.cn"), ("Weibo",)),
    "VK": (("vk.com", "vkvideo.ru"), ("VK",)),
}
QUALITY = {
    "mp4": ("best", "2160", "1080", "720", "480"),
    "mp3": ("128", "192", "320"),
    "m4a": ("128", "192", "256"),
}
MIB = 1024 * 1024
INPUT_LIMIT = 512 * MIB
WORK_LIMIT = 2 * 1024 * MIB
TIME_LIMIT = 30 * 60
MAX_DURATION = 2 * 60 * 60
DEMUXERS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,ogg,wav,flac,aac,mp3,mpeg,mpegts,flv"
LOCAL_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist", DEMUXERS]


class MediaError(Exception):
    """A short, safe message that can be shown in the UI."""


class Cancelled(Exception):
    pass


def resolve_post(url):
    if not isinstance(url, str) or len(url) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise MediaError("Paste one complete public post link.")
    try:
        parts = urlsplit(url)
        if (
            not url.startswith("https://")
            or not parts.hostname
            or parts.port is not None
            or parts.username is not None
            or parts.password is not None
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", parts.netloc)
            or parts.hostname.endswith((".onion", ".local", ".localhost"))
            or "." not in parts.hostname
        ):
            raise ValueError
    except ValueError:
        raise MediaError("Use an HTTPS post link without credentials or a custom port.") from None
    for site, (hosts, names) in SITES.items():
        if not any(parts.hostname == h or parts.hostname.endswith("." + h) for h in hosts):
            continue
        if site == "YouTube":
            # Share links often contain a Mix or playlist. Keep only the chosen clip.
            params = [
                (k, v)
                for k, v in parse_qsl(parts.query)
                if k not in {"list", "index", "start_radio", "si"}
            ]
            url = parts._replace(query=urlencode(params), fragment="").geturl()
        if any(get_info_extractor(name).suitable(url) for name in names):
            return site, url
    raise MediaError("Unrecognized link. Use a single post URL or choose Local file.")


def validate(fmt, quality):
    if not isinstance(fmt, str) or fmt not in QUALITY or quality not in QUALITY[fmt]:
        raise MediaError("Choose an available format and quality.")


def safe_title(value):
    value = "".join(c if c.isprintable() else " " for c in str(value))
    value = re.sub(r'[<>:"/\\|?*]+', " ", unicodedata.normalize("NFC", value))
    value = " ".join(value.split()).strip(". ")[:90]
    while len(value.encode("utf8")) > 175:
        value = value[:-1]
    return value.strip(". ") or "Untitled"


def source_command(url, fmt, quality):
    # Use a fixed output name. No source metadata is interpreted as a local path.
    video = fmt == "mp4"
    order = "res" if quality == "best" or not video else f"res:{quality}"
    runtimes = ["--js-runtimes", "node"] if shutil.which("node") else []
    return [
        sys.executable,
        "-m",
        "yt_dlp",
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-remote-components",
        "--no-cache-dir",
        "--use-extractors",
        "default,-generic",
        *runtimes,
        "--no-playlist",
        "--playlist-end",
        "1",
        "--no-wait-for-video",
        "--age-limit",
        "13",
        "--match-filters",
        f"!is_live & !is_upcoming & !has_drm & duration<=?{MAX_DURATION} & availability=?public",
        "--max-filesize",
        str(INPUT_LIMIT),
        "--socket-timeout",
        "18",
        "--retries",
        "2",
        "--fragment-retries",
        "2",
        "--abort-on-unavailable-fragments",
        "--no-simulate",
        "--no-warnings",
        "--no-colors",
        "--newline",
        "--progress",
        "--progress-delta",
        "0.35",
        "--progress-template",
        "download:bytes %(progress.downloaded_bytes)s %(progress.total_bytes)s %(progress.total_bytes_estimate)s",
        "--print",
        "before_dl:title %(title)j",
        "--print",
        "after_move:file %(filepath)j",
        "--merge-output-format",
        "mkv",
        "--output",
        "source.%(ext)s",
        "--format",
        "bv*+ba/b/bv" if video else "ba/b",
        "--format-sort",
        f"{order},vcodec:h264,acodec:aac" if video else "abr,acodec:aac",
        "--",
        url,
    ]


def terminate(proc):
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=5,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def working_size(folder):
    size = 0
    for entry in folder.iterdir():
        try:
            size += entry.stat().st_size
        except FileNotFoundError:
            # A .part file may have been merged or renamed while walking.
            continue
    return size


def run(args, folder, cancel, on_line, timeout=TIME_LIMIT):
    """Drain output while the main worker enforces cancellation and resource limits."""
    if cancel.is_set():
        raise Cancelled
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    with subprocess.Popen(
        args,
        cwd=folder,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf8",
        errors="replace",
        start_new_session=(os.name != "nt"),
    ) as proc:
        failures = []

        def consume():
            try:
                for line in proc.stdout:
                    on_line(line.rstrip())
            except Exception as exc:  # noqa: BLE001 - relay worker errors to caller
                failures.append(exc)

        reader = threading.Thread(target=consume, daemon=True)
        reader.start()
        end = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                if cancel.wait(0.25):
                    raise Cancelled
                if failures:
                    raise failures[0]
                if time.monotonic() > end:
                    raise MediaError("Processing timed out. Try a shorter clip.")
                if working_size(folder) > WORK_LIMIT:
                    raise MediaError("This clip needs too much temporary space. Try a smaller one.")
                if shutil.disk_usage(folder).free < 128 * MIB:
                    raise MediaError("Free some device storage before trying again.")
        finally:
            terminate(proc)
            reader.join(timeout=3)
        if failures:
            raise failures[0]
        return proc.returncode


def fetch(url, fmt, quality, folder, cancel, update):
    _, url = resolve_post(url)
    update(stage="connecting", progress=0)
    target = None
    message = "This post is unavailable. Check the public link or use your own local file."

    def read(line):
        nonlocal target, message
        if line.startswith("title "):
            update(title=safe_title(json.loads(line[6:])), stage="downloading")
        elif line.startswith("file "):
            target = Path(json.loads(line[5:]))
        elif line.startswith("bytes "):
            digits = [int(n) if n.isdigit() else 0 for n in line.split()[1:]]
            if len(digits) != 3:
                return
            count, total, estimate = digits
            if count > INPUT_LIMIT:
                raise MediaError("The source exceeds the 512 MiB limit.")
            pct = min(74, round(74 * count / (total or estimate))) if total or estimate else 0
            update(stage="downloading", progress=pct)
        elif "ERROR:" in line:
            lower = line.lower()
            if any(
                s in lower
                for s in (
                    "private",
                    "log in",
                    "sign in",
                    "login",
                    "cookies",
                    "drm",
                    "age-restricted",
                )
            ):
                message = "Access is restricted. Choose a public post you have permission to save."
            elif any(s in lower for s in ("too many requests", "429", "rate limit")):
                message = "The platform is limiting requests. Please try again later."
            elif "requested format" in lower or "no video formats" in lower:
                message = "No suitable media stream is available for this post."
            elif "timed out" in lower or "network is unreachable" in lower:
                message = "The source did not respond. Check your connection."

    result = run(source_command(url, fmt, quality), folder, cancel, read)
    if result or target is None:
        raise MediaError(message)
    target = (folder / target).resolve()
    if (
        target.parent != folder.resolve()
        or not target.name.startswith("source.")
        or not target.is_file()
        or target.stat().st_size > 2 * INPUT_LIMIT
    ):
        raise MediaError("The source could not be saved within the size limit.")
    return target


def probe(source, cancel):
    lines = []
    status = run(
        [
            "ffprobe",
            "-v",
            "error",
            *LOCAL_INPUT,
            "-show_entries",
            "stream=index,codec_type,codec_name,width,height,pix_fmt:stream_disposition=attached_pic:format=duration",
            "-of",
            "json",
            str(source),
        ],
        source.parent,
        cancel,
        lines.append,
        timeout=30,
    )
    if status:
        raise MediaError("Cannot read this media file. Try an MP4, WebM, MOV or audio file.")
    data = json.loads("\n".join(lines))
    streams = data.get("streams", [])
    video = next(
        (
            s
            for s in streams
            if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    duration = float(data.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or duration <= 0 or duration > MAX_DURATION:
        raise MediaError("Choose a recording with a known duration of up to two hours.")
    return video, audio, duration


def convert(source, fmt, quality, cancel, update, remote=False):
    validate(fmt, quality)
    start = 75 if remote else 1
    update(stage="converting", progress=start)
    video, audio, duration = probe(source, cancel)
    output = source.parent / f"export.{fmt}"
    args = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-nostats",
        "-y",
        *LOCAL_INPUT,
        "-i",
        str(source),
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-sn",
        "-dn",
    ]
    if fmt == "mp4":
        if not video:
            raise MediaError("This file has no video track. Select Audio instead.")
        w, h = video["width"], video["height"]
        if not w or not h or w * h > 4096 * 4096:
            raise MediaError("Unsupported frame size.")
        scale = 1 if quality == "best" else min(1, int(quality) / min(w, h))
        args += ["-map", f"0:{video['index']}"]
        if scale == 1 and video["codec_name"] == "h264" and video.get("pix_fmt") == "yuv420p":
            args += ["-c:v", "copy"]
        else:
            # ffmpeg autorotates phone footage. Scale from its displayed dimensions.
            vf = f"scale=max(2\\,trunc(iw*{scale}/2)*2):max(2\\,trunc(ih*{scale}/2)*2)"
            args += [
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-threads",
                "3",
            ]
        if audio:
            args += [
                "-map",
                f"0:{audio['index']}",
                "-c:a",
                "copy" if audio["codec_name"] == "aac" else "aac",
            ]
        args += ["-movflags", "+faststart"]
    else:
        if not audio:
            raise MediaError("No audio track was found in this clip.")
        args += [
            "-map",
            f"0:{audio['index']}",
            "-vn",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame" if fmt == "mp3" else "aac",
            "-b:a",
            f"{quality}k",
        ]
        if fmt == "m4a":
            args += ["-movflags", "+faststart"]

    def read(line):
        if line.startswith("out_time_us="):
            us = line.partition("=")[2]
            if us.isdigit():
                update(progress=min(99, start + int((99 - start) * int(us) / (duration * 1e6))))

    if run([*args, "-progress", "pipe:1", str(output)], source.parent, cancel, read):
        raise MediaError("Conversion failed. Check the file and your FFmpeg codecs.")
    if not output.exists() or not output.stat().st_size:
        raise MediaError("No playable output was created.")
    return output
