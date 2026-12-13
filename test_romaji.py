import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import publish
import romaji


def song(*bodies, rows=None):
    srt = "name: テスト\nsinger: 歌手\n"
    for index, body in enumerate(bodies, 1):
        srt += f"{index}\n00:00:0{index},000 --> 00:00:0{index+1},000\n{body}\n\n"
    return {"srt": srt, "lines": rows or []}


class JapaneseReadings(unittest.TestCase):
    def test_language_uses_the_whole_song_and_nearby_originals(self):
        def generated(*bodies):
            return [line for _, line, _ in romaji.missing_lines(song(*bodies))]

        self.assertEqual(generated("作詞：あい", "我的太阳\nぼくの太陽", "中文歌词", "ありがとう"), [])
        self.assertEqual(generated("Hello", "안녕", "ありがとう"), [])
        self.assertEqual(generated("你好", "ありがとう"), [])
        self.assertEqual(generated("明日", "空を見て", "あの日", "作曲：あい", "遠方", "Hello",
                                   "また会おう", "春が来た", "夜の空"),
                         ["明日", "空を見て", "あの日", "また会おう", "春が来た", "夜の空"])
        self.assertEqual(generated("あの日", "我的太阳", "今でも", "明日", "晴れるよ"),
                         ["あの日", "今でも", "明日", "晴れるよ"])

    def test_only_missing_japanese_cues(self):
        data = song("作詞：あい", "雨が降る\nAme ga furu\n下雨了", "冬の朝\n冬天的早晨\nFuyu no asa",
                    "晴れ（晴天）\n晴天", "明日", "Hello", "ギター：A")
        self.assertEqual([(line, source) for _, line, source in romaji.missing_lines(data)],
                         [("晴れ（晴天）", "晴れ"), ("明日", "明日")])
        for data in (song("无翻译", "明日\nあした", "作詞：あい"), {}, None,
                     {"srt": "00:xx:01-->00:02\nあ\n"}):
            self.assertEqual(list(romaji.missing_lines(data)), [])

    def test_complete_and_partial_structured_readings(self):
        parts = [{"text": "雨が", "startTime": 0.8, "romanization": "Ame ga"},
                 {"text": "降る", "startTime": 1.5, "romanization": "furu"}]
        data = song("雨が 降る\n下雨了", rows=parts)
        self.assertEqual(list(romaji.missing_lines(data)), [])
        for value in ("", "？", None, "日文", "<b>furu</b>"):
            parts[1]["romanization"] = value
            self.assertEqual(len(list(romaji.missing_lines(data))), 1)
        parts[1]["romanization"] = "furu"
        parts[1]["startTime"] = 2.1
        self.assertEqual(len(list(romaji.missing_lines(data))), 1)

    def test_spacing_and_traditional_retry(self):
        engine = romaji.Romanizer.__new__(romaji.Romanizer)
        engine.engine, engine.traditional = Mock(), Mock()
        engine.traditional.convert.return_value = "風"
        engine.engine.romaji.side_effect = ["Watashi", "?", "Kaze"]
        self.assertEqual(engine.convert("私　 风  ABC"), "Watashi　 Kaze  ABC")
        engine.traditional.convert.assert_called_once_with("风")
        engine.engine.romaji.side_effect = ["??", "??"]
        self.assertIsNone(engine.convert("车"))

    def test_lyricsx_exceptions(self):
        reader = romaji.Romanizer()
        self.assertEqual(reader.convert("私　私"), "Watashi　Watashi")
        result = reader.convert("「私」・私")
        self.assertTrue(all(mark in result for mark in "「」・"))

    def test_only_active_library_and_room_extras(self):
        with patch.object(publish, "SONG_FILE") as songs:
            songs.read_text.return_value = "# 123\n456  # custom\nhttps://music.163.com/song?id=456\n"
            urls = set(romaji.sources("RH2\nfixed\nb1:789\ttest\ncurrent\tnative\n42\textra\n"))
        self.assertEqual(urls, {publish.PLAYER + "song?id=" + key for key in
                                ("456", "789", publish.CURRENT_ID)} | {publish.RESOLVER + "mpiid=42"})

    def test_cache_failure_and_scope(self):
        engine = Mock()
        engine.convert.return_value = "Hare"
        with tempfile.TemporaryDirectory() as folder, patch.object(publish, "SONG_FILE") as songs:
            path = Path(folder)
            site = path / "site"
            site.mkdir()
            (site / "room.txt").write_text("RH2\nfixed\ncurrent\ttest\n", encoding="utf-8")
            songs.read_text.return_value = "1\n"
            cache = path / "cache.json"
            fetch = Mock(side_effect=[song("晴れ（晴天）\n晴天"), OSError("offline")])
            with redirect_stderr(io.StringIO()):
                self.assertEqual(romaji.build(site, fetch, engine, cache), 1)
            engine.convert.assert_called_once_with("晴れ")
            key = romaji.reading_key("name: テスト\nsinger: 歌手", "晴れ（晴天）")
            self.assertEqual(json.loads((site / "romaji.json").read_text()), {"showRomaji": True, key: "Hare"})
            fetch = Mock(return_value=song("中文"))
            romaji.build(site, fetch, engine, cache)
            fetch.assert_called_once_with(publish.PLAYER + "song?id=" + publish.CURRENT_ID)
            # After expiry a failed refresh retains the last successful song.
            with patch("romaji.time.time", return_value=5000000000), redirect_stderr(io.StringIO()):
                self.assertEqual(romaji.build(site, Mock(side_effect=OSError()), engine, cache), 1)
                self.assertEqual(romaji.build(site, Mock(return_value={"srt": "error"}), engine, cache), 1)
            with patch("romaji.Romanizer", side_effect=AssertionError("Warm cache initialized MeCab")):
                self.assertEqual(romaji.build(site, fetch, cache_path=cache), 1)
            songs.read_text.return_value = "# 1\n"
            self.assertEqual(romaji.build(site, fetch, engine, cache), 0)

    def test_visibility_round_trip_keeps_playlists_and_cached_readings(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(publish, "SONG_FILE") as songs:
            songs.read_text.return_value = ""
            site = Path(folder) / "site"
            cache = Path(folder) / "cache.json"
            config = {"version": 1, "mode": "single", "song": 1896138370}
            publish.build(config, site, "")
            playlists = {name: (site / name).read_bytes() for name in ("opening.txt", "room.txt")}
            engine = Mock()
            engine.convert.return_value = "Hare"
            romaji.build(site, lambda _: song("晴れ"), engine, cache, config=config)
            enabled = (site / "romaji.json").read_bytes()
            self.assertIs(json.loads(enabled)["showRomaji"], True)
            original_cache = cache.read_bytes()
            offline = Mock(side_effect=AssertionError("No lyric request expected"))
            with patch("romaji.Romanizer", side_effect=AssertionError("No tagger expected")):
                config["showRomaji"] = False
                publish.build(config, site, "")
                self.assertEqual(romaji.build(site, offline, cache_path=cache, config=config), 0)
                self.assertEqual(json.loads((site / "romaji.json").read_text()), {"showRomaji": False})
                self.assertEqual(cache.read_bytes(), original_cache)
                self.assertEqual(playlists, {name: (site / name).read_bytes() for name in playlists})
                config["showRomaji"] = True
                self.assertEqual(romaji.build(site, offline, cache_path=cache, config=config), 1)
                self.assertEqual((site / "romaji.json").read_bytes(), enabled)

    def test_visibility_rejects_non_booleans_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            for value in (0, 1, None, "false", "true", [], {}):
                config = {"version": 1, "mode": "single", "showRomaji": value}
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "showRomaji"):
                    publish.build(config, site, "")
                with self.assertRaisesRegex(ValueError, "showRomaji"):
                    romaji.build(site, config=config)
            self.assertEqual(list(site.iterdir()), [])

    @patch("romaji.time.sleep")
    def test_back_off_on_rate_limit(self, sleep):
        denied = HTTPError("url", 429, "Too many requests", {"Retry-After": "42"}, None)
        with patch.object(publish, "read_json", side_effect=[denied, {"srt": ""}]) as read:
            self.assertEqual(romaji.read_song("url"), {"srt": ""})
            self.assertEqual(read.call_count, 2)
            sleep.assert_any_call(42)
