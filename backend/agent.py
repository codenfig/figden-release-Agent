"""Prepare and reconcile Figden singles using a private local queue."""
import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import cover

HOME = Path(".figden").resolve()
MUSIC = "https://dashboard.dittomusic.com/music"
SOURCE = "https://aimusic.so/library"
SOURCE_APP = "https://aimusic.so/app"
RECEIPT_STATES = ("submitted", "sent_to_stores", "live", "rejected")
ACTIVE = ("sending", "submitted", "sent_to_stores", "live", "rejected")


def fail(message):
    raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def media(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, timeout=30,
    )
    return json.loads(result.stdout)["streams"][0]


def file_at(base, value):
    path = (base / value).resolve(strict=True)
    if not path.is_file():
        fail(f"Expected a file: {path}")
    return path


def validate(item, base):
    if item["liked"] is not True or item["source"] != "aimusic.so":
        fail("Only AIMusic.so red-heart tracks qualify")
    if item["language"] != "sw" or not item["language_evidence"].strip():
        fail("Review the lyrics or recording and document Kiswahili evidence")
    title = item["title"].strip()
    source_id = item["source_id"].strip()
    if not norm(title) or not source_id or not item["genre"].strip():
        fail("Title, source ID and genre are required")
    if type(item["explicit"]) is not bool:
        fail("Explicit must be true or false")
    rights = item["rights"]
    created = date.fromisoformat(rights["created_on"])
    if not date.fromisoformat(rights["paid_from"]) <= created <= date.fromisoformat(rights["paid_through"]):
        fail("Creation date is outside the documented paid period")
    if rights["reviewed"] is not True:
        fail("Review rights for audio, lyrics, samples, voice and artwork")
    if item["ai_use"] not in ("Partially AI", "Entirely AI"):
        fail("Select the appropriate Ditto AI disclosure")
    credits = item["credits"]
    if not credits or any(
        not credit["name"].strip() or not credit["role"].strip()
        or credit["ai_contribution"] not in ("No AI", "Partly AI", "Fully AI")
        for credit in credits
    ):
        fail("Provide contributor names, roles and AI contribution types")
    evidence = file_at(base, rights["evidence"])
    audio = file_at(base, item["audio"])
    cover = file_at(base, item["cover"])
    if audio.suffix.lower() not in (".wav", ".mp3") or cover.suffix.lower() not in (".jpg", ".jpeg"):
        fail("Use WAV or MP3 audio and JPG artwork")
    sound = media(audio)
    if sound["codec_type"] != "audio" or float(sound.get("duration", 0)) <= 0:
        fail("Audio stream is missing or empty")
    image = media(cover)
    if (image.get("codec_name") != "mjpeg" or image.get("width") != image.get("height")
            or not 1400 <= image.get("width", 0) or cover.stat().st_size > 10_000_000):
        fail("Cover must be a square JPEG, at least 1400 pixels, at most 10 MB")
    release_date = date.fromisoformat(item["release_date"])
    if release_date <= datetime.now(ZoneInfo("Africa/Dar_es_Salaam")).date():
        fail("Choose a future release date in East Africa Time")
    pcm = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(audio), "-map", "0:a:0",
         "-ac", "1", "-ar", "16000", "-f", "hash", "-hash", "SHA256", "-"],
        check=True, capture_output=True, timeout=180, text=True,
    ).stdout.strip()
    if not re.fullmatch(r"SHA256=[0-9a-f]{64}", pcm):
        fail("Could not hash decoded audio")
    return {
        **item,
        "artist": "Figden", "title": title, "source_id": source_id,
        "audio": str(audio), "cover": str(cover), "pcm_hash": pcm,
        "assets": {str(path): digest(path) for path in (audio, cover, evidence)},
    }


def db():
    HOME.mkdir(mode=0o700, exist_ok=True)
    conn = sqlite3.connect(HOME / "queue.sqlite3")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS catalog (
      ref TEXT PRIMARY KEY, title_key TEXT NOT NULL, pcm_hash TEXT
    );
    CREATE TABLE IF NOT EXISTS queue (
      source_id TEXT PRIMARY KEY, title_key TEXT UNIQUE NOT NULL,
      pcm_hash TEXT UNIQUE NOT NULL, payload TEXT NOT NULL,
      state TEXT NOT NULL, ref TEXT UNIQUE
    );
    """)
    return conn


def import_catalog(conn, path):
    entries = read(path)
    if not entries:
        fail("Provide your current Ditto catalog, including drafts and pending releases")
    with conn:
        for entry in entries:
            ref = entry["ref"].strip()
            title = norm(entry["title"])
            if not ref or not title:
                fail("Each catalog entry needs a release reference and title")
            conn.execute("INSERT OR REPLACE INTO catalog VALUES (?, ?, ?)",
                         (ref, title, entry.get("pcm_hash")))
    write({"catalog_entries_imported": len(entries)})


def duplicate(conn, payload, allowed_ref=None):
    match = conn.execute(
        "SELECT ref FROM catalog WHERE title_key=? OR pcm_hash=?",
        (norm(payload["title"]), payload["pcm_hash"]),
    )
    refs = [row["ref"] for row in match if row["ref"] != allowed_ref]
    if refs:
        fail(f"Matches existing Ditto catalog entries: {', '.join(refs)}")


def scan(conn, path):
    manifest = Path(path).resolve()
    if not conn.execute("SELECT 1 FROM catalog LIMIT 1").fetchone():
        fail("Import your current Ditto catalog first")
    results = []
    for item in read(manifest):
        try:
            payload = validate(item, manifest.parent)
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                duplicate(conn, payload)
                conn.execute("INSERT INTO queue VALUES (?, ?, ?, ?, 'ready', NULL)",
                             (payload["source_id"], norm(payload["title"]),
                              payload["pcm_hash"], json.dumps(payload, ensure_ascii=False)))
            results.append({"source_id": payload["source_id"], "state": "ready"})
        except sqlite3.IntegrityError:
            results.append({"source_id": item.get("source_id"), "blocked": "Already queued or matches a queued track"})
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            results.append({"source_id": item.get("source_id"), "blocked": str(error)})
    write(results)


def track(conn, source_id):
    row = conn.execute("SELECT * FROM queue WHERE source_id=?", (source_id,)).fetchone()
    if row is None:
        fail("Unknown source ID")
    return row


def receipt(conn, source_id, status, ref):
    if not ref.strip():
        fail("A real Ditto release reference is required")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = track(conn, source_id)
        if row["state"] not in ACTIVE:
            fail("Open the release workflow before recording a receipt")
        if row["ref"] and row["ref"] != ref:
            fail("The Ditto reference differs from the previously recorded receipt")
        if row["state"] in RECEIPT_STATES and RECEIPT_STATES.index(status) < RECEIPT_STATES.index(row["state"]):
            fail("Cannot replace a receipt with an earlier status")
        conn.execute("UPDATE queue SET state=?, ref=? WHERE source_id=?", (status, ref, source_id))
    write({"source_id": source_id, "state": status, "ref": ref})


def browser(action, conn=None, source_id=None, profile_path=None, wait_for_close=False, title=None):
    from playwright.sync_api import Error as BrowserError, sync_playwright

    from .aimusic import import_song
    from .ditto import run_workflow, validate_profile

    profile = read(profile_path) if profile_path else None
    if profile is not None:
        validate_profile(profile)
    resume = False

    if action == "release":
        row = track(conn, source_id)
        payload = json.loads(row["payload"])
        if row["state"] == "ready":
            for path, expected in payload["assets"].items():
                if digest(Path(path)) != expected:
                    fail(f"File changed since review: {path}")
            if date.fromisoformat(payload["release_date"]) <= datetime.now(ZoneInfo("Africa/Dar_es_Salaam")).date():
                fail("Release date has passed")
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                duplicate(conn, payload)
                updated = conn.execute(
                    "UPDATE queue SET state='sending' WHERE source_id=? AND state='ready'",
                    (source_id,),
                )
                if updated.rowcount != 1:
                    fail("Another process already started this release")
        elif row["state"] != "sending":
            fail(f"Release already has a receipt: {row['state']}")
        else:
            resume = True
            print("Submission may have started. Check Ditto for the existing draft or receipt before taking any action.")
        write({key: payload[key] for key in (
            "artist", "title", "release_date", "language", "audio", "cover", "genre",
            "explicit", "ai_use", "credits",
        )})

    HOME.mkdir(mode=0o700, exist_ok=True)
    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(str(HOME / "browser"), headless=False, accept_downloads=True)
        except BrowserError:
            fail("Could not open the saved browser. Close any Figden browser window and check that Playwright Chromium is installed.")
        try:
            page = context.pages[0] if context.pages else context.new_page()
            if action == "connect":
                page.goto(SOURCE_APP, wait_until="domcontentloaded")
                context.new_page().goto(MUSIC, wait_until="domcontentloaded")
                print("Sign in to AIMusic.so and Ditto in the opened tabs. Complete any verification there.", flush=True)
                if wait_for_close:
                    context.wait_for_event("close", timeout=0)
                else:
                    input("Press Enter after you can see your accounts in both tabs. ")
                return
            page.goto(SOURCE if action in {"library", "import-liked"} else MUSIC, wait_until="domcontentloaded")
            if action == "import-liked":
                import_song(page, title, wait_in_browser=wait_for_close)
                return
            if profile is not None:
                if not resume:
                    input("Sign in and open the configured Ditto starting screen, then press Enter. ")
                result = run_workflow(page, profile, payload, resume=resume)
                if result:
                    receipt(conn, source_id, *result)
                return
            if action == "release":
                print("Use Release Builder to upload the displayed files and enter release details. "
                      "Review AI disclosure, credits, store eligibility, terms and charges before submitting.")
            input("Press Enter to close the browser when finished. ")
        except BrowserError as error:
            hint = "Check the existing Ditto draft before retrying." if action == "release" else "Check the browser tab and try again."
            fail(f"Browser step failed. {hint} {error}")
        finally:
            context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    artwork = commands.add_parser("cover", help="Generate artwork for a Figden single")
    cover.add_arguments(artwork)
    for name in ("catalog", "scan"):
        commands.add_parser(name).add_argument("json_file")
    connect = commands.add_parser("connect", help="Sign in to AIMusic.so and Ditto in the saved browser")
    connect.add_argument("--wait-for-close", action="store_true", help="Keep the connection browser open until closed")
    liked = commands.add_parser("import-liked", help="Download a selected AIMusic.so Liked Song")
    liked.add_argument("title")
    liked.add_argument("--wait-in-browser", action="store_true", help="Wait for the download without a Terminal prompt")
    for name in ("library", "list"):
        commands.add_parser(name)
    release = commands.add_parser("release")
    release.add_argument("source_id")
    release.add_argument("--profile", type=Path, help="Local Ditto browser workflow JSON")
    outcome = commands.add_parser("receipt")
    outcome.add_argument("source_id")
    outcome.add_argument("status", choices=RECEIPT_STATES)
    outcome.add_argument("ditto_ref")
    args = parser.parse_args()
    if args.command == "cover":
        cover.generate(args, artwork)
        return
    if args.command == "connect":
        browser("connect", wait_for_close=args.wait_for_close)
        return
    if args.command == "import-liked":
        browser("import-liked", title=args.title, wait_for_close=args.wait_in_browser)
        return
    if args.command == "library":
        browser("library")
        return
    with db() as conn:
        if args.command == "catalog":
            import_catalog(conn, args.json_file)
        elif args.command == "scan":
            scan(conn, args.json_file)
        elif args.command == "list":
            write([dict(row) for row in conn.execute(
                "SELECT source_id, json_extract(payload, '$.title') AS title, state, ref FROM queue"
            )])
        elif args.command == "release":
            browser("release", conn, args.source_id, args.profile)
        else:
            receipt(conn, args.source_id, args.status, args.ditto_ref)


def cli():
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    cli()
