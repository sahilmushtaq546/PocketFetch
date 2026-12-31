# PocketFetch

Save a public video to your device, extract audio from a post, or turn a recording into an MP4, MP3 or M4A file. PocketFetch runs on your computer or Android phone and opens in your browser.

[Android setup](#android) · [Desktop setup](#desktop) · [Supported links](#supported-links) · [Download ZIP](https://github.com/sahilmushtaq546/PocketFetch/archive/refs/heads/main.zip)

![PocketFetch showing link and file input, output formats, video quality and the download queue](preview.png)

## What you can do

- Paste a single public post URL or choose a video or audio file from your device.
- Save MP4 video up to the original quality, with optional 480p, 720p, 1080p and 2160p limits. Portrait and landscape clips keep their orientation.
- Extract MP3 at 128, 192 or 320 kbps, or M4A at 128, 192 or 256 kbps.
- Queue up to eight items, cancel active work and save finished files individually. Reloading the page keeps the queue while the local server is running.
- Convert local files offline after setup. Your original file stays untouched.

Only save media you own or have permission to download. Respect the source platform's terms. PocketFetch does not accept account credentials or browser cookies. It excludes live streams, protected and private posts, and age-restricted material.

## Android

Use [Termux](https://github.com/termux/termux-app#installation) on the phone where you want to run PocketFetch. From the Termux home directory, run these commands.

```sh
pkg update
pkg install git python python-pip ffmpeg nodejs-lts
git clone https://github.com/sahilmushtaq546/PocketFetch.git
cd PocketFetch
sh start.sh --no-browser
```

Open **http://127.0.0.1:8765** in Chrome on that phone. Keep Termux running until the files are saved. Press **Ctrl+C** in Termux to stop the server.

**Next time** you only need these two commands.

```sh
cd ~/PocketFetch
sh start.sh --no-browser
```

<details>
<summary>Phone par kaise use karein</summary>

1. Termux mein PocketFetch start karo aur Chrome mein upar wala address kholo.
2. **From link** mein apni public video ka link paste karo. Phone ki recording ke liye **Local file** chuno.
3. Video ke liye **MP4** aur audio ke liye **MP3** ya **M4A** chuno.
4. Quality select karke button dabao. **Downloads** mein **Save** aate hi file phone mein save kar lo.

<img src="mobile.png" alt="Mobile download queue with a video, MP3 and M4A ready to save" width="320">

</details>

## Desktop

Install [Python 3.11 or newer](https://www.python.org/downloads/) and [FFmpeg](https://ffmpeg.org/download.html) with both `ffmpeg` and `ffprobe` on your PATH. A build with H.264, AAC and MP3 encoding is recommended. For YouTube, install [Node.js 22+](https://nodejs.org/) or [Deno 2.3+](https://deno.com/). See [yt-dlp's JavaScript runtime notes](https://github.com/yt-dlp/yt-dlp/wiki/EJS).

[Download the project](https://github.com/sahilmushtaq546/PocketFetch/archive/refs/heads/main.zip) and extract the entire folder, or clone the repository.

```sh
git clone https://github.com/sahilmushtaq546/PocketFetch.git
cd PocketFetch
```

| System | Start PocketFetch |
| --- | --- |
| Windows | Double-click **start.cmd**. The Windows launcher uses `py -3`. |
| macOS or Linux | Run `sh start.sh` in the project folder. |

The launcher creates a Python virtual environment and installs the dependencies on first use. The app opens **http://127.0.0.1:8765**. If that port is busy, start with `sh start.sh --port 8787` or `start.cmd --port 8787` and open the address printed in the terminal.

<details>
<summary>Manual Python setup</summary>

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

On Windows use `py -3 -m venv .venv` and `.venv\Scripts\activate.bat` in Command Prompt. On Debian or Ubuntu, install `python3-venv` if Python cannot create the environment.

</details>

## Supported links

PocketFetch recognizes single-post URLs for 22 platforms. Recognition is covered by offline tests. Actual availability depends on the post, the site's current rules, region, and [yt-dlp](https://github.com/yt-dlp/yt-dlp). Some platforms require sign-in even to view a public post.

| Link type | Platforms |
| --- | --- |
| Video and short clips | YouTube, TikTok, Instagram, Facebook, Snapchat Spotlight, Likee |
| Social posts | X / Twitter, Reddit, Pinterest, Bluesky, LinkedIn, Tumblr, Weibo, VK |
| Video hosting, clips and recordings | Vimeo, Dailymotion, Twitch clips and recordings, Bilibili, Loom, Streamable |
| Video posts on image platforms | Flickr, Imgur |

Use the full HTTPS post URL. YouTube short links and Shorts work with the URL parser. A profile, channel or playlist alone is not a post. For posts with multiple media items, the app processes at most the first item. If a service restricts downloads, you can use **Local file** with a recording you already own.

## How it works

The browser talks to a Python process bound to `127.0.0.1`. The Python process runs [yt-dlp](https://github.com/yt-dlp/yt-dlp) for post links and [FFmpeg](https://ffmpeg.org/) for media processing. Compatible H.264/AAC streams are copied when possible. A quality limit applies to the shorter edge and never enlarges a smaller source.

- The app runs on a single device. GitHub hosts the source code. Do not expose the local server through a public proxy or port forward.
- Link jobs contact the source platform and its media servers. Local files are processed on the device. The app uses no tracking scripts, remote fonts or third-party conversion service.
- Each local source or individual remote stream is limited to 512 MiB. Clips may be up to two hours long. The worker checks temporary storage usage and stops a download or conversion stage after 30 minutes.
- Finished jobs expire after one hour or on normal shutdown. Choose **Save** to keep a copy in your browser's downloads. **Clear finished** only removes the temporary copies.
- Keep some free storage for both inputs and outputs. For large clips on a phone, a 720p export usually takes less work than 4K.

## Troubleshooting

| What happened | What to check |
| --- | --- |
| The app shows Disconnected | Check the terminal, start PocketFetch if necessary and reload the page. |
| A post is unavailable | Confirm that it is a public, permitted single post. For site changes, update yt-dlp and restart. |
| No audio track | The source may be silent. Choose MP4 to save a silent video. |
| Conversion failed | Check storage and run `ffmpeg -encoders` to confirm that your build includes libx264, AAC and libmp3lame. |

To refresh Python dependencies, run `.venv/bin/python -m pip install -U -r requirements.txt` or `.venv\Scripts\python.exe -m pip install -U -r requirements.txt` on Windows. Desktop users who need the extra codecs and networking libraries provided by yt-dlp's default extras can install `"yt-dlp[default]"` in that environment.

## Development

Run `python -m unittest -v` from the project directory with the virtual environment active. The tests generate a short portrait test pattern and tone, serve it on loopback, run a real yt-dlp transfer, then verify the resulting media with ffprobe. They also cover link recognition, invalid requests, cancellation, cleanup and isolation of the local API. The suite never downloads media from a social network.

| File | Responsibility |
| --- | --- |
| `app.py` | Loopback HTTP server, queue, temporary storage and downloads |
| `engine.py` | URL recognition, media selection, subprocess limits and conversion |
| `index.html`, `style.css`, `app.js` | Responsive interface with no build step |
| `test_pocketfetch.py` | Offline unit and integration tests |

For a bug report, include your OS, Python version, FFmpeg version, yt-dlp version and the visible error. Do not post account details, private URLs, cookies or personal recordings.
