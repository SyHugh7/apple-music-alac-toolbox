# Apple Music 歌词 / 封面 / 元数据工具箱（TTML + LRC）

为本地音乐库批量获取 **逐字/行级时间轴歌词**（`.ttml` + `.lrc`，源与优先级可分别配置），
补全 **封面**（重点：LX Music 下载的无封面歌），并把 AM 抓下来的
**英文/罗马音元数据还原成原语言**（逐字段勾选、可确认）。

```
D:\Music\TTML\                     ← 聚合输出（保留原目录结构）
    Apple Music ALAC\ALAC\李健\依然\08. 贝加尔湖畔.ttml
    lx.music\云女孩.ttml
    reports\lyrics-report-*.csv     ← 每次抓取/扫描的报告
    tool\                           ← 本项目
        run_gui.bat         新分页 GUI（歌词 / 封面 / 元数据 / 设置）
        run_gui_legacy.bat  旧单页 GUI（lyrics_gui.py）
        run_tool_cli.bat    musiclib 命令行（lyrics / cover / meta / post）
        run_cli.bat         旧的批量抓取命令行
        run_translate.bat   同步翻译：把双语 .lrc 的译文迁移进 TTML
        confirm_gui.py      可单独拉起的确认页（预览/选源）
        post_hook.py        Go 下载器（start.bat）下载完成后的入口
        config.yaml         路径 / 四组源优先级 / 行为（与 Go 共用）
        musiclib\           共享核心：am / netease / qq / kugou / itunes
        gui\                app.py（主窗口+设置）+ pages.py（三页）
        lyrics_gui.py       旧 GUI（保留）
        lyrics_core.py      旧核心（旧 GUI / 翻译 / 还原原名仍用）
        cli.py              旧命令行
        config.json         旧 GUI 上次设置
```

## 快速开始

1. 双击 `run_gui.bat`，四个页签：**歌词 / 封面 / 元数据 / 设置**
2. **歌词**：选目录 → 扫描 → 勾选 → “开始抓取”；默认每首都弹确认页：
   - 上方每源一列，候选卡标出 `TTML xx KB / LRC xx KB`
   - **中间**：分别选 `.ttml` / `.lrc` 用哪个源；`写 .ttml` / `写 .lrc` / `翻译` 只影响本次
     （例：只写 `.ttml`、忽略 `.lrc`；关掉翻译则文件本体和写入都不带译文），不写设置
   - 下方“文件本体”页签直接显示最终写入的 `.lrc`（带时间戳）/ `.ttml`（原始 XML，显示时仅换行）
   - **翻译**：按“最近时间戳 + 跳过 credits”对齐；优先沿用旧 TTML 的 `x-translation` / 旧 `.lrc` 双语，其次取网易云 `tlyric`，
     附加到 AM/酷狗/QQ 的歌词上；LRC 同时间戳双语，TTML 写 `ttm:role="x-translation"`
     （卡片预览里的 `↳` 就是译文；开关切换会直接刷新“文件本体”）
   - 勾“我懒得看了”直接取默认（LRC 优先与 TTML 同源）
   - 右下角 **打开歌曲目录** 可直接在资源管理器里定位当前这首歌
3. **封面**：默认目录 `D:\Music\lx.music`，只列出**没有内嵌封面**的歌（LX 场景）；
   点“补全选中”逐首看缩略图确认，或“批量自动”。确认页里**跨列单选**一张（默认选最高分），
   底部显示“使用封面：源 / 候选”，确认即写这一张
4. **元数据**：默认目录 AM 的 `ALAC` 输出；逐首搜索多源原名/封面，确认页里**逐字段勾选**。
   日文原名候选（iTunes jp / QQ / 网易云的假名标题、假名艺术家）会保留并排在下拉最前；
   点 **全选原名** 可一键勾选标题/艺术家/专辑的日文原名；字段仍可手动输入
5. **设置**：四组优先级（LRC/TTML/封面/元数据）可上下移动；token、路径、代理、确认策略、
   **界面主题（默认暗色，可切 light/auto）**。歌词页右上角也有 **源排序…** 按钮

**覆盖前的备份**：写入 `.ttml/.lrc` 时，旧文件会先复制到
`D:\Music\TTML\tool\backups\<时间戳>\<原相对路径>`（不移动原文件；日志里会打印备份路径）。

**对每首同时做事**：歌词页“对每首执行：抓歌词 / 补封面 / 还原元数据”可任意组合；
确认页底部也有“同时补封面 / 同时还原元数据”（只对当前这首）。

**批量节奏（v3，流水线）**：选中多首后，后台**边检索边出确认窗口**——
检索到第 1 首就弹第 1 首；你选的时候，后台继续检索第 2、3 首。
歌词/封面/元数据勾了“同时…”会在同一首的检索阶段一起取好，衔接时不再临时联网。
所有页面共用一把任务锁：批量/确认窗口进行中，点扫描或开始只会提示“正在…中”，
避免重复开批处理；但后台的检索不会被这个锁拦住。
元数据确认页的每个字段下拉框是**可编辑**的，候选里没有原名时可以直接输入。

结果：`<歌曲>.ttml` 和 `<歌曲>.lrc` 写到歌曲同目录，`.ttml` 同时镜像到 `D:\Music\TTML`。

## 与 start.bat（Go ALAC 下载器）联动

```
粘贴 URL → 下载 .m4a → post_hook.py
  ├─ 下载歌词？[Y/n]  → 多源（含 AM）→ 必要时拉起确认页 → 写 .lrc + .ttml
  └─ 元数据还原？[Y/n] → 多源原名/封面候选 → 逐字段勾选 → 写标签
```

- `start.bat` 会读取 `D:\Music\TTML\tool\config.yaml` 的 `amdl` 段（repo / emulator / AVD / 端口 /
  post 的 python 与脚本），没装 Python 时自动用 bat 里的默认值。
- 回退到旧的内联歌词：`set AMDL_LEGACY_LYRICS=1`（或改 `amdl.legacy_lyrics: true`）。
- 只想跑工具、不下载音频：`run_tool_cli.bat post --file "..."`。

## 数据源

| 源 | 说明 | 逐字 |
|---|---|---|
| 网易云 yrc | `api/cloudsearch/pc` 搜索 + `api/song/lyric?yv=-1` | ✅ 每字 begin/duration |
| 酷狗 KRC | `mobilecdn` 搜索 + `lyrics.kugou.com/download?fmt=krc`，krc1 XOR(16B key)+zlib 解密 | ✅ 每字 |
| QQ 音乐 QRC | lite musicu：`DoSearchForQQMusicLite`（`search_type=7`）+ `GetPlayLyricInfo`（qrc/trans/roma），`qrc.py` 里移植了 Folia 的 QQ 专用 DES 解密 | ✅ 每字 + 翻译/罗马音（与 Folia 同款接口） |
| Apple Music | `musiclib.am`：dev token + `media-user-token`；TTML **原样**保存，解析 `p/span` 生成行级 LRC | 官方只有行级/无时间（`Line`/`None`）；逐字看源 |
| iTunes Search API | 封面、元数据（原名/日期/音轨），无需登录，日区/美区合并 | — |
| AMLL 社区库 | `amll-dev/amll-ttml-db`（CC0，3000+ 人工逐字 TTML） | ✅ 但覆盖面小，默认未启用 |

匹配策略：`标题 0.62 · 艺术家 0.18 · 时长(±6s) 0.20`，自动惩罚 `live/remix/instrumental/karaoke`；
QQ 额外给“同歌手 + 时长差 ≤3s”加 0.35（日文曲名常写成片假名，如 `knot` → `ノット`）；
低于阈值不落盘，且会依次尝试前 3 个候选（网易云某版本没有 yrc 时自动换下一个）。

质量闸门（任一不通过即丢弃，绝不写错歌）：
- 行数 ≥4、非纯 credits、字数 ≥20、零时长字 <15%
- 每个字必须在所属行区间内
- 歌词结束时间必须落在音频时长的合理范围（防止版本不符）

## 2026-12-11 更新（确认页编辑 / 替换确认 / 筛选 / 检查）

- **歌词确认页工作区**：下方分「文件原始内容（只读）」与「工作区（可编辑）」（分栏自动对半，
  不用手动拖）；源列区按候选内容高度（150–300px，超出可滚动），不再占满上半屏，空间留给文件本体；确认页按屏幕工作区尽量大（1080p 下约 1400×1000）并弹出时置顶，拿焦点/点一下后自动取消置顶；
  工作区的编辑**直接落盘**；LRC/TTML 语法高亮；err/warn 只做提示（**问题行整行红/黄**），不拦截保存；
  每个格式一个「恢复原始」。
- **旧文件替换**：写盘前已有 `.lrc` / `.ttml` / 内嵌封面 / `cover.jpg|png` 时，
  **在原确认页内**出现「已有旧文件」三选一：不替换 / 覆盖 / 替换 + .bak（可勾本批），
  不再单独弹出第二个窗口；`.bak` 编号 `x.bak → x.bak1 → x.bak2 …`。
  开关：`behavior.overwrite = ask | always | never`（默认 ask；ask 时确认页里选，CLI 无确认页则默认备份后替换）。
- **筛选重制**：三页共用筛选条（缺/有 TTML/LRC/封面、只看 ⚠、状态、关键字 AND / `-词` 排除）；
  筛选变化不丢选择；全选可见 / 全不选 / 反选；列头排序。
- **翻译源顺序**：默认 网易云 → QQ → Apple Music → 旧文件，
  可改 `behavior.translate_sources`（设置页也会写入）；确认页显示本次翻译来源。
- **封面更多信息**：尺寸、格式、体积、来源、匹配分、原图 URL、系统看图；尺寸 < 600 标 ⚠。
- **扫描状态留存**：三页各自记住上次扫描的目录/时间/结果，重开工具自动恢复列表；「扫描」按钮旁显示「上次扫描：12-11 20:30 · 123 首」（状态存 `cache/scan_state.json`，不入库）。
- **封面确认页顶部**：显示现有内嵌封面（缩略图 + 尺寸/格式/体积）与目录里的 `cover.jpg|png`，写之前就能对照。
- **元数据检查**：`check --file/--dir`（或元数据页「检查格式」）报告
  文件名合法性、容器可解析、标签缺失、`covr/APIC/picture` 的声明 MIME 与实际图片头是否一致。

## 功能清单

**分页工具集（新）**
- **歌词页**：多源（AM/网易云/QQ/酷狗/AMLL）+ 勾选源 + 双输出（.lrc/.ttml）+ 换候选 + 停止
- **封面页**：只扫无内嵌封面（LX）；iTunes/AM/网易云/QQ 多源；缩略图确认；写 covr + cover.jpg
- **元数据页**：字段级候选（标题/艺术家/专辑/日期/音轨/碟/封面）；逐项勾选；可选重命名 `.m4a/.lrc/.ttml`；可回滚
- **设置页**：LRC/TTML/封面/元数据四组优先级（↑↓）；token/路径/代理/确认策略/“懒得看了”行为
- **确认页**：`confirm_gui.py` 可单独从 cmd 拉起，用于 start.bat 下载后预览选择

**扫描 / 展示（旧单页 GUI 也保留）**
- 递归扫描根目录下所有音频（flac / mp3 / m4a / wav / ogg / opus / aac）
- 自动读取标签（标题/艺术家/专辑/时长），读不到就用「文件名 + 目录结构」推断
- 列表显示：标题、艺术家、时长、格式、是否有 LRC、是否有 TTML、状态
- 过滤：**四个条件可任意交叉组合** —— 缺 TTML / 有 TTML / 有 LRC / 无 LRC；
  例：「缺 TTML + 有 LRC」= 只勾前两项中的 缺TTML 与 有LRC；下方两个快捷键一键预设
  - 规则：**某一维两个都不勾 = 该维不限**（不会出现列表空掉的情况）
  - `只看 ⚠`：只看强制写入 / 校验异常的歌
- 关键字搜索框实时过滤

**⚠ 异常/强制写入标记**
- 文件级持久化登记表：`D:\Music\TTML\reports\quality-flags.json`，重新打开工具仍会显示
- 即使没有登记表，扫描时也会自动检测：XML/时间轴校验失败、逐字 span < 20
- 表现：该行**黄色高亮**、TTML 列显示 `✔ ⚠`、状态列写原因（如 `字数过少 (7)`）

**选择**
- 每行首列是复选框（点一下切换），支持 全选 / 全不选 / 反选 / 只选缺 TTML
- 已写入成功的行自动变绿，失败的变橙

**抓取**
- 后台线程批量抓取，进度条 + 实时日志，可随时 **停止**
- 自动多源、多候选回退（同一次运行内）
- **强行下载**：`忽略匹配分（低置信度也下）`、`跳过质量闸门（时长/时间轴异常也写）` 两个独立开关；
  另有「强行抓取(忽略分数/质检)」按钮一键全开（会先弹窗确认）；写入时状态列会标记 `⚠跳过质检(原因)`
- **换候选…**：双击任意行弹出候选窗（跨源搜索结果按分数排序），手动指定后重试
- 节流间隔可调（默认 1.2s，避免接口限流）

- **搜索关键词别名**：「换候选」窗口顶部可改关键词（罗马音 → 日文原名/中文名命中率暴涨），
  选中后自动记住到 `aliases.json`，下次直接用它搜索，并跳过匹配分阈值
- **无源时按行估算**（`☐ 无源时按行估算逐字`）：拿不到逐字源时，用本地 `.lrc` 的行时间
  按「CJK 逐字 / 拉丁按词」权重均分，生成可扫字的 TTML（近似，写入时标 ⚠ 估算）
- **正文比对闸门**：抓到的逐字正文会与本地 `.lrc` 正文比对，相似度 < 0.30 直接拒绝，
  避免「标题像其实是另一首歌」（这个坑真的踩到过）

**输出**
- 写歌曲同目录（可选开关）
- 聚合镜像到 `D:\Music\TTML`（保留 `原相对路径`），可改目录
- 「覆盖已有 TTML」开关（默认跳过已有）

**还原原名（Apple Music 英文/罗马音元数据 → 原语言原名）**
- 用网易云 / QQ / 酷狗 搜索猜原名（`Koiwa Omoino Mama / HITOMITOI` → `恋は思いのまま / 一十三十一`）
- 可只改标签，也可同时**重命名音频 + 同目录 .lrc/.ttml**（保留 `01. ` 序号前缀）
- 每首写 `<音频>.namerestore.json` 备份，另汇总到 `renames.json`
- 回滚：`run_cli.bat` 同级执行 `python restore_names.py "D:\music" --restore`
- 入口：GUI 按钮「还原原名…」（选中行=只处理选中，未选中=处理当前筛选结果）；命令行 `restore_names.py`

**其它**
- 代理设置（默认读环境变量 `HTTPS_PROXY`，如 `http://127.0.0.1:10090`）
- 最低匹配分、数据源开关（网易云 / 酷狗）
- 导出扫描报告 CSV（每首一行：标题/艺术家/专辑/时长/格式/LRC/TTML/状态/路径）
- 打开所在文件夹、用系统播放器试听
- 设置自动记忆到 `config.json`
- **同步翻译**：把双语 `.lrc` 的译文迁移进 TTML（`run_translate.bat`，详见下节）

## 命令行

```bat
:: 新工具（musiclib）
run_tool_cli.bat lyrics --file "D:\Music\xxx\song.m4a"           :: 多源 + 确认页
run_tool_cli.bat lyrics --file song.m4a --no-confirm                :: 直接按优先级取第一
run_tool_cli.bat cover  --file song.flac                            :: 封面候选 + 确认
run_tool_cli.bat meta   --file song.m4a --rename                    :: 元数据还原（可改名）
run_tool_cli.bat post   --file song.m4a                             :: 下载后交互（歌词→元数据）
run_tool_cli.bat am-search "贝加尔湖畔 李健"                        :: 调试 AM 搜索
run_tool_cli.bat check  --dir "D:\Music\lx.music"                 :: 检查元数据/封面/文件名格式
run_tool_cli.bat fix-ttml --root "D:\Music"                       :: 预览翻译 span 顺序问题
run_tool_cli.bat fix-ttml --root "D:\Music" --apply               :: 备份后修正旧 TTML

:: 确认页单独拉起（也可以被 Go/start.bat 调用）
python confirm_gui.py --job job.json --out result.json
python confirm_gui.py --job job.json --no-gui --out result.json     :: 无桌面

:: 旧批量抓取
run_cli.bat "D:\music"                                   :: 抓取所有缺 TTML 的
run_cli.bat "D:\music" --limit 5 --force                 :: 试跑 5 首并覆盖
run_cli.bat "D:\music" --out "D:\Music\TTML" --proxy "http://127.0.0.1:10090"
run_cli.bat "D:\music" --sources netease                 :: 只用网易云
run_cli.bat "D:\music" --ignore-score --ignore-quality   :: 低置信度/异常也强行写
```

## 同步翻译（TTML ← 双语 LRC）

歌词翻译有两个来源：① 33 首歌的 `.lrc` 是**双语对照**（同一时间戳两行：原文 + 中文译文），`translate_ttml.py` 直接迁移；② 其余 22 首外文歌由人工翻译（`tool/manual/fix-27.json`，参考同库风格）。最终 **55 首 / 2244 行**译文，播放器在原歌词下面同步显示中文：

```xml
<p begin="18.700" end="25.000" lrc:key="L4" ttm:agent="v1">
  <span begin="18.700" end="18.900">ハ</span>
  ...
  <span ttm:role="x-translation" xml:lang="zh-Hans">褪去高跟鞋　慵卧沙发之上</span>
</p>
```

- **默认只迁移**：不联网、不调用模型，几秒跑完
- 匹配规则：文本相似度 ≥0.82（或 ≥0.9 忽略时间差）+ 原文长度比 0.65~1.35 + 一对一贪心；**宁可少迁，绝不错配**
- 幂等：已有 `x-translation` 的跳过；`--force` 重写
- 同时更新歌曲目录和 `D:\Music\TTML` 镜像
- 备份：`tool/backups/<时间戳>/`；报告：`reports/translate-*.csv`
- 中文歌默认跳过；`--prefer fill` / `--prefer model` 可选用本地 llama-server 补缺或重译（默认关闭，8B 模型直译腔偏重）
- **半拉子文件已人工补齐**：29 首 305 行（`tool/manual/fix.json`，合并句按语义拆译）；另人工翻译 22 首无 LRC 的外文歌（730 行，`fix-27.json`）。全库 55 首 / 2244 行，只剩标题与制作信息不译

```bat
run_translate.bat --dry-run          :: 先看匹配结果，不写文件
run_translate.bat                    :: 全量迁移（当前 55 首 / 2244 行）
run_translate.bat --only "Koiwa"     :: 只处理路径含关键字的
run_translate.bat --force            :: 已有翻译也重写
```

> Folia 会缓存歌词：改完要在「设置 · 本地文件夹」点「重新检查文件夹」，否则看到的还是旧版本。

### 同步到手机

手机用 USB/adb 连上后：

```bat
run_translate.bat --dry-run          :: 先在本地预览
python sync_phone.py --dry-run       :: 看会推到手机哪些目录
python sync_phone.py                 :: 推送 TTML 到 /sdcard/music
python sync_phone.py --include-lrc   :: 连 .lrc 一起推
```

匹配规则：优先同相对路径；本地文件名唯一时才按 stem 找手机上的音频（AAC/ALAC 多份会都推）；找不到音频或本地同名多版本时跳过，绝不把 A 歌歌词推到 B 歌目录。

## 输出格式

```xml
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata"
    xmlns:lrc="https://github.com/Steve-Tech/enhanced-lrc">
  <body><div>
    <p begin="48.550" end="55.460" lrc:key="L5" ttm:agent="v1">
      <span begin="48.550" end="48.890">在</span>
      <span begin="48.890" end="49.170">我</span>
      ...
```

## 已知限制 / 后续可加

- **翻译覆盖 55 首**：36 首中文歌不译；4 首纯音乐/credits（原神）无歌词。`--prefer fill` 可用本地模型补，但实测 8B 直译腔偏重，不作为默认
- **QQ 音乐 QRC** 未接入：响应是自定义 DES 加密流（需要 `pyqdes`，C++ 扩展或移植 Lyricify 的 DESHelper），接入后覆盖率还能提升
- **AMLL 数据库** 已实现 `Amll` 类，但 3.5k 条索引对私人曲库命中率很低，默认不开
- 纯音乐 / 官方只提供整行的歌：拿不到逐字就跳过（保留原 LRC）
- 可选加：Enhanced LRC（逐字 `<mm:ss.xx>`）导出、本地 wav2vec2 强制对齐兜底
