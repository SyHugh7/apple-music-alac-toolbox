# Apple Music ALAC Downloader（Android Studio AVD 版）

用 Frida 从 Apple Music Android 客户端里借出 FairPlay 解密能力，
把 Apple Music 的无损音频（ALAC）抓成本地 `.m4a`。

原作者：Sorrow / alacleaker。本机已改造成 **Android Studio 模拟器（AVD）** 方案，
**不再依赖 MuMu**。

---

## 一、一键启动

双击本目录下的 `start.bat`（或 `D:\Music\start.bat.lnk`）。

脚本会自动完成：

| 步骤 | 内容 |
|---|---|
| 1 | 检测模拟器；没开就启动 AVD `AppleMusic` |
| 2 | 等 Android 启动完成（轮询 `sys.boot_completed`） |
| 3 | `adb root` |
| 4 | 部署 + **后台启动 frida-server**（首次会自动推送 106MB） |
| 5 | 端口转发 `27042`（frida）与 `10020`（解密服务） |
| 6 | 新窗口注入 `agent.js` |
| 7 | 打开下载窗口 —— 粘贴链接回车即可，可连续粘贴 |

---

## 二、环境要求

| 项 | 要求 |
|---|---|
| Android SDK | `emulator` + 系统镜像 `system-images;android-30;default;x86_64` |
| AVD | 名字 **`AppleMusic`**，**API 30 (Android 11)**，x86_64，AOSP(default) 镜像 |
| Apple Music | **必须 3.6.0-beta**，用 `adb install-multiple` 装 3 个 split（base + mdpi + x86_64） |
| 模拟器内 | `/data/local/tmp/frida-server`（**x86_64**，版本须与 frida-tools 一致） |
| 宿主 | Go（跑 `go run .`）、Python + frida-tools、platform-tools(adb) |

AVD 建议配置：RAM 4G、CPU 4 核、dataPartition 4G、Graphics 先 `auto`。

---

## 三、四个坑（都踩过，换机器时别再重犯）

**1. 必须用 API 30，不要用 API 32（Android 12L）**

API 32 的 AOSP 镜像里 `/system/lib64/libmedia.so` 的 CFI 检查会失败，
表现为 Apple Music **登录后一进主界面就闪退**：

```
Fatal signal 4 (SIGILL), code 2 (ILL_ILLOPN)
  /system/lib64/libmedia.so  (IResourceManagerService::fromBinder) (.cfi)
  /system/libstagefright.so  (MediaCodec::init)
```

**这跟 root 检测完全无关** —— `SIGILL` 是 native 非法指令（CFI 失败插入的 `ud2`），
不是权限提示。换 API 30 即可解决。

**2. frida 必须用 `-H 127.0.0.1:27042`，不能用 `-U`**

AVD 自带的 toybox `su` 不支持 `-c` 参数（`su: invalid uid/gid '-c'`），
于是 frida 探测"设备是否 root"失败，报：

```
NotSupportedError: need Gadget to attach on jailed Android
```

用 remote 模式直连 frida-server 即可绕开客户端这层探测（`access` 会变成 `full`）。

**3. frida-server 必须用 `nohup ... &` 启动**

否则承载它的 `adb shell` 会话一断，进程就被回收，表现为反复
`frida.TransportError: connection closed`、设备上 PID 不断变。
正常启动后它的 **PPID 应该是 1**。

**4. 不要 `taskkill /f /im adb.exe`**

会连带杀死依赖 adb shell 的 frida-server（同上）。

---

## 四、输出

```
D:\Music\Apple Music ALAC\ALAC\
├─ <歌手> - <专辑>\        ← 专辑
│  ├─ cover.jpg
│  ├─ 01. 歌名.m4a
│  └─ 01. 歌名.lrc
└─ <歌手> - <歌名>\        ← 单曲
   ├─ cover.jpg
   └─ 歌名.m4a
```

抓下来的 `.m4a` 是**真 ALAC 无损**（文件内含 `alac` box，不含 `mp4a`）。

---

## 五、歌词（media-user-token）

歌词接口需要 `media-user-token.txt`（放在本文件同级目录，程序按当前工作目录读取）。

它是**会话级凭证**，登出或长期不用会失效，一般能撑几个月。
失效时控制台提示 `Lyrics unavailable.` —— **只影响歌词，不影响音频下载**。

获取方法：

1. 浏览器登录 `https://music.apple.com`（要有 Apple Music 订阅的账号）
2. 按 **F12** → **Application** 标签（Firefox 叫 Storage）
3. 左侧 **Storage → Cookies → `https://music.apple.com`**
4. 过滤框输入 `media-user-token`，双击它的 **Value** 全选复制
5. 粘进 `media-user-token.txt`，只留那一串（以 `0.` 开头），不要引号/空格/换行

---

## 六、手动操作（脚本之外的等价步骤）

```bat
:: 启动模拟器
D:\AndroidStudio\SDK\emulator\emulator.exe -avd AppleMusic -no-snapshot-load

:: root + frida-server
adb root
adb push platform-tools\frida-server /data/local/tmp/frida-server
adb shell chmod 755 /data/local/tmp/frida-server
adb shell "nohup /data/local/tmp/frida-server >/dev/null 2>&1 &"

:: 转发
adb forward tcp:27042 tcp:27042
adb forward tcp:10020 tcp:10020

:: 注入 agent（注意 -H）
frida -H 127.0.0.1:27042 -l agent.js -f com.apple.android.music

:: 下载
go run . https://music.apple.com/cn/song/xxxxx/1604734429
```

---

仅供个人备份使用，请遵守 Apple Music 的服务条款。