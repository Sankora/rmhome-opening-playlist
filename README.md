# 开房歌单

新房间由播放器所有者读取 GitHub Pages 的 `room.txt`。可播放指定单曲、从文本曲库随机抽取一首，或载入最多 100 首的队列。同一房间只决定一次，后来加入的玩家跟随房间播放状态。

## 在线管理

有仓库写权限的管理员可以从首页进入 GitHub 编辑歌曲列表或开房模式，也可以提交拉取请求供审核。提交到 `main` 后，工作流先校验配置，再部署。校验或音乐接口失败时，上一版继续提供服务。

### 切换和新增歌单

在 [config.json](config.json) 里把 `activePlaylist` 改成 `playlists` 中的一个名称，提交到 `main` 后自动发布。名称要完全一致。只发布选中的歌单，网页、下载和新房间使用同一份配置。世界仍读取 `room.txt`，已开播的房间保留原队列。

```json
{
  "version": 1,
  "showRomaji": true,
  "activePlaylist": "默认歌单",
  "playlists": {
    "默认歌单": {"mode": "list", "file": "songs.txt", "order": "random"},
    "日语示例": {"mode": "list", "file": "playlists/example.txt", "order": "fixed"}
  }
}
```

- 切到「日语示例」只需改一行 `"activePlaylist": "日语示例"`。改回 `"默认歌单"` 就会重新从 [songs.txt](songs.txt) 随机选歌。
- 新增歌单时，参照 [playlists/example.txt](playlists/example.txt) 创建文件，例如 `playlists/night.txt`。在 `playlists` 中添加 `"夜晚": {"mode": "list", "file": "playlists/night.txt", "order": "random"}`，再按需切换。文件名可用中英文、数字、空格、下划线和短横线。
- 每张歌单独立设置播放方式。使用 `{"mode": "single", "order": "random", "file": "playlists/night.txt"}` 可从夜晚歌单随机抽一首。也可以用 `{"mode": "single", "song": 1896138370}` 指定单曲，或用 `{"mode": "playlist", "playlist": {"url": "https://music.163.com/playlist?id=594374951"}}` 接入网易云公开歌单。
- `version` 和 `showRomaji` 放在顶层。下文的旧版单歌单配置可以整份使用，也可以把其中的 `mode`、`order`、`song`、`playlist` 等播放设置放进一个命名歌单。两种结构不能混写。

生效歌单名称不存在、文件缺失或没有可用歌曲时，发布会失败，线上保留上一版。未选中的歌单不会加载，切换前请确认内容。

### 按行维护歌曲列表

在歌单的 `file` 指定的文本文件中每行写一个网易云单曲链接或歌曲 ID。省略 `file` 时使用 [songs.txt](songs.txt)。行尾可用空格和 `#` 标注歌名、歌手。在行首加 `#` 可以暂时停用这首歌，去掉即可恢复。

```text
123456  # 示例曲名 A — 歌手 A
# 234567  # 示例曲名 B — 歌手 B
```

文本曲库支持 1 到 1024 首。空行和以 `#` 开头的行会被忽略，相同的网易云歌曲 ID 只取第一次。未填写标注时使用曲库或点歌器的标题。普通增删与排序只需改这份文件。世界中已绑定的曲目直接使用对应的单曲地址。新增的曲目使用已有点歌器编号，并在发布时核对原曲与该编号指向的音频。查不到有效对应时，构建日志会指出行号。

在 [config.json](config.json) 中设置开房模式与顺序。

| 配置 | 新房间的播放方式 |
| --- | --- |
| `"mode": "list", "order": "random"` | 从整个文本曲库无放回洗牌，最多取 100 首。 |
| `"mode": "list", "order": "fixed"` | 按文本顺序取前 100 首。 |
| `"mode": "single"` | 播放世界内置的开场歌曲。 |
| `"mode": "single", "song": 1896138370` | 播放网页指定的一首歌；`song` 也可填写网易云单曲链接。 |
| `"mode": "single", "order": "random"` | 每个新房间从选中的文本歌单中随机抽取一首。 |

指定《恋の宅配便 (feat. AZKi)》：

```json
{
  "version": 1,
  "mode": "single",
  "showRomaji": true,
  "song": "https://music.163.com/song?id=1896138370"
}
```

从列表随机抽一首，使用下面的配置（移除 `song`）：

```json
{
  "version": 1,
  "mode": "single",
  "order": "random"
}
```

随机单曲在每个新房间中抽取，候选可以超过 100 首；以 `#` 停用的歌曲不参与。`song` 和 `order: random` 不能同时配置。指定歌曲时，已有世界曲库可直接解析；新增歌曲须通过点歌器播放地址校验。只写 `mode: single` 则保持使用世界内置单曲。接口失败或超时时仍由世界使用内置歌曲降级。

GitHub Pages 提供静态文件，直接请求 `room.txt` 会读到完整曲库、原始顺序和配置的模式。世界在开房时执行抽取。网页上的「下载本次开房歌单」也会独立执行一次相同规则，把已选定顺序的歌单下载到本地。纯 GitHub Pages 无法在各房间的匿名读取之间保存游标，因此没有跨房递进模式。

### 从配置载入歌单

将 `mode` 设为 `playlist`，在 `playlist` 中选择一种来源。

- `url` 使用网易云公开歌单链接。网易云歌单内容变更后，可以在 Actions 手动运行 Publish opening playlist 更新快照。
- `songs` 直接保存单曲链接或歌曲 ID 的有序 JSON 数组，例如 `{"songs": [1958727599, "https://music.163.com/song?id=27867073"]}`。
- `tracks` 使用点歌器给出的 `recordsid` 与 `title`，或用兼容项 `{"current": true}` 排入《明日への扉》。网易云的歌曲 ID 填在 `songs` 中。

可选的 `playlist.limit` 控制按顺序载入的首数，范围为 1 到 100。

```json
{
  "version": 1,
  "mode": "playlist",
  "playlist": {
    "tracks": [
      {"current": true},
      {"recordsid": 1, "title": "연애의 조건 (Love Options) - BESTie"}
    ]
  }
}
```

## 发布与验证

在仓库的 Settings → Pages → Source 选择 **GitHub Actions**。推送到 `main` 或手动运行发布工作流即可部署。从仓库的 Deployments 打开歌单首页，世界读取同一站点下的 `room.txt`。

旧版世界通过 `opening.txt` 按文件顺序取得最多 100 首已核对点歌编号的歌曲。新版世界使用 `room.txt`。

随机单曲需要世界安装支持 `single-random` 的开房控制器；旧控制器会降级播放内置歌曲。指定单曲复用现有的一首歌曲队列协议，已支持 `room.txt` 的世界可直接使用。

`world-catalog.txt` 按世界中预设的顺序保存 URL 槽位。单独一行的 `-` 是预留位置。日常增删与排序只需编辑相应歌单的文本文件。

本地用 Python 3 运行 `python3 -m unittest -v` 和 `python3 publish.py`，生成结果在 `_site`。网页下载逻辑可用 Node.js 18+ 运行 `node --test test_download.js` 验证。运行 `python3 -m http.server --directory _site 8000` 可以预览首页和下载响应。

音频、歌词和封面由世界现有播放器获取。新开房受 GitHub Pages 缓存刷新时间影响，已经开播的房间保留现场队列。

## 日语歌词的罗马音

`config.json` 顶层的 `showRomaji` 适用于全部播放模式。设为 `true` 或省略时默认开启。设为 `false` 会同时隐藏字幕内嵌、接口逐行提供和自动补全的罗马音，保留原文与译文。请使用 JSON 布尔值，不加引号。

每个客户端首次播放日语歌时读取同站的 `romaji.json`，成功后在本次进房期间复用。读取期间先显示原文和译文。旧文件缺少开关时按开启处理。下载失败时仍可显示接口自带的读音，下一首日语歌会重试。开关随 GitHub Pages 发布，已读取配置的玩家重新进房后可取得更新。

生成器和世界都按整首歌的带时间戳原词判断语种，忽略标题、署名、翻译和纯标点。有效原句中含假名的句子超过一半才启用日语读音。日语歌里的纯汉字句还需紧邻含假名的原句，并排除部分常见中文用字。混合语种或全篇只用汉字的日语歌可能漏标。

开启时优先使用 SRT 或逐行数据中的罗马音，缺读音时再使用自动补全。当前句与前后句都可按原文、罗马音、译文显示。世界会过滤可识别的非日语注音，保留原词和翻译。关闭时发布文件只含开关，跳过歌词抓取和生成，保留已有缓存供再次开启时使用。

开启时，`romaji.py` 扫描生效文本歌单的启用曲目、内置歌曲和 `room.txt` 中的曲目。旧版单歌单配置仍会扫描默认曲库。切换歌单时会保留其他歌单有效期内的缓存，只发布当前需要的读音。临时点播的库外歌曲仍可显示接口自带的罗马音。生成器沿用 LyricsX 的 Cutlet 读音修正、空白保留和 OpenCC 繁体重试逻辑，无需启动桌面程序。补全文件以歌曲信息和原句的组合哈希为键，除开关外只存生成的读音。人名和特殊唱法可能读错。

本地使用 Python 3.12，先运行 `python3 -m pip install -r requirements.txt` 和 `python3 publish.py`，再运行 `python3 romaji.py`。首次逐首限速读取歌词，后续复用 30 天内的结果。缓存 `.romaji-cache.json` 在发布目录之外，刷新失败时保留上次成功的读音。清掉本地缓存后可重新生成。
