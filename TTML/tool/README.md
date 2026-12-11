# TTML/tool — 歌词 / 封面 / 元数据工具

完整的环境、构建与使用说明见根目录 **[README.md](../../README.md)**。

## 入口

| 文件 | 用途 |
|---|---|
| `run_gui.bat` | 新 GUI：歌词 / 封面 / 元数据 / 设置 |
| `run_tool_cli.bat` | CLI：`lyrics` / `cover` / `meta` / `post` / `check` / `fix-ttml` / `am-*` |
| `run_gui_legacy.bat` | 旧单页 GUI（`lyrics_gui.py`） |
| `confirm_gui.py` | 独立确认页（`--job job.json --out result.json`） |
| `post_hook.py` | 下载器 post hook（`start.bat` 调用） |

## 模块

- `musiclib/`：共享核心
  - `config` `http` `am` `search` `lyrics` `cover` `meta` `translate`
  - `conflict`（旧文件 `.bak` / 替换决策） `job`（确认页协议） `actions`
  - `checkmeta`（格式检查） `theme` `cli`
- `gui/`：`app` `pages` `filters`（筛选条） `scanstate`（扫描留存）
- `lyrics_core.py`：底层扫描 / 平台接口 / TTML 构建（新旧两套解析并存）

## 依赖与配置

```bat
pip install -r requirements.txt
copy config.example.yaml config.yaml   :: 改成本机路径；config.yaml 不入库
```

Python 依赖：`mutagen`、`Pillow`、`PyYAML`（`tkinter` 为官方 Python 自带）。
