import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import publish
import romaji


class NamedPlaylistTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.site = self.root / "site"
        (self.root / "index.template.html").write_bytes((publish.HERE / "index.template.html").read_bytes())
        (self.root / "playlists").mkdir()
        self.main = self.root / "songs.txt"
        self.main.write_text("1896138370  # 默认\n")
        self.other = self.root / "playlists" / "other.txt"
        self.other.write_text("# 1896138370\n1958727599  # 备用\n1958727599\n")
        paths = patch.multiple(publish, HERE=self.root, SONG_FILE=self.main)
        paths.start()
        self.addCleanup(paths.stop)
        self.config = {"version": 1, "activePlaylist": "主歌单", "playlists": {
            "主歌单": {"mode": "list", "file": "songs.txt", "order": "random"},
            "备用 <&>": {"mode": "list", "file": "playlists/other.txt", "order": "fixed"},
            "线上": {"mode": "playlist", "playlist": {"url": "https://music.163.com/playlist?id=42"}},
        }}
        self.fetch = Mock(side_effect=AssertionError("inactive playlist requested"))

    def build(self):
        publish.build(self.config, self.site, "example/home", self.fetch)
        return {name: (self.site / name).read_text() for name in ("room.txt", "opening.txt", "index.html")}

    def test_switch_updates_both_feeds_and_admin_link(self):
        before = self.build()
        self.assertEqual(before["room.txt"], "RH2\nrandom\nb39:1896138370\t默认\n")
        self.assertIn("edit/main/songs.txt", before["index.html"])
        self.config["activePlaylist"] = "备用 <&>"
        other = self.build()
        self.assertEqual(other["room.txt"], "RH2\nfixed\ncurrent\t备用\n")
        self.assertEqual(other["opening.txt"], "RH1\nplaylist\ncurrent\t备用\n")
        self.assertIn("备用 &lt;&amp;&gt;", other["index.html"])
        self.assertIn("edit/main/playlists/other.txt", other["index.html"])
        self.assertNotIn("默认", other["index.html"])
        self.assertEqual(publish.resolve(self.config), ("playlist", [("current", "备用")]))
        self.config["activePlaylist"] = "主歌单"
        self.assertEqual(self.build(), before)
        self.fetch.assert_not_called()

    def test_named_single_and_remote_sources(self):
        self.config["activePlaylist"] = "单曲"
        playlists = self.config["playlists"]
        playlists["单曲"] = {"mode": "single", "order": "random", "file": "playlists/other.txt"}
        self.assertEqual(self.build()["room.txt"], "RH2\nsingle-random\ncurrent\t备用\n")
        playlists["单曲"] = {"mode": "single", "song": 1896138370}
        self.assertTrue(self.build()["room.txt"].startswith("RH2\nfixed\nb39:1896138370\t"))
        playlists["单曲"] = {"mode": "single"}
        self.assertEqual(self.build()["room.txt"], "RH2\nsingle\n")
        self.config["activePlaylist"] = "线上"
        self.fetch = Mock(return_value={"list": [{"recordsid": 3, "title": "网络曲目"}]})
        result = self.build()
        self.fetch.assert_called_once_with("42")
        self.assertEqual(result["room.txt"], "RH2\nfixed\n3\t网络曲目\n")
        self.assertNotIn("edit/main/songs.txt", result["index.html"])
        self.assertIn("edit/main/config.json", result["index.html"])

    def test_invalid_selection_does_not_replace_previous_files(self):
        before = self.build()
        (self.root / "playlists/link.txt").symlink_to(self.main)
        bad = [{"activePlaylist": value} for value in ("", "缺失", None, [], 1)]
        bad += [{"playlists": value} for value in ({}, [], None, {"主歌单": "songs.txt"})]
        bad += [{"order": "random"}, {"showRomaji": "true"}]
        files = ["../songs.txt", "/tmp/songs.txt", "playlists/../songs.txt", "playlists/link.txt",
                 "playlists/missing.txt", "world-catalog.txt", None]
        bad += [{"playlists": {"主歌单": {"mode": "list", "file": path}}} for path in files]
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                publish.build({**self.config, **fields}, self.site, "", self.fetch)
        self.config["activePlaylist"] = "备用 <&>"
        for body, message in (("# 123\n", "为空"), ("# 123\ninvalid\n", "other.txt 第 2 行")):
            self.other.write_text(body)
            with self.assertRaisesRegex(ValueError, message):
                self.build()
        for name, text in before.items():
            self.assertEqual((self.site / name).read_text(), text)

    def test_only_selected_lyrics_published_and_cache_reusable_on_return(self):
        cache = self.root / "cache.json"
        url = publish.PLAYER + "song?id="
        cache.write_text(json.dumps({url + song: {"updated": 1000, "readings": {song: "test"}}
                                     for song in ("1896138370", publish.CURRENT_ID)}))
        with patch("romaji.time.time", return_value=1100):
            for name, count in (("主歌单", 2), ("备用 <&>", 1), ("主歌单", 2)):
                self.config["activePlaylist"] = name
                self.build()
                self.assertEqual(romaji.build(self.site, self.fetch, cache_path=cache, config=self.config), count)
                data = json.loads((self.site / "romaji.json").read_text())
                self.assertIn(publish.CURRENT_ID, data)
                self.assertEqual("1896138370" in data, name == "主歌单")
            self.config["showRomaji"] = False
            romaji.build(self.site, self.fetch, cache_path=cache, config=self.config)
            self.assertEqual(json.loads((self.site / "romaji.json").read_text()), {"showRomaji": False})
        self.fetch.assert_not_called()
