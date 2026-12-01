"""Find matching titles and download them through AIMusic.so controls."""
import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .agent import HOME, digest, media, write

AIMUSIC_HOSTS = {"aimusic.so", "www.aimusic.so"}


def save_download(download, title):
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
        for manifest in inbox.glob("*/track.json"):
            try:
                existing = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if existing.get("sha256") == checksum and (HOME / existing["audio"]).is_file():
                return False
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
    return True


def visible(locator):
    return locator.filter(visible=True)


def controls(scope, name):
    return visible(scope.get_by_role("button", name=name).or_(scope.get_by_role("link", name=name)))


def matching_rows(page, title):
    exact = re.compile(r"^\s*" + r"\s+".join(map(re.escape, title.split())) + r"\s*$", re.I)
    anchors = visible(page.get_by_text(exact)).all()
    return [
        anchor.locator("xpath=ancestor::*[self::tr or self::li or self::article or "
                       "@role='row' or @role='listitem' or @data-track-id or "
                       ".//button[@title='Download' or @aria-label='Download' or "
                       "@aria-label='More options' or @title='More options']][1]")
        for anchor in anchors
    ]


def download_row(page, row):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    download = controls(row, re.compile(r"^Download(?: WAV| MP3)?$", re.I))
    if download.count() == 0:
        menu = controls(row, re.compile(r"^(?:More|More options|Track options)$", re.I))
        if menu.count() != 1:
            raise ValueError("The matching track has no recognizable Download or More options control")
        menu.click(timeout=5000)
        download = controls(page, re.compile(r"^Download(?: WAV| MP3)?$", re.I))
        if download.count() != 1:
            download = visible(page.get_by_role("menuitem", name=re.compile(r"^Download(?: WAV| MP3)?$", re.I)))
    if download.count() != 1:
        raise ValueError("The track's Download control is ambiguous")
    try:
        with page.expect_download(timeout=3500) as event:
            download.click(timeout=5000)
        return event.value
    except PlaywrightTimeout:
        for name in (r"^(?:Download )?WAV(?:\b.*)?$", r"^(?:Download )?MP3(?:\b.*)?$"):
            pattern = re.compile(name, re.I)
            choice = controls(page, pattern)
            if not choice.count():
                choice = visible(page.get_by_role("menuitem", name=pattern))
            if choice.count() == 1:
                with page.expect_download(timeout=30000) as event:
                    choice.click(timeout=5000)
                return event.value
        raise ValueError("AIMusic.so did not start a WAV or MP3 download for this track")


def import_song(page, title):
    if not title.strip():
        raise ValueError("Enter the exact song title")
    url = urlsplit(page.url)
    if url.scheme != "https" or url.hostname not in AIMUSIC_HOSTS:
        raise ValueError("Connect your AIMusic.so account first")
    liked = re.compile(r"^Liked Songs(?:\s*\(?[\d,]+\)?)?$", re.I)
    section = controls(page, liked).or_(visible(page.get_by_role("tab", name=liked)))
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        section.first.wait_for(state="visible", timeout=8000)
    except PlaywrightTimeout:
        raise ValueError("Liked Songs is unavailable. Connect your AIMusic.so account and retry.") from None
    if section.count() != 1:
        raise ValueError("The Liked Songs navigation is ambiguous")
    section.click(timeout=8000)
    imported = duplicates = 0
    offset = 0
    failures = []
    for _ in range(100):
        rows = matching_rows(page, title)
        for row in rows[offset:]:
            try:
                if row.count() != 1:
                    raise ValueError("Could not identify the matching song row")
                if save_download(download_row(page, row), title):
                    imported += 1
                else:
                    duplicates += 1
            except (ValueError, PlaywrightTimeout) as error:
                failures.append(str(error))
                page.keyboard.press("Escape")
        more = controls(page, re.compile(r"^(?:Load more|Show more songs|Next page)$", re.I))
        if more.count() != 1 or not more.is_enabled():
            break
        label = (more.get_attribute("aria-label") or more.inner_text()).strip().lower()
        offset = 0 if label == "next page" else len(rows)
        more.click(timeout=5000)
        # Wait for the new page or newly appended cards to settle.
        try:
            page.wait_for_load_state("networkidle", timeout=5000)
        except PlaywrightTimeout:
            failures.append("AIMusic.so did not finish loading additional songs")
            break
    else:
        failures.append("Stopped after 100 library pages")

    write({"imported": imported, "duplicates": duplicates, "failed": len(failures)})
    if failures:
        raise ValueError(f"{len(failures)} matching versions or pages could not be imported. {failures[0]}")
