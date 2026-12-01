"""Download a user-selected AIMusic.so track through its website."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .agent import HOME, digest, media, write

AIMUSIC_HOSTS = {"aimusic.so", "www.aimusic.so"}


def import_song(page, title, wait_in_browser=False):
    if not title.strip():
        raise ValueError("Enter the exact title of the selected AIMusic.so track")
    print("Open Liked Songs in this tab. Sign in first if prompted.")
    if not wait_in_browser:
        input(f"Find {title!r}, check the red heart, then press Enter here before clicking Download. ")
    url = urlsplit(page.url)
    if url.scheme != "https" or url.hostname not in AIMUSIC_HOSTS:
        raise ValueError("Return to the AIMusic.so library tab first")
    print("Click Download on the selected track in that tab. Choose WAV or MP3 if prompted.", flush=True)
    download = page.wait_for_event("download", timeout=180_000)
    suffix = Path(download.suggested_filename).suffix.lower()
    if suffix not in {".wav", ".mp3"}:
        raise ValueError("Select a WAV or MP3 download")
    inbox = HOME / "imports"
    inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=inbox) as folder:
        audio = Path(folder) / f"audio{suffix}"
        download.save_as(audio)
        sound = media(audio)
        if sound.get("codec_type") != "audio" or float(sound.get("duration", 0)) <= 0:
            raise ValueError("The downloaded file has no usable audio")
        checksum = digest(audio)
        release_id = uuid4().hex
        target = inbox / release_id
        target.mkdir(mode=0o700)
        path = target / audio.name
        audio.replace(path)
        entry = {
            "source_id": f"import-{release_id}", "title": title.strip(), "state": "imported",
            "audio": str(path.relative_to(HOME)), "sha256": checksum,
            "imported_at": datetime.now(timezone.utc).isoformat(),
        }
        (target / "track.json").write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    write({**entry, "audio": str(path)})
