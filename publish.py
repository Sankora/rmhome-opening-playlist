"""Build the public opening feed from the room administrator's configuration."""
import json
import os
import re
import sys
import subprocess
from html import escape
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

MAX_TRACKS = 100
MAX_LIBRARY_TRACKS = 1024
MAX_RECORD = 1_000_000
MAX_RESPONSE = 8 * 1024 * 1024
CURRENT = "明日への扉"
CURRENT_ID = "1958727599"
HERE = Path(__file__).resolve().parent
SONG_FILE = HERE / "songs.txt"
WORLD_CATALOG = HERE / "world-catalog.txt"
RESOLVER = "https://biliplayer.91vrchat.com/player/?"
PLAYER = RESOLVER + "url=https://music.163.com/"
NETEASE_ID = re.compile(r"[1-9][0-9]{0,18}")


def read_json(url):
    request = Request(url, headers={"User-Agent": "UnityPlayer/2022.3.22f1-DWR (UnityWebRequest/1.0, libcurl/8.5.0-DEV)", "Accept": "*/*"})
    with urlopen(request, timeout=20) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError("音乐接口响应超过 8 MiB")
    return json.loads(raw)


def fetch_playlist(playlist_id):
    return read_json(PLAYER + "playlist?id=" + playlist_id)


def playlist_rows(response):
    """The player returns either a bare array or a metadata object with a list."""
    return response.get("list") if isinstance(response, dict) else response


def netease_song_id(value):
    if type(value) not in (str, int):
        return None
    value = str(value).strip()
    if NETEASE_ID.fullmatch(value):
        return value
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme not in ("https", "http") or url.netloc.lower() not in ("music.163.com", "y.music.163.com"):
        return None
    if url.path in ("", "/") and url.fragment.startswith(("/song?", "/m/song?")):
        url = urlsplit(url.fragment)
    if url.path.rstrip("/") not in ("/song", "/m/song"):
        return None
    ids = parse_qs(url.query, keep_blank_values=True).get("id", [])
    return ids[0] if len(ids) == 1 and NETEASE_ID.fullmatch(ids[0]) else None


def track(row):
    if not isinstance(row, dict):
        raise ValueError("曲目必须是对象")
    if row == {"current": True} and row["current"] is True:
        return "current", CURRENT
    record = str(row.get("recordsid", ""))
    title = row.get("title")
    if not re.fullmatch(r"[1-9][0-9]{0,6}", record) or int(record) > MAX_RECORD:
        raise ValueError("recordsid 必须是点歌器已收录的 1 到 1000000 的编号")
    return record, checked_title(title)


def checked_title(title):
    if not isinstance(title, str) or not title.strip() or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValueError("曲名必须是非空的单行文本")
    title = title.strip()
    if len(title.encode("utf-16-le")) > 320:
        raise ValueError("曲名超过 160 个 UTF-16 码元")
    return title


class NoMediaRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def media_key(url):
    """Identify the actual recording from the first redirect, without downloading audio."""
    request = Request(url, method="HEAD", headers={"User-Agent": "Opening-Playlist/1.0"})
    try:
        with build_opener(NoMediaRedirect()).open(request, timeout=15):
            return None
    except HTTPError as err:
        with err:
            if err.code not in (301, 302, 303, 307, 308):
                return None
            location = err.headers.get("Location", "")
    target = urlsplit(location)
    if target.scheme not in ("http", "https") or not target.hostname:
        return None
    if target.hostname.endswith(".music.126.net"):
        # NetEase changes the CDN hostname, expiry and signature around this content hash.
        match = re.search(r"/([0-9a-f]{32,64}\.(?:mp3|m4a|flac|aac|ogg|wav))$", target.path, re.I)
        if match:
            return "netease:" + match[1].lower()
    if re.search(r"\.(?:mp3|m4a|flac|aac|ogg|wav)$", target.path, re.I):
        return location
    return None


def song_albums(songs):
    query = urlencode({"ids": json.dumps([int(song) for song in songs], separators=(",", ":"))})
    detail = read_json("https://music.163.com/api/song/detail/?" + query)
    rows = detail.get("songs") if isinstance(detail, dict) else None
    albums = {}
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("album"), dict):
                album = str(row["album"].get("id", ""))
                if NETEASE_ID.fullmatch(album):
                    albums[str(row.get("id"))] = album
    return albums


def related_playlists(song):
    data = read_json("https://music.163.com/api/discovery/simiPlaylist?songid=" + song + "&limit=3&offset=0")
    rows = data.get("playlists") if isinstance(data, dict) else None
    if isinstance(rows, list):
        for row in rows[:3]:
            pid = str(row.get("id", "")) if isinstance(row, dict) else ""
            if NETEASE_ID.fullmatch(pid):
                yield pid


def verified_record(records, expected, checked, used):
    for record, title in records.items():
        if record in used:
            continue
        if record not in checked:
            checked[record] = media_key(RESOLVER + "mpiid=" + record)
        if checked[record] == expected:
            return record, title
    return None


def playable_records(positions):
    candidates = {song: {} for song in positions if song != CURRENT_ID}
    matches = {CURRENT_ID: ("current", CURRENT)}
    if not candidates:
        return matches

    visited = set()
    checked = {}

    def load_catalog(query):
        if query in visited:
            return
        visited.add(query)
        try:
            rows = playlist_rows(read_json(PLAYER + query))
        except (OSError, ValueError):
            return  # An album or another public playlist can supply the same song.
        if not isinstance(rows, list):
            return
        checked.clear()
        for row in rows:
            song = netease_song_id(row.get("url")) if isinstance(row, dict) else None
            if song in candidates:
                try:
                    record, title = track(row)
                except ValueError:
                    continue
                candidates[song].setdefault(record, title)

    originals = {}
    used = set()
    albums = None
    for song, records in candidates.items():
        originals[song] = media_key(PLAYER + "song?id=" + song)
        if not originals[song]:
            raise ValueError(f"{positions[song]}无法核实歌曲 {song} 的播放资源")

        match = verified_record(records, originals[song], checked, used)
        if match is None:
            if albums is None:
                try:
                    albums = song_albums(s for s in candidates if s not in matches)
                except (OSError, ValueError):
                    albums = {}
            if song in albums:
                load_catalog("album?id=" + albums[song])
                match = verified_record(records, originals[song], checked, used)
        if match is None:
            try:
                for pid in related_playlists(song):
                    load_catalog("playlist?id=" + pid)
                    match = verified_record(records, originals[song], checked, used)
                    if match is not None:
                        break
            except (OSError, ValueError) as err:
                raise ValueError(f"{positions[song]}歌曲 {song} 的关联歌单校验失败：{err}") from err
        if match is None:
            raise ValueError(f"{positions[song]}歌曲 {song} 没有通过实际播放地址校验的点歌编号")
        matches[song] = match
        used.add(match[0])

    # Catalog lookups can change upstream record numbers during a build.
    for song in candidates:
        record = matches[song][0]
        if media_key(RESOLVER + "mpiid=" + record) != originals[song]:
            raise ValueError(f"{positions[song]}歌曲 {song} 的播放编号 {record} 已改变，请重新构建")
    return matches


def resolve_songs(items, limit=None):
    # Keep the input position for diagnostics and first-occurrence ordering.
    positions = {}
    for position, value in items:
        song = netease_song_id(value)
        if not song:
            raise ValueError(f"{position}需要网易云单曲链接或歌曲 ID")
        positions.setdefault(song, position)
        if len(positions) > MAX_TRACKS:
            raise ValueError(f"{position}超过 {MAX_TRACKS} 首上限")
        if len(positions) == limit:
            break
    if not positions:
        raise ValueError("歌曲列表为空")

    matches = playable_records(positions)
    return [matches[song] for song in positions]


def read_world_catalog():
    slots = {}
    records = set()
    lines = WORLD_CATALOG.read_text(encoding="utf-8").splitlines()
    for slot, line in enumerate(row for row in lines if row and not row.startswith("#")):
        if line == "-":
            continue
        song, record, label = line.split("\t")
        if not NETEASE_ID.fullmatch(song) or song in slots:
            raise ValueError(f"世界曲库 ID 重复或无效 {song}")
        if record != "-":
            track({"recordsid": record, "title": label})
            if record in records:
                raise ValueError(f"世界曲库的旧版编号重复 {record}")
            records.add(record)
        slots[song] = (f"b{slot}:{song}", record, checked_title(label))
    return slots


def library_file(config):
    name = config.get("file", "songs.txt")
    if name == "songs.txt":
        return SONG_FILE
    if not isinstance(name, str) or not re.fullmatch(r"playlists/[\w-][\w -]*\.txt", name):
        raise ValueError("file 必须是 songs.txt 或 playlists/ 下的单个 .txt 文件")
    path = HERE / name
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError(f"歌单文件不存在或为符号链接：{name}")
    return path


def curated_entries(config):
    positions, labels = {}, {}
    name = config.get("file", "songs.txt")
    with library_file(config).open(encoding="utf-8-sig") as lines:
        for n, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            item, *annotation = re.split(r"[ \t]+#", line, maxsplit=1)
            song = netease_song_id(item)
            position = f"{name} 第 {n} 行"
            if not song:
                raise ValueError(f"{position}需要网易云单曲链接或歌曲 ID")
            if song in positions:
                continue
            positions[song] = position
            if len(positions) > MAX_LIBRARY_TRACKS:
                raise ValueError(f"{position}超过 {MAX_LIBRARY_TRACKS} 首曲库上限")
            if annotation:
                try:
                    labels[song] = checked_title(annotation[0])
                except ValueError as err:
                    raise ValueError(f"{position} {err}") from err
    if not positions:
        raise ValueError(f"{name} 歌曲列表为空")
    slots = read_world_catalog()
    additions = {song: position for song, position in positions.items() if song not in slots}
    resolved = playable_records(additions)
    entries, legacy = [], {}
    for song in positions:
        if song == CURRENT_ID:
            key, default = "current", CURRENT
            record = key
        elif song in slots:
            key, record, default = slots[song]
        else:
            key, default = resolved[song]
            record = key
        label = labels.get(song, default)
        entries.append((key, label))
        if record != "-" and len(legacy) < MAX_TRACKS:
            legacy.setdefault(record, label)
    return entries, list(legacy.items())


def show_romaji(config):
    enabled = config.get("showRomaji", True)
    if type(enabled) is not bool:
        raise ValueError("showRomaji 必须为 true 或 false")
    return enabled


def active_config(config):
    """Select one playback configuration before reading any library or URL."""
    if not isinstance(config, dict) or type(config.get("version")) is not int or config["version"] != 1:
        raise ValueError("需要 version 1 的配置")
    show_romaji(config)
    if "activePlaylist" in config or "playlists" in config:
        name = config.get("activePlaylist")
        playlists = config.get("playlists")
        if not isinstance(playlists, dict) or not playlists:
            raise ValueError("playlists 必须是非空的命名歌单对象")
        if not isinstance(name, str) or not name.strip() or name not in playlists:
            raise ValueError("activePlaylist 必须指定 playlists 中已有的歌单名")
        if config.keys() - {"version", "showRomaji", "activePlaylist", "playlists"}:
            raise ValueError("多歌单配置请将 mode、order 等播放设置放在各自的歌单内")
        selected = playlists[name]
        if not isinstance(selected, dict) or selected.keys() - {"mode", "order", "file", "song", "playlist"}:
            raise ValueError(f"歌单 {name} 需要有效的播放设置，showRomaji 请写在顶层")
        if (("song" in selected and selected.get("mode") != "single")
                or ("playlist" in selected and selected.get("mode") != "playlist")):
            raise ValueError(f"歌单 {name} 的歌曲来源与 mode 不匹配")
        config = selected
    mode = config.get("mode")
    if mode not in ("single", "playlist", "list"):
        raise ValueError("mode 必须为 single、list 或 playlist")
    if config.get("order", "fixed") not in ("fixed", "random"):
        raise ValueError("order 必须为 fixed 或 random")
    if mode == "single" and "song" in config and config.get("order") == "random":
        raise ValueError("single 随机模式从文本歌单抽取，请移除 song；指定歌曲时请移除 order: random")
    if "file" in config and not uses_library(config):
        raise ValueError("file 仅适用于 list 和随机单曲模式")
    return config


def uses_library(config):
    return config["mode"] == "list" or (config["mode"] == "single" and config.get("order") == "random")


def single_entries(config):
    if "song" not in config:
        if config.get("order") == "random":
            return curated_entries(config)[0], []
        return [], []
    song = netease_song_id(config["song"])
    if not song:
        raise ValueError("song 需要填写一个网易云单曲链接或歌曲 ID")
    if song == CURRENT_ID:
        return [("current", CURRENT)], [("current", CURRENT)]
    slots = read_world_catalog()
    if song in slots:
        key, record, title = slots[song]
        return [(key, title)], [] if record == "-" else [(record, title)]
    entry = playable_records({song: "song "})[song]
    return [entry], [entry]


def playlist_entries(playlist, fetch):
    if not isinstance(playlist, dict) or len(playlist.keys() & {"url", "tracks", "songs"}) != 1:
        raise ValueError("playlist 需要指定 url、tracks 或 songs 其中一项")
    limit = playlist.get("limit", MAX_TRACKS)
    if type(limit) is not int or not 1 <= limit <= MAX_TRACKS:
        raise ValueError("limit 应在 1 到 100 之间")
    if "songs" in playlist:
        if not isinstance(playlist["songs"], list):
            raise ValueError("playlist.songs 需要填写单曲链接或歌曲 ID 数组")
        items = ((f"playlist.songs 第 {n} 项", value) for n, value in enumerate(playlist["songs"], 1))
        return resolve_songs(items, playlist.get("limit"))
    if "url" in playlist:
        url = playlist["url"]
        match = isinstance(url, str) and re.fullmatch(r"https://music\.163\.com/(?:#/)?playlist\?id=([1-9][0-9]{0,18})(?:&[^\s#]*)?", url)
        if not match:
            raise ValueError("请输入含 id 的网易云歌单网址")
        rows = playlist_rows(fetch(match.group(1)))
    else:
        rows = playlist["tracks"]
    if not isinstance(rows, list):
        raise ValueError("未收到曲目列表")
    unique = {}
    for index, row in enumerate(rows, 1):
        try:
            key, title = track(row)
        except ValueError as err:
            raise ValueError(f"歌单第 {index} 项有误：{err}") from err
        unique.setdefault(key, title)
        if len(unique) == limit:
            break
    if not unique:
        raise ValueError("歌单为空")
    return list(unique.items())


def feed_entries(config, fetch):
    if config["mode"] == "list":
        return "playlist", *curated_entries(config)
    if config["mode"] == "single":
        return "single", *single_entries(config)
    entries = playlist_entries(config.get("playlist"), fetch)
    return "playlist", entries, entries


def resolve(config, fetch=fetch_playlist):
    mode, entries, _ = feed_entries(active_config(config), fetch)
    return mode, entries


def build(config, destination, repository, fetch=fetch_playlist):
    if repository and not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repository):
        raise ValueError("无效的 GitHub 仓库路径")
    selected = active_config(config)
    name = config.get("activePlaylist")
    mode, entries, legacy = feed_entries(selected, fetch)
    if mode == "single":
        order = "single-random" if selected.get("order") == "random" else "fixed" if entries else "single"
    else:
        order = selected.get("order", "fixed")
    def feed(version, selection, tracks):
        return "\n".join([version, selection, *(k + "\t" + v for k, v in tracks)]) + "\n"
    old_feed = feed("RH1", "playlist" if legacy else "single", legacy)
    room_feed = feed("RH2", order, entries)
    html = (HERE / "index.template.html").read_text(encoding="utf-8")
    items = "".join("<li>" + escape(title) + "</li>" for _, title in entries) or "<li>世界内置开场歌曲</li>"
    summary = {"random": "每次新开房随机洗牌", "fixed": "按文件顺序开播", "single": "播放内置单曲",
               "single-random": "每次新开房从列表随机抽取 1 首"}[order]
    if mode == "single" and entries:
        summary = f"每次新开房从列表随机抽取 1 首 · 候选 {len(entries)} 首" if order == "single-random" else "播放网页指定的单曲"
    elif entries:
        summary += f" · 曲库 {len(entries)} 首 · 每房 {min(MAX_TRACKS, len(entries))} 首"
    if name:
        summary = f"当前歌单「{escape(name)}」 · {summary}"
    edit_links = ""
    if repository:
        edit = f"https://github.com/{repository}/edit/main/"
        if uses_library(selected) or not name:
            filename = quote(selected.get("file", "songs.txt"))
            edit_links = f'<a href="{edit}{filename}">编辑歌曲列表</a>\n'
        label = "切换歌单或开房模式" if name else "切换开房模式"
        edit_links += f'<a href="{edit}config.json">{label}</a>'
    fields = {"edit_links": edit_links, "mode": "开房单曲" if mode == "single" else "开房歌单",
              "summary": summary, "tracks": items}
    html = re.sub(r"{{(\w+)}}", lambda match: fields[match[1]], html)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "opening.txt").write_bytes(old_feed.encode("utf-8"))
    (destination / "room.txt").write_bytes(room_feed.encode("utf-8"))
    (destination / "index.html").write_text(html, encoding="utf-8")
    (destination / ".nojekyll").touch()
    return mode, 1 if mode == "single" else len(entries)


def repository_name():
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    try:
        url = subprocess.check_output(["git", "remote", "get-url", "origin"], cwd=HERE,
                                      stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+)", url)
    return match[1].removesuffix(".git") if match else ""


if __name__ == "__main__":
    try:
        mode, count = build(json.loads((HERE / "config.json").read_text(encoding="utf-8")), HERE / "_site",
                            repository_name())
        print(f"{mode} · {count} 首")
    except (OSError, ValueError) as err:
        sys.exit(str(err))
