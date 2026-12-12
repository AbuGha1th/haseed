"""Haseed — a small local web page for downloading videos with yt-dlp.

Start it with start.command (Mac) or start.bat (Windows).
"""
import json
import re
import secrets
import socket
import time
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote
from urllib.request import Request, urlopen

ROOT = os.path.dirname(os.path.abspath(__file__))
# Tools installed into the venv (deno) must be on PATH for yt-dlp to find them
os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")
try:
    import static_ffmpeg
    static_ffmpeg.add_paths(weak=True)  # use a system ffmpeg if there is one, else a bundled copy
except ImportError:
    pass
import yt_dlp  # noqa: E402

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
DESKTOP = os.path.expanduser("~/Desktop")
OUT = os.environ.get("HASEED_OUT") or os.path.join(DESKTOP if os.path.isdir(DESKTOP) else os.path.expanduser("~"), "Haseed")
IS_ANDROID_APP = bool(os.environ.get("HASEED_ANDROID"))
APP_KEY = os.environ.get("HASEED_APP_KEY")
PORT = int(os.environ.get("PORT", 8788))
HAS_FFMPEG = shutil.which("ffmpeg") is not None
JS = {"deno": {}, "node": {}}

def pick_format(kind):
    """kind is 'audio', 'best', or a max height like '2160'."""
    if kind == "audio":
        return "ba/b"
    if kind.isdigit():
        h = int(kind)
        return f"bv*[height<={h}]+ba/b[height<={h}]/wv*+ba/w"  # none that small: take the smallest there is
    return "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b"  # unknown sizes: stay at 1080p or below


# Haseed refuses adult content, three ways:
# 1. these sites, named as yt-dlp names them (its own 18+ marking also catches general
#    sites like YouTube or Reddit, so this list is picked by hand from it),
ADULT_SITES = frozenset("""
    AlphaPorno Beeg BehindKink BongaCams CAM4 Camsoda Chaturbate DrTuber EMPFlix Eporner
    EroProfile Erocast FourTube Fux HellPorno Iwara LoveHomePorn MovieFap Murrtube MyVidster
    NonkTube NoodleMagazine NubilesPorn Nuvid PeekVids PlayVids PornFlip PornHub PornTop
    PornTube Pornbox PornerBros PornoVoisines PornoXO Pornotube Pr0gramm RedGifs RedTube
    Rule34Video Scrolller Sexu Slutload SpankBang Stripchat SunPorno TNAFlix TNAFlixNetworkEmbed
    ThisVid ThisVidPlaylist Toypics Tube8 Txxx XHamster XHamsterEmbed XNXX XVideos
    XVideosQuickies XXXYMovies YouJizz YouPorn ZenPorn
""".split())
# 2. any site whose address contains one of these words (for sites yt-dlp doesn't name),
ADULT_ADDRESS = re.compile(
    r"porn|xxx|nsfw|hentai|onlyfans|fansly|xvideo|xnxx|xhamster|redtube|youjizz|camgirl|rule34"
    r"|(?:^|[.-])(?:sex|nude|erotic|milf)")  # these only at the start of a name part: not "essex"
# 3. any single video a site marks 18+ (yt-dlp's age_limit), e.g. on YouTube or Reddit.
AGE_LIMIT = 17
BLOCKED = "Haseed doesn't download adult content"

# Music services are refused the same way, by yt-dlp's name for them and by address.
# Podcast and radio sites stay allowed: many carry lessons and talks.
MUSIC_SITES = frozenset("""
    Audiomack AudiomackAlbum Audius AudiusPlaylist AudiusProfile AudiusTrack Bandcamp BandcampAlbum
    BandcampUser BandcampWeekly Bandlab BandlabPlaylist Beatport Clyp DiscogsReleasePlaylist EpidemicSound
    GameJoltGameSoundtrack Genius GeniusLyrics HearThisAt Hungama HungamaAlbumPlaylist HungamaSong
    IdagioPersonalPlaylist IdagioPlaylist IdagioTrack Jamendo JamendoAlbum JioSaavnAlbum JioSaavnArtist
    JioSaavnPlaylist JioSaavnSong LastFM LastFMPlaylist LastFMUser MailRuMusic MailRuMusicSearch MelonVOD
    Mixcloud MixcloudPlaylist MixcloudUser MonsterSirenHypergryphMusic NetEaseMusic NetEaseMusicAlbum
    NetEaseMusicList NetEaseMusicMv NetEaseMusicSinger QQMusic QQMusicAlbum QQMusicPlaylist QQMusicSinger
    QQMusicToplist QQMusicVideo RadioJavan ReverbNation RinseFMArtistPlaylist Soundcloud SoundcloudEmbed
    SoundcloudPlaylist SoundcloudRelated SoundcloudSearch SoundcloudSet SoundcloudTrackStation SoundcloudUser
    SoundcloudUserPermalink TikTokSound Vevo VevoPlaylist YandexMusicAlbum YandexMusicArtistAlbums
    YandexMusicArtistTracks YandexMusicPlaylist YandexMusicTrack YoutubeMusicSearchURL ZingMp3ChartMusicVideo
""".split())
MUSIC_HOSTS = ("music.youtube.com", "spotify.com", "deezer.com", "music.apple.com", "itunes.apple.com",
               "tidal.com", "anghami.com", "shazam.com", "soundcloud.com", "bandcamp.com", "audiomack.com",
               "boomplay.com", "gaana.com", "jiosaavn.com", "mixcloud.com", "napster.com", "qobuz.com",
               "last.fm", "genius.com", "music.amazon.com", "music.yandex.ru", "music.yandex.com", "vevo.com",
               "zingmp3.vn", "music.163.com", "y.qq.com", "pandora.com", "iheart.com", "beatport.com")
MUSIC = "Haseed doesn't download from music sites"
_SITES = list(yt_dlp.extractor.gen_extractor_classes())


def check_allowed(url):
    host = (urlparse(url).hostname or "").lower()
    site = next((ie.ie_key() for ie in _SITES if ie.ie_key() != "Generic" and ie.suitable(url)), None)
    if site in ADULT_SITES or ADULT_ADDRESS.search(host):
        raise RuntimeError(BLOCKED)
    if site in MUSIC_SITES or any(host == h or host.endswith("." + h) for h in MUSIC_HOSTS):
        raise RuntimeError(MUSIC)


BAD_TIME = "Clip times should look like 1:05 or 1:02:03"
BAD_CLIP = "The end must come after the start"
NO_VIDEOS = "This playlist has no videos"
NESTED = "Open a playlist or the channel's Videos tab"


def parse_time(s):
    """'90' -> 90, '1:05' -> 65, '1:02:03' -> 3723, '' -> None. Arabic-Indic digits work too."""
    s = (s or "").strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) > 3 or not all(p.replace(".", "", 1).isdigit() for p in parts):
        raise RuntimeError(BAD_TIME)
    total = 0
    for p in parts:
        total = total * 60 + float(p)
    return total


def clock(s):
    """65 -> '1-05', for file names (no colons: Windows refuses them)."""
    return f"{int(s) // 60}-{int(s) % 60:02d}"


def trunc(s, n=200):
    """Cut to n bytes, not letters: Arabic is 2 bytes each, and file names stop at 255."""
    return s.encode()[:n].decode(errors="ignore").strip()


def nice_title(info):
    """Instagram & co. call every post 'Video by someone'; name those by account, caption and date."""
    title = (info.get("title") or "").strip()
    if title and not re.match(r"(Video|Post|Reel|Photo|Story) by ", title):
        return title
    who = info.get("uploader") or info.get("channel") or info.get("uploader_id") or ""
    d = info.get("upload_date") or ""
    date = f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 else ""
    cap = (info.get("description") or "").strip().split("\n")[0]
    cap = " ".join(re.sub(r"https?://\S+|[#@]\S+", "", cap).split())
    if len(cap) > 60:
        cap = cap[:60].rsplit(" ", 1)[0] + "…"
    return " - ".join(p for p in (who, cap, date) if p) or title or "Video"


def video_entries(info):
    """The videos of a flat-listed playlist. A channel's front page lists its tabs instead: refuse those."""
    entries = [e for e in info.get("entries") or [] if e]
    if any(e.get("_type") == "playlist" or str(e.get("ie_key", "")).endswith(("Tab", "Playlist", "Channel", "User"))
           for e in entries):
        raise RuntimeError(NESTED)
    urls = [e.get("webpage_url") or e.get("url") for e in entries]
    urls = [u for u in urls if u]
    if not urls:
        raise RuntimeError(NO_VIDEOS)
    return urls


def look_up(url):
    check_allowed(url)
    # extract_flat: a playlist lists its videos without opening each one (fast); single videos are unaffected
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True, "js_runtimes": JS,
                           "age_limit": AGE_LIMIT, "extract_flat": "in_playlist"}) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info or info.get("extractor_key") in ADULT_SITES or (info.get("age_limit") or 0) > AGE_LIMIT:
        raise RuntimeError(BLOCKED)
    if info.get("extractor_key") in MUSIC_SITES:
        raise RuntimeError(MUSIC)
    return info


def probe(url):
    info = look_up(url)
    if info.get("_type") == "playlist":
        urls = video_entries(info)
        thumbs = info.get("thumbnails") or (info.get("entries") or [{}])[0].get("thumbnails") or [{}]
        return {
            "playlist": True,
            "title": info.get("title"),
            "uploader": info.get("uploader") or info.get("channel"),
            "site": info.get("extractor_key"),
            "count": len(urls),
            "thumbnail": thumbs[-1].get("url"),
            # sizes vary per video; each takes the biggest it has up to the one picked
            "qualities": [{"label": f"{h}p", "height": h} for h in (1080, 720, 480, 360)],
        }
    # Name each size by its width, so odd sizes (e.g. 3600x2026) still read as "4K"
    names = [(3200, "4K"), (2300, "1440p"), (1700, "1080p"), (1100, "720p"), (750, "480p"), (560, "360p")]
    qualities = {}
    for f in info.get("formats") or []:
        w, h = f.get("width"), f.get("height")
        if not (w and h):
            continue
        label = next((n for limit, n in names if max(w, h) >= limit), None)
        if label and h > qualities.get(label, 0):
            qualities[label] = h
    ranked = [(n, qualities[n]) for _, n in names if n in qualities]
    return {
        "title": nice_title(info),
        "uploader": info.get("uploader") or info.get("channel"),
        "site": info.get("extractor_key"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "description": info.get("description"),
        "qualities": [{"label": n, "height": h} for n, h in ranked],
    }


JOBS = {}


def fetch(url, kind, job, start=None, end=None):
    check_allowed(url)
    if start is not None and end is not None and end <= start:
        raise RuntimeError(BAD_CLIP)
    tmp = tempfile.mkdtemp(prefix="haseed-")

    def on_progress(d):
        if job.get("cancel"):
            raise yt_dlp.utils.DownloadCancelled()
        if d["status"] not in ("downloading", "finished"):
            return
        info = d.get("info_dict", {})
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        frac = 1 if d["status"] == "finished" else (d.get("downloaded_bytes", 0) / total if total else 0)
        frac = min(frac, 1)
        # YouTube etc. send video and audio as two files, one after the other.
        # Show one bar across both: video fills 0-90%, the (small) audio 90-100%.
        if kind != "audio" and info.get("acodec") == "none":
            label, percent = "Downloading video", 90 * frac
        elif kind != "audio" and info.get("vcodec") == "none":
            label, percent = "Downloading audio", 90 + 10 * frac
        else:
            label, percent = "Downloading", 100 * frac
        job.update(stage="downloading", label=label, percent=round(percent, 1),
                   speed=d.get("speed"), eta=d.get("eta"))

    def on_post(d):
        if d["status"] == "started":
            names = {"Merger": "Joining video and audio", "FFmpegExtractAudio": "Making the MP3"}
            if d.get("postprocessor") in names:
                job.update(stage="processing", label=names[d["postprocessor"]], percent=None, speed=None, eta=None)

    opts = {
        "quiet": True,
        "noprogress": True,
        "progress_hooks": [on_progress],
        "postprocessor_hooks": [on_post],
        "noplaylist": True,
        "js_runtimes": JS,
        "age_limit": AGE_LIMIT,
        "format": pick_format(kind),
        # Highest resolution first; at equal resolution prefer H.264 + AAC, which
        # QuickTime plays (YouTube's 1440p/4K is VP9/AV1 only and gets converted)
        "format_sort": ["res", "vcodec:h264", "acodec:aac"],
        "outtmpl": os.path.join(tmp, "%(title).200B.%(ext)s"),  # bytes, not letters: Arabic is 2 bytes each, and names stop at 255
    }
    if HAS_FFMPEG:
        if kind == "audio":
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
        else:
            opts["merge_output_format"] = "mp4"
    clip = start is not None or end is not None
    if clip:
        # only that part is downloaded; cuts made exact (re-encoded at the cut points), not at the nearest keyframe
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(start or 0, end or float("inf"))])
        opts["force_keyframes_at_cuts"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url)
        files = [os.path.join(tmp, f) for f in os.listdir(tmp)]
        if not files:
            raise RuntimeError("Nothing was downloaded")
        path = max(files, key=os.path.getsize)
        name = nice_title(info or {}) + (f" ({clock(start or 0)} to {clock(end) if end else 'end'})" if clip else "")
        named = os.path.join(tmp, trunc(yt_dlp.utils.sanitize_filename(name)) + os.path.splitext(path)[1])
        os.rename(path, named)
        path = named
        if HAS_FFMPEG and kind != "audio":
            path = make_playable(path, job)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)  # failed or stopped: drop the half-downloaded parts
        raise
    return tmp, path


# Codecs QuickTime (and iPhone) can play inside an MP4
OK_VIDEO = {"h264", "hevc"}
OK_AUDIO = {"aac", "mp3", "alac"}


def make_playable(path, job):
    """Convert to H.264/AAC MP4 if the download uses codecs QuickTime can't play."""
    height = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height", "-of", "csv=p=0", path],
        capture_output=True, text=True).stdout.strip()
    height = int(height) if height.isdigit() else 1080
    # ~1.5x YouTube's own VP9 rates; 45M made a 78-min 4K lecture 26.7 GB
    bitrate = "24M" if height > 1440 else "12M" if height > 1080 else "6M"
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "csv=p=0", path],
        capture_output=True, text=True).stdout.split()
    codecs = [line.split(",")[:2] for line in out if "," in line]  # newer ffprobe can append side-data fields
    video = [c for c, t in codecs if t == "video"]
    audio = [c for c, t in codecs if t == "audio"]
    v_ok = all(c in OK_VIDEO for c in video)
    a_ok = all(c in OK_AUDIO for c in audio)
    if v_ok and a_ok and path.endswith(".mp4"):
        return path
    fixed = os.path.splitext(path)[0] + ".playable.mp4"
    duration = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True, text=True).stdout.strip()
    duration = float(duration) if duration.replace(".", "", 1).isdigit() else 0
    job.update(stage="converting", label="Converting for QuickTime", percent=0, speed=None, eta=None)
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostats", "-progress", "pipe:1", "-i", path, "-map", "0:v:0?", "-map", "0:a:0?"]
    # Mac: fast hardware encoder. Elsewhere: x264, which every ffmpeg build has
    encoder = ["h264_videotoolbox", "-b:v", bitrate] if IS_MAC else ["libx264", "-preset", "veryfast", "-crf", "20"]
    cmd += ["-c:v", "copy"] if v_ok else ["-c:v", *encoder, "-tag:v", "avc1"]
    cmd += ["-c:a", "copy"] if a_ok else ["-c:a", "aac", "-b:a", "192k"]
    cmd += ["-movflags", "+faststart", fixed]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    for line in proc.stdout:
        if job.get("cancel"):
            proc.kill()
            raise RuntimeError("Stopped")
        if line.startswith("out_time_us=") and duration:
            us = line.split("=")[1].strip()
            if us.isdigit():
                job["percent"] = round(min(100, int(us) / 1e6 / duration * 100), 1)
    if proc.wait():
        raise RuntimeError("Converting the video failed")
    os.remove(path)
    final = fixed.replace(".playable.mp4", ".mp4")
    os.rename(fixed, final)
    return final


def tidy(name):
    # yt-dlp swaps | and / in titles for look-alikes (｜ ⧸); show them as plain dashes
    return re.sub(r"\s*[｜⧸]+\s*", " - ", name)


def save(path, folder="", prefix=""):
    out = os.path.join(OUT, folder)
    os.makedirs(out, exist_ok=True)
    name = prefix + tidy(os.path.basename(path))
    dest = os.path.join(out, name)
    base, ext = os.path.splitext(name)
    n = 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(out, f"{base} ({n}){ext}")
    shutil.move(path, dest)
    return os.path.basename(dest)


class PlaylistPart:
    """Stands in for the job while one video of a playlist downloads: its 0-100% becomes a slice of the whole."""
    def __init__(self, job, i, n):
        self.job, self.i, self.n = job, i, n

    def update(self, **kw):
        if kw.get("percent") is not None:
            kw["percent"] = round((self.i + kw["percent"] / 100) / self.n * 100, 1)
        self.job.update(kw)

    def __setitem__(self, k, v):
        self.update(**{k: v})

    def get(self, k, default=None):
        return self.job.get(k, default)


def fetch_playlist(url, kind, job):
    """Each video in turn, numbered, into a folder named after the playlist. Skips ones that fail."""
    info = look_up(url)
    urls = video_entries(info)
    folder = trunc(tidy(yt_dlp.utils.sanitize_filename(info.get("title") or "Playlist")), 150)
    failed = 0
    for i, u in enumerate(urls):
        if job.get("cancel"):
            raise RuntimeError("Stopped")
        job.update(item=i + 1, items=len(urls))
        tmp = None
        try:
            tmp, path = fetch(u, kind, PlaylistPart(job, i, len(urls)))
            save(path, folder, f"{i + 1:0{max(2, len(str(len(urls))))}d} - ")
        except Exception:
            if job.get("cancel"):
                raise
            failed += 1  # private, removed or blocked: carry on with the rest
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
    if failed == len(urls):
        raise RuntimeError("None of the videos could be downloaded")
    return folder, failed


def run_job(job, url, kind, start="", end="", playlist=False):
    tmp = None
    try:
        if playlist:
            folder, failed = fetch_playlist(url, kind, job)
            job.update(stage="done", label="Saved", percent=100, saved=folder, failed=failed, speed=None, eta=None)
        else:
            tmp, path = fetch(url, kind, job, parse_time(start), parse_time(end))
            job.update(stage="done", label="Saved", percent=100, saved=save(path), speed=None, eta=None)
    except Exception as e:
        job.update(stage="cancelled" if job.get("cancel") else "error", error=clean(e))
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


# Phone mode: off until switched on from the computer; a second listener on the
# Wi-Fi address, guarded by a PIN. Everything resets when Haseed restarts.
PHONE = {"on": False, "pin": None, "tokens": set(), "fails": 0, "locked_until": 0, "url": None}


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # no packet is sent; this just picks the Wi-Fi interface
        return s.getsockname()[0]


def phone_on():
    if PHONE["on"]:
        return
    ip = lan_ip()
    srv = ThreadingHTTPServer((ip, PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    PHONE.update(on=True, pin=f"{secrets.randbelow(10**6):06d}", url=f"http://{ip}:{PORT}")


def check_pin(pin):
    """Returns a login token, or None. Five wrong tries lock phones out for 10 minutes."""
    if time.time() < PHONE["locked_until"]:
        return None
    if PHONE["pin"] and secrets.compare_digest(pin, PHONE["pin"]):
        PHONE["fails"] = 0
        token = secrets.token_urlsafe(24)
        PHONE["tokens"].add(token)
        return token
    PHONE["fails"] += 1
    if PHONE["fails"] >= 5:
        PHONE.update(fails=0, locked_until=time.time() + 600)
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def has_cookie(self, name, value):
        return any(secrets.compare_digest(p.strip(), f"{name}={value}") for p in self.headers.get("Cookie", "").split(";"))

    def phone_token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "haseed" and v in PHONE["tokens"]:
                return v
        return None

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def from_website(self, path):
        """True for requests a website could make: another address pointing here (DNS rebinding),
        or another site calling the API. Opening the page from a link is fine."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        ours = {"localhost", "127.0.0.1", "::1"}
        if PHONE["on"]:
            ours.add(urlparse(PHONE["url"]).hostname)
        if host not in ours:
            return True
        return path not in ("/", "/index.html") and self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if self.from_website(u.path) or (APP_KEY and not self.has_cookie("haseed_app", APP_KEY)):
            return self._json(403, {"error": "Haseed only answers its own page"})
        local = self.is_local()
        # Phones may load the page and log in; everything else needs the PIN first
        if not local and u.path not in ("/", "/index.html", "/api/whoami", "/api/login") and not self.phone_token():
            return self._json(401, {"error": "Enter the PIN shown on your computer"})
        if u.path == "/api/whoami":
            info = {"local": local, "authed": local or bool(self.phone_token()), "app": IS_ANDROID_APP}
            if local:
                info["phone"] = {k: PHONE[k] for k in ("on", "pin", "url")}
            return self._json(200, info)
        if u.path == "/api/login":
            if local:
                return self._json(200, {"ok": True})
            token = check_pin(q.get("pin", ""))
            if not token:
                locked = time.time() < PHONE["locked_until"]
                return self._json(403, {"error": "Too many wrong tries. Wait 10 minutes." if locked else "Wrong PIN"})
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", f"haseed={token}; Path=/; HttpOnly; SameSite=Strict")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if u.path == "/api/phone":
            if not local:
                return self._json(403, {"error": "Only from the computer"})
            try:
                phone_on()
            except OSError as e:
                return self._json(500, {"error": f"Couldn't open phone mode: {e}"})
            return self._json(200, {k: PHONE[k] for k in ("on", "pin", "url")})
        if u.path == "/api/recent":
            try:
                names = [n for n in os.listdir(OUT) if not n.startswith(".") and os.path.isfile(os.path.join(OUT, n))]
            except OSError:
                names = []
            names.sort(key=lambda n: os.path.getmtime(os.path.join(OUT, n)), reverse=True)
            return self._json(200, {"files": names[:5]})
        if u.path == "/api/file":
            path = os.path.join(OUT, os.path.basename(q.get("name", "")))
            if not os.path.isfile(path):
                return self._json(404, {"error": "That file is no longer in the Haseed folder"})
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4" if path.endswith(".mp4") else "application/octet-stream")
            self.send_header("Content-Length", str(os.path.getsize(path)))
            # _ for spaces: some phone browsers (DuckDuckGo on iPhone) drop spaces from Arabic names
            phone_name = re.sub(r"\s+", "_", os.path.basename(path))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(phone_name)}")
            self.end_headers()
            with open(path, "rb") as f:
                shutil.copyfileobj(f, self.wfile)
            return
        if u.path in ("/", "/index.html"):
            with open(os.path.join(ROOT, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/thumb":
            # Serve the thumbnail from our own address so the page may read its colours
            src = q.get("url", "")
            if urlparse(src).scheme not in ("http", "https"):
                return self._json(400, {"error": "bad thumbnail address"})
            try:
                with urlopen(Request(src, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
                    kind, body = r.headers.get("Content-Type", ""), r.read(5_000_000)
            except Exception as e:
                return self._json(502, {"error": clean(e)})
            if not kind.startswith("image/"):
                return self._json(415, {"error": "not an image"})
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/info":
            try:
                self._json(200, probe(q.get("url", "")))
            except Exception as e:
                self._json(400, {"error": clean(e)})
        elif u.path == "/api/start":
            job_id = uuid.uuid4().hex[:12]
            JOBS[job_id] = {"stage": "starting", "label": "Starting", "percent": 0}
            threading.Thread(target=run_job, args=(JOBS[job_id], q.get("url", ""), q.get("kind", "best"),
                                                   q.get("start", ""), q.get("end", ""), q.get("playlist") == "1"),
                             daemon=True).start()
            self._json(200, {"id": job_id})
        elif u.path == "/api/cancel":
            job = JOBS.get(q.get("id", ""))
            if job:
                job["cancel"] = True
            self._json(200 if job else 404, {"ok": bool(job)})
        elif u.path == "/api/reveal":
            if not local:
                return self._json(403, {"error": "Only from the computer"})
            path = os.path.join(OUT, os.path.basename(q.get("name", "")))
            if not os.path.exists(path):  # a file, or a playlist's folder
                return self._json(404, {"error": "That file is no longer in the Haseed folder"})
            if IS_WIN:
                subprocess.run(["explorer", "/select,", path])
            elif IS_MAC:
                subprocess.run(["open", "-R", path])
            else:
                subprocess.run(["xdg-open", OUT])
            self._json(200, {"ok": True})
        elif u.path == "/api/progress":
            job = JOBS.get(q.get("id", ""))
            self._json(200 if job else 404, job or {"error": "unknown download"})
        else:
            self._json(404, {"error": "not found"})


def clean(e):
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")  # drop terminal colour codes
    return msg.split("; please report")[0][:300]


def main():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        webbrowser.open(f"http://localhost:{PORT}")
        sys.exit(f"Haseed is already running at http://localhost:{PORT}")
    if not os.environ.get("HASEED_NO_BROWSER"):
        threading.Timer(1, webbrowser.open, [f"http://localhost:{PORT}"]).start()
    print(f"Haseed running on http://localhost:{PORT}  (ffmpeg: {'yes' if HAS_FFMPEG else 'no'})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
