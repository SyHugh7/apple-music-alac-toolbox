# Apple Music ALAC Toolbox

在 Windows 上用 **Android 模拟器 + Frida** 从 Apple Music Android 客户端获取无损音频（ALAC），
再配套一套多源歌词 / 封面 / 元数据工具链：

- 歌词：Apple Music、网易云、QQ、酷狗、AMLL → `.lrc` + `.ttml`（逐字 / 行级 / 翻译）
- 封面：iTunes、Apple Music、网易云、QQ、酷狗 → 内嵌 `covr/APIC/Picture`（可选 `cover.jpg`）
- 元数据：英文/罗马音 → 原语言原名（字段级勾选、重命名、回滚）
- 确认页：可独立进程拉起，支持工作区编辑、语法高亮、问题行标色、旧文件备份
- 格式检查：容器 / 标签 / 封面 MIME / 文件名合法性

> **免责声明**：本项目仅供个人学习、研究与**已购音乐的个人备份**使用。
> 破解/抓取受版权保护的内容可能违反 Apple 服务条款及当地法律；请自行承担风险，
> 不要分发下载的音频。项目不包含任何音频、token 或密钥。

许可证：**GPL-3.0**（见 `LICENSE`）。

---

## 目录结构

```
.
├─ apple-music-alac-downloader-main/     # Go 下载器 + Frida agent（AVD 方案）
│  ├─ main.go  song.go  agent.js         # 源码
│  ├─ start.bat                          # 一键：起 AVD → frida → 下载窗口
│  ├─ _avd-agent.py                      # 手动跑 agent 的 frida runner
│  ├─ AppleMusic-apk/                    # 自备：Apple Music 3.6.0-beta 的 3 个 split（不入库）
│  └─ platform-tools/                    # 自备：adb + frida-server（不入库）
├─ TTML/
│  └─ tool/                              # Python 工具链（tkinter + musiclib）
│     ├─ run_gui.bat / run_tool_cli.bat
│     ├─ confirm_gui.py  post_hook.py
│     ├─ gui/  musiclib/  lyrics_core.py
│     ├─ requirements.txt
│     └─ config.example.yaml
├─ LICENSE
└─ README.md
```

`config.yaml`（本地配置）、`media-user-token.txt`、`cache/`、`backups/`、`reports/`
均不入库。

---

## 一、环境要求

| 项 | 版本 / 说明 |
|---|---|
| Windows | 10 / 11（x64） |
| Python | 3.10+（含 tkinter；推荐 3.12） |
| Go | 1.17+（下载器） |
| Android SDK | `emulator` + `system-images;android-30;default;x86_64` |
| AVD | 名字 `AppleMusic`，**API 30 (Android 11)**，x86_64，AOSP(default) |
| Apple Music | **3.6.0-beta**，3 个 split（base + mdpi + x86_64） |
| frida | `frida-tools` 与模拟器内 `frida-server` 版本**必须一致** |
| ffmpeg | 可选，工具链写盘不需要；批量转码时用 |
| 磁盘 | 模拟器 ~8G、每张 ALAC 专辑 ~300–500MB |

---

## 二、构建过程

### 1. 克隆与目录

```bat
git clone https://github.com/<you>/apple-music-alac-toolbox.git D:\Music
cd /d D:\Music
```

> 工具默认把 `D:\Music` 当作工作根；换目录时改 `config.yaml` 里的路径。

### 2. Python 环境（工具链）

```bat
cd /d D:\Music\TTML\tool
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -U pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt`：

```
mutagen>=1.47
Pillow>=10
PyYAML>=6
```

验证：

```bat
.venv\Scripts\python.exe -c "import tkinter, mutagen, PIL, yaml; print('ok')"
```

工具链只依赖标准库 + 上面三个包；`tkinter` 是 Windows 官方 Python 自带的。

### 3. 配置 `config.yaml`

```bat
copy TTML\tool\config.example.yaml TTML\tool\config.yaml
notepad TTML\tool\config.yaml
```

至少改这几项：

```yaml
paths:
  python: D:\Music\TTML\tool\.venv\Scripts\python.exe   # 指向第 2 步的 venv
  ffmpeg: C:\ffmpeg\bin\ffmpeg.exe                       # 可选
  media_user_token: D:\Music\media-user-token.txt
amdl:
  repo: D:\Music\apple-music-alac-downloader-main
  emulator: C:\Android\Sdk\emulator\emulator.exe
  avd_name: AppleMusic
  post_py: D:\Music\TTML\tool\.venv\Scripts\python.exe
  post_script: D:\Music\TTML\tool\post_hook.py
```

`start.bat` 会优先读取 `config.yaml` 的 `amdl` 段（通过 `amdl_env.py` 生成临时 bat）；
没有配置时用脚本里的默认值。

### 4. 构建 Go 下载器

```bat
cd /d D:\Music\apple-music-alac-downloader-main
go mod download
go build -o main.exe .
```

`go.mod` 依赖 `github.com/abema/go-mp4`、`github.com/grafov/m3u8`。
`start.bat` 默认用 `go run .`（首次会编译），预构建 `main.exe` 可加快启动。

### 5. Android 模拟器（AVD 精确配置）

```bat
sdkmanager "platform-tools" "emulator" "system-images;android-30;default;x86_64"
avdmanager create avd -n AppleMusic -k "system-images;android-30;default;x86_64" -d pixel
```

在 Android Studio 的 **Device Manager → Edit → Additional settings** 按下面配置
（`Default boot = Cold` 对应 `start.bat` 里的 `-no-snapshot-load`）：

| 项 | 值 |
|---|---|
| Device | Medium Phone（1080×2400，420 dpi） |
| System image | **API 30 (Android 11) / Android Open Source / x86_64** |
| Default boot | **Cold** |
| Device skin | None |
| Camera Front / Rear | Emulated / VirtualScene |
| Network Speed / Latency | Full / None |
| Orientation | Portrait |
| Internal storage | **6 GB** |
| Expanded storage | Custom **512 MB** |
| CPU cores | **4** |
| Graphics acceleration | **Automatic** |
| RAM | **4 GB** |
| VM heap | **512 MB** |
| Preferred ABI | **Optimal** |

等价的 `%USERPROFILE%\.android\avd\AppleMusic.avd\config.ini` 关键项：

```ini
abi.type=x86_64
image.sysdir.1=system-images\android-30\default\x86_64\
hw.cpu.ncore=4
hw.ramSize=4096
vm.heapSize=512
hw.lcd.width=1080
hw.lcd.height=2400
hw.lcd.density=420
disk.dataPartition.size=6G
hw.keyboard=yes
```

启动并安装 Apple Music（**APK 需自备**，仓库不含二进制）：

```bat
emulator -avd AppleMusic -no-snapshot-load -no-boot-anim
adb wait-for-device
adb install-multiple AppleMusic-apk\base.apk ^
    AppleMusic-apk\split_config.mdpi.apk ^
    AppleMusic-apk\split_config.x86_64.apk
```

把 3 个 split 放进 `apple-music-alac-downloader-main\AppleMusic-apk\`
（base + `split_config.mdpi` + `split_config.x86_64`），版本必须是 **3.6.0-beta**。

> 仓库**不包含 APK**：Apple Music 客户端是 Apple 的版权软件，公开仓库分发有法律风险。
> 上游（[alacleaker/apple-music-alac-downloader](https://github.com/alacleaker/apple-music-alac-downloader)）
> README 指向的下载地址：
>
> - Apple Music **3.6.0-beta (4)** APK：
>   <https://www.apkmirror.com/apk/apple/apple-music/apple-music-3-6-0-beta-release/apple-music-3-6-0-beta-4-android-apk-download/>
> - 安装 split 包用的 SAI（Split APKs Installer）：
>   <https://f-droid.org/packages/com.aefyr.sai.fdroid/>
>
> 下载后把 base + `split_config.mdpi` + `split_config.x86_64` 三个文件放进本目录，
> 用 `adb install-multiple` 或 SAI 安装。

> **必须 API 30**。API 32 的 AOSP 镜像会在 Apple Music 主界面 `SIGILL` 闪退
> （`libmedia.so` CFI 失败），与 root 检测无关。

### 6. frida-server

1. 查看本机 frida 版本：`frida --version`
2. 从 frida releases 下载**同版本**的 `frida-server-<ver>-android-x86_64`
3. 放到 `apple-music-alac-downloader-main\platform-tools\frida-server`
4. `start.bat` 首次会自动 `adb push` 到 `/data/local/tmp/` 并启动

```bat
adb -e push platform-tools\frida-server /data/local/tmp/frida-server
adb -e shell chmod 755 /data/local/tmp/frida-server
adb -e shell "nohup /data/local/tmp/frida-server >/dev/null 2>&1 &"
adb -e forward tcp:27042 tcp:27042
```

> frida 必须走 `-H 127.0.0.1:27042`（remote 模式），不能用 `-U`。

### 7. media-user-token

1. 模拟器里登录 Apple Music（需要订阅）
2. 电脑浏览器打开 <https://music.apple.com> 并登录同一账号
3. DevTools → Application → Cookies → 复制 `media-user-token` 的值
4. 保存为 `D:\Music\media-user-token.txt`（单行，`0.` 开头）

token 是会话级，过期后重新复制即可；只影响歌词/元数据，不影响音频下载。

### 8. 运行

**下载（ALAC）**

```bat
cd /d D:\Music\apple-music-alac-downloader-main
start.bat
```

脚本依次：检测/启动 AVD → 等 boot → `adb root` → frida-server → 端口转发
→ 注入 `agent.js` → 打开下载窗口；粘贴 Apple Music 链接回车即可。
下载完成后 `post_hook.py` 会询问：

```
下载歌词？[Y/n]
元数据还原？[Y/n]
```

**工具 GUI**

```bat
cd /d D:\Music\TTML\tool
run_gui.bat
```

四页：歌词 / 封面 / 元数据 / 设置；扫描结果会自动留存，下次打开恢复。

**命令行**

```bat
run_tool_cli.bat lyrics --file "D:\Music\xxx\song.m4a"
run_tool_cli.bat cover  --file song.flac
run_tool_cli.bat meta   --file song.m4a --rename
run_tool_cli.bat check  --dir "D:\Music\lx.music"
run_tool_cli.bat post   --file song.m4a
```

**确认页单独拉起**

```bat
python confirm_gui.py --job job.json --out result.json
python confirm_gui.py --job job.json --no-gui --out result.json
```

---

## 三、功能说明

### 歌词

- 多源：Apple Music（TTML 原样）、网易云（YRC）、QQ（QRC 逐字）、酷狗（KRC）、AMLL
- 双输出：`.lrc` + `.ttml`，可分别选源
- 翻译：网易云 `tlyric` → QQ `trans` → Apple Music `x-translation` → 旧文件
- 质检：行数/字数/零时长/正文相似度/时长匹配；不通过不落盘
- 确认页：上方源列、中间选源/格式、下方左「原始文件」右「工作区」
  - 工作区可直接编辑并落盘
  - LRC/TTML 语法高亮；问题行整行标红/黄（只提示，不拦截）
  - 已有旧文件时在同一页选「不替换 / 覆盖 / 替换 + .bak」

### 封面

- 默认只处理无内嵌封面的歌
- 顶部显示现有内嵌封面（缩略图 + 尺寸/格式/体积）
- 候选卡可展开「更多信息」：尺寸/格式/体积/来源/分数/原图 URL
- 写入 `covr/APIC/Picture`；写后校验，失败回滚

### 元数据

- 字段级候选：标题/艺术家/专辑/日期/音轨/碟/封面
- 默认只勾「当前非原语言、候选是原语言」，只信最高分 ±0.05
- 可同步重命名音频与 `.lrc/.ttml`；`*.namerestore.json` + `renames.json` 可回滚

### 检查

```bat
run_tool_cli.bat check --dir "D:\Music\lx.music"
```

报告：文件名非法字符/保留名、容器可解析、标签缺失、封面声明 MIME 与真实图片头不一致。

---

## 四、常见问题

**Q: `start.bat` 找不到 adb / emulator？**
改 `start.bat` 顶部的 `EMULATOR`，或 `config.yaml` 的 `amdl.emulator`；`platform-tools/adb.exe` 要存在。

**Q: 下载后没有弹歌词确认页？**
检查 `config.yaml` 的 `amdl.post_py`/`post_script` 与 `paths.python` 是否指向 venv；
`set AMDL_LEGACY_LYRICS=1` 可回退到下载器内置歌词。

**Q: 控制台中文/`✓` 乱码或报错？**
代码已做 UTF-8 兜底；cmd 请用 `chcp 936`（start.bat 已设）。CLI 输出可用 `set PYTHONIOENCODING=utf-8`。

**Q: Apple Music 登录后闪退？**
换成 API 30 AOSP 镜像，删掉旧 AVD 重建。

**Q: 歌词/封面拿不到？**
`media-user-token.txt` 过期；重新复制。AM dev token 会自动抓取并缓存 20h。

**Q: 封面写入后播放器不显示？**
先跑 `check` 看 covr 头是否损坏；必要时用 `Fixmusic/fix_m4a_metadata.py` 修复。
工具写封面已做写前 `.bak` + 写后校验。

---

## 五、开发

- 核心：`TTML/tool/musiclib/`（config/http/am/search/lyrics/cover/meta/translate/conflict/job/actions/checkmeta）
- GUI：`TTML/tool/gui/`（app/pages/filters/scanstate）
- 旧单页界面：`TTML/tool/lyrics_gui.py`（`run_gui_legacy.bat`）
- 交接文档：`TTML/tool/HANDOFF.md`（不入库）

提交前建议：

```bat
cd /d D:\Music\TTML\tool
.venv\Scripts\python.exe -m compileall -q musiclib gui *.py
.venv\Scripts\python.exe -c "import gui.app, musiclib.cli, confirm_gui; print('ok')"
```

---

## 六、上游与致谢

- [alacleaker/apple-music-alac-downloader](https://github.com/alacleaker/apple-music-alac-downloader)：本仓库下载链的上游（Go + frida + AVD），APK 下载地址也来自它的 README
- [loveyoursupport/AppleMusic-Downloader](https://github.com/loveyoursupport/AppleMusic-Downloader)：另一套 Apple Music 下载实现（Python / pywidevine），接口与流程参考
- [Puyodead1](https://github.com/Puyodead1) / [ReiDoBregaBR](https://github.com/ReiDoBrega)：Python 版脚本的原始作者与界面设计

本仓库的 AVD/frida 集成、多源歌词/封面/元数据工具链、确认页与格式检查为本项目改动。

## 七、许可证

GPL-3.0，见 `LICENSE`。

再次提醒：**仅供个人备份已购音乐**，请勿分发下载内容。
