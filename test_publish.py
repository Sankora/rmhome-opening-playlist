import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from publish import CURRENT_ID, PLAYER, RESOLVER, build, media_key, resolve


def config(playlist):
    return {"version": 1, "mode": "playlist", "playlist": playlist}


class OpeningFeedTests(unittest.TestCase):
    def test_single_works_offline(self):
        def offline(_):
            self.fail("单曲模式不应请求歌单")
        self.assertEqual(resolve({"version": 1, "mode": "single"}, offline), ("single", []))

    def test_specified_single_uses_bound_url_and_correct_title(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("publish.read_json", side_effect=AssertionError("catalog lookup should be offline")), \
                patch("publish.media_key", side_effect=AssertionError("bound URL needs no record lookup")):
            dest = Path(tmp)
            for song in (1896138370, "1896138370", "https://music.163.com/song?id=1896138370&userid=1"):
                self.assertEqual(build({"version": 1, "mode": "single", "song": song}, dest, "example/room"), ("single", 1))
                self.assertEqual((dest / "room.txt").read_text(),
                                 "RH2\nfixed\nb39:1896138370\t恋の宅配便 (feat. AZKi) — 瀬名航 / AZKi\n")
                html = (dest / "index.html").read_text()
                self.assertIn("开房单曲", html)
                self.assertIn("播放网页指定的单曲", html)
                self.assertIn("AZKi", html)
                self.assertNotIn("<li>明日への扉</li>", html)
                self.assertEqual((dest / "opening.txt").read_text(),
                                 "RH1\nplaylist\n356355\t恋の宅配便 (feat. AZKi) — 瀬名航 / AZKi\n")

    def test_named_legacy_song_stays_independent_of_builtin_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            build({"version": 1, "mode": "single", "song": CURRENT_ID}, dest, "example/room")
            self.assertEqual((dest / "room.txt").read_text(), "RH2\nfixed\ncurrent\t明日への扉\n")
            build({"version": 1, "mode": "single"}, dest, "example/room")
            self.assertEqual((dest / "room.txt").read_text(), "RH2\nsingle\n")
            self.assertIn("世界内置开场歌曲", (dest / "index.html").read_text())
            self.assertNotIn("<li>明日への扉</li>", (dest / "index.html").read_text())

    def test_random_single_publishes_all_enabled_candidates_without_drawing(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            catalog, songs = dest / "catalog", dest / "songs"
            catalog.write_text("".join(f"{4000 + i}\t{i + 1}\t歌曲 {i}\n" for i in range(123)))
            songs.write_text("# 4000 暂停\n\n" + "".join(f"{4000 + i}  # 候选 {i}\n" for i in range(1, 123)) + "4001\n")
            with patch("publish.WORLD_CATALOG", catalog), patch("publish.SONG_FILE", songs):
                cfg = {"version": 1, "mode": "single", "order": "random"}
                self.assertEqual(build(cfg, dest, "example/room"), ("single", 1))
                expected = "RH2\nsingle-random\n" + "".join(f"b{i}:{4000 + i}\t候选 {i}\n" for i in range(1, 123))
                self.assertEqual((dest / "room.txt").read_text(), expected)
                self.assertEqual((dest / "opening.txt").read_text(), "RH1\nsingle\n")
                self.assertIn("候选 122 首", (dest / "index.html").read_text())
                build(cfg, dest, "example/room")
                self.assertEqual((dest / "room.txt").read_text(), expected)

    def test_single_bound_song_without_legacy_record_is_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            catalog = dest / "catalog"
            catalog.write_text("-\n41\t-\t<标题> — A & B\n")
            with patch("publish.WORLD_CATALOG", catalog):
                build({"version": 1, "mode": "single", "song": 41}, dest, "example/room")
            self.assertEqual((dest / "room.txt").read_text(), "RH2\nfixed\nb1:41\t<标题> — A & B\n")
            self.assertEqual((dest / "opening.txt").read_text(), "RH1\nsingle\n")
            self.assertIn("&lt;标题&gt; — A &amp; B", (dest / "index.html").read_text())

    def test_unbound_single_uses_verified_record(self):
        row = {"recordsid": 17, "title": "A", "url": "https://music.163.com/song?id=41"}
        keys = {PLAYER + "song?id=41": "audio-a", RESOLVER + "mpiid=17": "audio-a"}
        with tempfile.TemporaryDirectory() as tmp, \
                patch("publish.song_albums", return_value={"41": "9"}), \
                patch("publish.read_json", return_value=[row]), patch("publish.media_key", side_effect=keys.__getitem__):
            dest = Path(tmp)
            build({"version": 1, "mode": "single", "song": 41}, dest, "example/room")
            self.assertEqual((dest / "room.txt").read_text(), "RH2\nfixed\n17\tA\n")

    def test_invalid_single_preserves_previous_public_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            build({"version": 1, "mode": "single"}, dest, "example/room")
            before = {name: (dest / name).read_bytes() for name in ("opening.txt", "room.txt", "index.html")}
            variants = [{"song": v} for v in (None, "", False, [41], {}, 0, "https://example.com/song?id=41",
                                               "https://music.163.com/playlist?id=41")]
            variants.append({"song": 1896138370, "order": "random"})
            for extra in variants:
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    build({"version": 1, "mode": "single", **extra}, dest, "example/room")
                self.assertEqual(before, {name: (dest / name).read_bytes() for name in before})
            songs = dest / "songs"
            songs.write_text("# 1896138370 全部停用\n")
            with patch("publish.SONG_FILE", songs), self.assertRaisesRegex(ValueError, "为空"):
                build({"version": 1, "mode": "single", "order": "random"}, dest, "example/room")
            self.assertEqual(before, {name: (dest / name).read_bytes() for name in before})

    def test_playlist_uses_service_records_in_order(self):
        source = [{"recordsid": "15", "title": "一", "url": "https://music.163.com/song?id=999"},
                  {"recordsid": "15", "title": "重复"}, {"recordsid": "3", "title": "二"}]
        def resolver(playlist_id):
            self.assertEqual(playlist_id, "42")
            return source
        self.assertEqual(resolve(config({"url": "https://music.163.com/#/playlist?id=42&userid=2", "limit": 2}), resolver),
                         ("playlist", [("15", "一"), ("3", "二")]))

    def test_playlist_url_accepts_wrapped_list_and_rejects_invalid_payloads(self):
        settings = config({"url": "https://music.163.com/playlist?id=594374951"})
        rows = [{"recordsid": str(i), "title": f"Track {i}"} for i in range(1, 78)]
        payload = {"platform": "netease", "code": 1, "playlist": {"name": "Test"},
                   "total": 77, "returned": 77, "hasMore": False, "list": rows}
        self.assertEqual(resolve(settings, lambda _: payload), resolve(settings, lambda _: rows))
        for invalid in ({}, {"list": {}}, {"list": None}, {"list": []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                resolve(settings, lambda _: invalid)
        with self.assertRaises(ValueError):
            resolve(config({"tracks": payload}))

    def test_feed_and_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            build(config({"tracks": [{"current": True}, {"recordsid": 4, "title": "<曲名>"}]}), dest, "example/room")
            self.assertEqual((dest / "opening.txt").read_text(), "RH1\nplaylist\ncurrent\t明日への扉\n4\t<曲名>\n")
            self.assertIn("&lt;曲名&gt;", (dest / "index.html").read_text())
            self.assertIn("example/room/edit/main/config.json", (dest / "index.html").read_text())

    def test_bad_config_keeps_previous_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            build({"version": 1, "mode": "single"}, dest, "example/room")
            for playlist in ({"tracks": []}, {"url": "https://example.com"}, {"tracks": [], "url": ""},
                             {"tracks": [{"recordsid": 1000001, "title": "X"}]},
                             {"tracks": [{"recordsid": 1, "title": "X\nY"}]}, {"limit": 101, "tracks": []}):
                with self.subTest(playlist=playlist), self.assertRaises(ValueError):
                    build(config(playlist), dest, "example/room")
                self.assertEqual((dest / "opening.txt").read_bytes(), b"RH1\nsingle\n")

    def test_admin_song_file_builds_in_line_order(self):
        catalog = [{"recordsid": 7, "title": "<乙>", "url": "https://music.163.com/song?id=42"},
                   {"recordsid": 8, "title": "甲", "url": "https://music.163.com/song?id=41"}]
        keys = {PLAYER + "song?id=41": "audio-a", RESOLVER + "mpiid=8": "audio-a",
                PLAYER + "song?id=42": "audio-b", RESOLVER + "mpiid=7": "audio-b"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "songs.txt"
            path.write_text("# 注释\n\nhttps://y.music.163.com/m/song?id=41&uct2=x\n"
                            + CURRENT_ID + "\nhttps://music.163.com/#/song?id=42\n41\n", encoding="utf-8-sig")
            dest = Path(tmp) / "site"
            with patch("publish.SONG_FILE", path), patch("publish.song_albums", return_value={"41": "9", "42": "9"}), \
                    patch("publish.read_json", return_value=catalog) as fetch, \
                    patch("publish.media_key", side_effect=keys.__getitem__):
                self.assertEqual(build({"version": 1, "mode": "list"}, dest, "example/room"), ("playlist", 3))
                fetch.assert_called_once_with(PLAYER + "album?id=9")
            self.assertEqual((dest / "opening.txt").read_text(), "RH1\nplaylist\n8\t甲\ncurrent\t明日への扉\n7\t<乙>\n")
            html = (dest / "index.html").read_text()
            self.assertIn("example/room/edit/main/songs.txt", html)
            self.assertIn("&lt;乙&gt;", html)

    def test_conflicting_album_records_use_verified_alternative(self):
        def row(song, record):
            return {"url": "https://music.163.com/song?id=" + song, "recordsid": record, "title": song}

        def catalog(url):
            if url.startswith("https://music.163.com/api/song/detail/"):
                ids = json.loads(parse_qs(urlsplit(url).query)["ids"][0])
                self.assertEqual(ids, [41, 42])
                return {"songs": [{"id": song, "album": {"id": 9}} for song in ids]}
            return {PLAYER + "album?id=9": [row("41", 17), row("42", 17)],
                    "https://music.163.com/api/discovery/simiPlaylist?songid=42&limit=3&offset=0":
                        {"playlists": [{"id": 12}]},
                    PLAYER + "playlist?id=12": {"list": [row("42", 18)]}}[url]

        keys = {PLAYER + "song?id=41": "audio-a", RESOLVER + "mpiid=17": "audio-a",
                PLAYER + "song?id=42": "audio-b", RESOLVER + "mpiid=18": "audio-b"}
        with patch("publish.read_json", side_effect=catalog) as fetch, patch("publish.media_key", side_effect=keys.__getitem__):
            self.assertEqual(resolve(config({"songs": [41, 41, "42"]})), ("playlist", [("17", "41"), ("18", "42")]))
        self.assertEqual(sum(call.args == (PLAYER + "album?id=9",) for call in fetch.call_args_list), 1)

    def test_unverified_record_does_not_replace_published_feed(self):
        room = [{"recordsid": 8, "title": "同名曲", "url": "https://music.163.com/song?id=41"}]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            build({"version": 1, "mode": "single"}, dest, "example/room")
            path = dest / "songs.txt"
            path.write_text("# 标题\n\n41\n")
            with patch("publish.SONG_FILE", path), patch("publish.read_json", side_effect=[{"songs": [{"id": 41, "album": {"id": 9}}]}, room, {"playlists": []}]), \
                    patch("publish.media_key", side_effect=["原录音", "另一首"]), self.assertRaisesRegex(ValueError, "第 3 行.*41"):
                build({"version": 1, "mode": "list"}, dest, "example/room")
            self.assertEqual((dest / "opening.txt").read_bytes(), b"RH1\nsingle\n")

    def test_record_changed_after_album_import_is_rejected(self):
        row = {"recordsid": 17, "title": "A", "url": "https://music.163.com/song?id=41"}
        with patch("publish.read_json", side_effect=[{"songs": [{"id": 41, "album": {"id": 9}}]}, [row]]), \
                patch("publish.media_key", side_effect=["A", "A", "B"]), self.assertRaisesRegex(ValueError, "17 已改变"):
            resolve(config({"songs": [41]}))

    def test_invalid_and_oversized_lists_fail_before_lookup(self):
        with patch("publish.read_json", side_effect=AssertionError("unexpected network request")):
            for source in ({"songs": []}, {"songs": "41"}, {"songs": [False]}, {"songs": ["https://example.com/song?id=1"]},
                           {"songs": ["https://music.163.com/playlist?id=2"]}, {"songs": ["https://music.163.com/song?id=4&id=1"]},
                           {"songs": list(range(1, 102))}, {"songs": [41], "url": ""}):
                with self.subTest(source=source), self.assertRaises(ValueError):
                    resolve(config(source))
            self.assertEqual(resolve(config({"songs": [CURRENT_ID, 41], "limit": 1})), ("playlist", [("current", "明日への扉")]))

    def test_media_verification_reads_redirect_headers_only(self):
        blob = "a" * 32 + ".mp3"
        def redirect(location):
            return HTTPError("https://example.com", 302, "", {"Location": location}, io.BytesIO())
        with patch("publish.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [redirect("https://m1.music.126.net/old/obj/" + blob + "?vuutv=old"),
                                redirect("https://m2.music.126.net/new/obj/" + blob + "?vuutv=new"),
                                redirect("https://music.163.com/404")]
            self.assertEqual(media_key(PLAYER + "song?id=41"), media_key(RESOLVER + "mpiid=17"))
            self.assertIsNone(media_key(RESOLVER + "mpiid=18"))
            self.assertTrue(all(call.args[0].get_method() == "HEAD" for call in send.call_args_list))

    def test_full_library_is_sent_to_world_before_room_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ids = list(range(4000, 4122))
            catalog, songs = base / "catalog", base / "songs"
            catalog.write_text("".join(f"{sid}\t{i + 1}\t默认歌名\n" for i, sid in enumerate(ids)))
            songs.write_text("".join(f"https://music.163.com/#/song?id={sid}  # 第 {sid} 首 — 歌手 A / 歌手 B\n"
                                     for sid in reversed(ids)) + "4000  # 忽略重复行\n")
            with patch("publish.SONG_FILE", songs), patch("publish.WORLD_CATALOG", catalog), \
                    patch("publish.read_json", side_effect=AssertionError("offline catalog should suffice")):
                for mode in ("random", "fixed"):
                    build({"version": 1, "mode": "list", "order": mode}, base, "example/room")
                    new = (base / "room.txt").read_text().splitlines()
                    old = (base / "opening.txt").read_text().splitlines()
                    self.assertEqual(new[:2], ["RH2", mode])
                    self.assertEqual(new[2:], [f"b{i}:{sid}\t第 {sid} 首 — 歌手 A / 歌手 B"
                                               for i, sid in reversed(list(enumerate(ids)))])
                    self.assertEqual([x.split("\t")[0] for x in old[2:]], [str(i) for i in range(122, 22, -1)])

    def test_labels_are_optional_and_catalog_only_ids_are_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            catalog, songs = base / "catalog", base / "songs"
            catalog.write_text("-\n41\t-\t原曲 — 歌手\n")
            songs.write_text("41\n")
            with patch("publish.SONG_FILE", songs), patch("publish.WORLD_CATALOG", catalog):
                build({"version": 1, "mode": "list"}, base, "example/room")
                self.assertEqual((base / "room.txt").read_text(), "RH2\nfixed\nb1:41\t原曲 — 歌手\n")
                self.assertEqual((base / "opening.txt").read_bytes(), b"RH1\nsingle\n")
                songs.write_text("41  # C# <LIVE> — A & B\n")
                build({"version": 1, "mode": "list"}, base, "example/room")
                self.assertIn("C# &lt;LIVE&gt; — A &amp; B", (base / "index.html").read_text())

    def test_invalid_order_or_annotation_preserves_both_previous_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            build({"version": 1, "mode": "single"}, dest, "example/room")
            songs = dest / "songs"
            songs.write_text("# 标题\n41  # " + "长" * 161 + "\n")
            with patch("publish.SONG_FILE", songs):
                for order, error in (("rotate", "order"), ("fixed", "第 2 行")):
                    with self.assertRaisesRegex(ValueError, error):
                        build({"version": 1, "mode": "list", "order": order}, dest, "example/room")
            self.assertEqual((dest / "room.txt").read_bytes(), b"RH2\nsingle\n")
            self.assertEqual((dest / "opening.txt").read_bytes(), b"RH1\nsingle\n")


if __name__ == "__main__":
    unittest.main()
