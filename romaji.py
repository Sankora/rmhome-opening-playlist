"""Build missing Japanese readings for the music panel, independently of playback."""
import json
import math
import re
import sys
import time
from bisect import bisect_left
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError

import publish


KANA = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾝ]")
JAPANESE = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾝ一-龯々]")
# Shared with MusicPanelMetadataReceiver. Only infer a reading for an
# all-kanji cue in Japanese context, excluding common Chinese markers.
KANJI_LINE = re.compile(r"^(?!.*(?:[你妳您们們吗嗎呢吧这這么麼爱说让还没]|我的))(?=.*[一-龯])[\W_0-9０-９一-龯々]+$")
CREDIT = re.compile(
    r"^\s*(?:作[詞词曲]|[編编]曲|原唱|歌手|演唱|[詞词曲歌]|制作人|翻[译譯]|歌詞|歌词"
    r"|企画|動画|イラスト|プロデュース|ギター|唄(?:/ミックス)?"
    r"|Vocal|Music|Lyrics|Artist|Composer|Arrang(?:ed by|ement))\s*[:：]", re.I)
CUE = re.compile(r"(?m)^([0-9:,.]+)[ \t]*-->[ \t]*([0-9:,.]+)[ \t]*\n([^\n]+(?:\n[^\n]+)*)")
LATIN = re.compile(r"[A-Za-z]")
GLOSS = re.compile(r"(?<=[一-龯々])[（(][ぁ-ゖァ-ヺ]+[）)]")


def reading_key(header, original):
    # MusicPanelMetadataReceiver uses the same rolling hash of UTF-16 code units.
    # Match the recording and the original line even when cue numbers change.
    units = (header + "\n" + original).encode("utf-16-le")
    result = 0
    for i in range(0, len(units), 2):
        result = (result * 131 + units[i] + 256 * units[i + 1]) % 1000000000000003
    return str(result)


def usable(text):
    return (isinstance(text, str) and len(text) <= 256 and LATIN.search(text) is not None
            and not re.search(r"[<>\r\n]", text) and not JAPANESE.search(text))


class Romanizer:
    """LyricsX pronunciation exceptions, spacing and simplified-character retry."""

    def __init__(self):
        from cutlet import Cutlet
        from opencc import OpenCC

        self.engine = Cutlet()
        for mark in "「」・":
            self.engine.add_exception(mark, mark)
        self.engine.add_exception("私", "watashi")
        self.traditional = OpenCC("s2t")

    def convert(self, original):
        pieces = re.split(r"(\s+)", original)
        for i in range(0, len(pieces), 2):
            word = pieces[i]
            if not JAPANESE.search(word):
                continue
            reading = self.engine.romaji(word)
            if "?" in reading or JAPANESE.search(reading):
                reading = self.engine.romaji(self.traditional.convert(word))
            if not reading or ("?" in reading and "?" not in word and "？" not in word):
                return None
            pieces[i] = reading
        result = "".join(pieces)
        return result if usable(result) else None


def seconds(stamp):
    parts = stamp.replace(",", ".").split(":")
    if len(parts) not in (2, 3):
        raise ValueError("Invalid SRT timestamp")
    return sum(float(n) * scale for n, scale in zip(reversed(parts), (1, 60, 3600)))


def has_reading(rows, start, end, original):
    # An SRT sentence may cover multiple structured rows. Only skip synthesis
    # when every fragment has a reading and their normalized text matches.
    target = re.sub(r"[\W_]+", "", GLOSS.sub("", original))
    first = bisect_left(rows, start - 1, key=lambda item: item[0])
    for i in range(first, len(rows)):
        if rows[i][0] > start + 1:
            break
        combined = ""
        for j in range(i, len(rows)):
            timestamp, text, reading = rows[j]
            if timestamp >= end or not text or not usable(reading):
                break
            combined += text
            if combined == target:
                return True
            if not target.startswith(combined):
                break
    return False


def japanese_cues(cues):
    """Classify the whole song from timed originals, then resolve ambiguous lines."""
    originals = [cue[2] for cue in cues]
    lyrics = [not CREDIT.match(line) and any(c.isalpha() for c in line) for line in originals]
    kana = [lyric and bool(KANA.search(line)) for lyric, line in zip(lyrics, originals)]
    if 2 * sum(kana) <= sum(lyrics):
        return
    for i, cue in enumerate(cues):
        adjacent = (i > 0 and kana[i - 1]) or (i + 1 < len(kana) and kana[i + 1])
        if kana[i] or (lyrics[i] and adjacent and KANJI_LINE.fullmatch(originals[i])):
            yield cue


def missing_lines(data):
    """Skip existing SRT and structured readings. Udon rechecks live data first."""
    if not isinstance(data, dict) or not isinstance(data.get("srt"), str):
        return
    srt = data["srt"].replace("\r\n", "\n").lstrip("\ufeff \n\t")
    header = srt.split("\n", 2)
    if len(header) >= 2 and header[0].startswith("name:"):
        header = "\n".join(header[:2])
    else:
        header = f"name: {data.get('title') or '未知曲目'}\nsinger: {data.get('artist') or ''}"
    cues = []
    for stamp, finish, body in CUE.findall(srt):
        lines = body.splitlines()
        original = lines[0].strip()
        try:
            start, end = seconds(stamp), seconds(finish)
        except ValueError:
            continue
        if 0 <= start < end and math.isfinite(end):
            cues.append((start, end, original, lines[1:]))
    eligible = list(japanese_cues(cues))
    if not eligible:
        return
    rows = data.get("lines")
    supplied = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("text"), str):
                continue
            start = row.get("startTime")
            if type(start) in (float, int) and 0 <= start < 360000:
                supplied.append((start, re.sub(r"[\W_]+", "", row["text"]), row.get("romanization")))
    supplied.sort(key=lambda item: item[0])
    for start, end, original, rest in eligible:
        if len(rest) >= 2 and any(usable(line) for line in rest):
            continue
        if has_reading(supplied, start, end, original):
            continue
        # Some providers repeat the exact Chinese translation in parentheses
        # on the Japanese line. Match the unedited cue but only pronounce Japanese.
        source = original
        if rest:
            translation = rest[0].strip()
            if translation and JAPANESE.search(translation) and not KANA.search(translation):
                source = original.removesuffix(f"（{translation}）").removesuffix(f"({translation})").rstrip()
        if JAPANESE.search(source):
            yield header, original, source


def sources(room, config=None):
    """Keep the legacy library for flat configs, and only scan the selected named list."""
    songs = {publish.CURRENT_ID}
    library = publish.SONG_FILE
    if config and ("playlists" in config or "file" in config):
        selected = publish.active_config(config)
        library = publish.library_file(selected) if publish.uses_library(selected) else None
    if library is not None:
        for line in library.read_text(encoding="utf-8-sig").splitlines():
            raw = re.split(r"[ \t]+#", line.strip(), maxsplit=1)[0]
            song = publish.netease_song_id(raw)
            if song:
                songs.add(song)
    records = set()
    for entry in room.splitlines()[2:]:
        key = entry.partition("\t")[0]
        if key.startswith("b") and ":" in key:
            songs.add(key.split(":")[1])
        elif key.isdecimal():
            records.add(key)
    for song in sorted(songs):
        yield publish.PLAYER + "song?id=" + song
    for record in sorted(records):
        yield publish.RESOLVER + "mpiid=" + record


def read_song(url):
    # Avoid bursts when the entire library is cold. Respect a rate-limit response.
    started = time.monotonic()
    try:
        return publish.read_json(url)
    except HTTPError as exc:
        if exc.code != 429:
            raise
        wait = exc.headers.get("Retry-After", "30")
        if not wait.isdecimal() or int(wait) > 120:
            raise
        time.sleep(max(1, int(wait)))
        return publish.read_json(url)
    finally:
        time.sleep(max(0, 2.2 - (time.monotonic() - started)))


def write_json(path, data):
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    staged.replace(path)


def build(destination, fetch=read_song, romanizer=None, cache_path=None, *, config=None):
    destination = Path(destination)
    # The player needs the switch even for songs that supply all their own readings.
    # Keep the old numeric keys at the top level, alongside a single boolean.
    enabled = publish.show_romaji({} if config is None else config)
    if not enabled:
        write_json(destination / "romaji.json", {"showRomaji": False})
        return 0
    room = (destination / "room.txt").read_text(encoding="utf-8")
    cache = {}
    if cache_path and cache_path.is_file():
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    readings = {}
    now = int(time.time())
    # Switching back to a playlist should reuse its cache without publishing its readings now.
    cutoff = now - 30 * 86400
    refreshed = {url: entry for url, entry in cache.items() if entry["updated"] >= cutoff}
    unavailable = 0
    cooldown = False
    for url in sources(room, config):
        entry = cache.get(url)
        if not cooldown and (not entry or entry["updated"] < cutoff):
            try:
                data = fetch(url)
                if (not isinstance(data, dict) or not isinstance(data.get("srt"), str)
                        or not CUE.search(data["srt"].replace("\r\n", "\n"))):
                    raise ValueError("No timed lyrics")
                generated = {}
                for header, original, source in missing_lines(data):
                    key = reading_key(header, original)
                    if key in generated:
                        continue
                    if romanizer is None:
                        romanizer = Romanizer()
                    try:
                        reading = romanizer.convert(source)
                    except (RuntimeError, ValueError, UnicodeError) as exc:
                        print(f"Skipping reading {key}: {type(exc).__name__}", file=sys.stderr)
                        continue
                    if reading:
                        generated[key] = reading
                entry = {"updated": now, "readings": generated}
            except (ValueError, OSError, HTTPException, OverflowError) as exc:
                cooldown = isinstance(exc, HTTPError) and exc.code == 429
                print(f"Could not refresh {url}: {exc}", file=sys.stderr)
        if entry:
            refreshed[url] = entry
            readings.update(entry["readings"])
        else:
            unavailable += 1
    if cache_path:
        write_json(cache_path, refreshed)
    if unavailable:
        print(f"No lyric data available for {unavailable} tracks", file=sys.stderr)
    write_json(destination / "romaji.json", {"showRomaji": True, **readings})
    return len(readings)


if __name__ == "__main__":
    config = json.loads((publish.HERE / "config.json").read_text(encoding="utf-8"))
    count = build(publish.HERE / "_site", cache_path=publish.HERE / ".romaji-cache.json", config=config)
    print(f"Generated {count} fallback readings")
