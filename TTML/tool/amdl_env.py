#!/usr/bin/env python
"""amdl_env.py — 把 config.yaml 的 amdl 段输出成 start.bat 可用的 KEY=VALUE。

用法：
    python amdl_env.py "D:\\Music\\TTML\\tool\\config.yaml"

start.bat 用：
    for /f "usebackq tokens=1,* delims==" %%a in (`python amdl_env.py cfg`) do set "%%a=%%b"
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from musiclib import config as C  # noqa: E402


def main() -> int:
    args = [a for a in sys.argv[1:]]
    bat_path = None
    if "--bat" in args:
        i = args.index("--bat")
        if i + 1 < len(args):
            bat_path = Path(args[i + 1])
            del args[i:i + 2]
    cfg = C.load(args[0] if args else None)
    a = cfg.get("amdl") or {}
    pairs = [
        ("REPO", a.get("repo", "")),
        ("EMULATOR", a.get("emulator", "")),
        ("AVD_NAME", a.get("avd_name", "")),
        ("PORT_FRIDA", a.get("port_frida", 27042)),
        ("PORT_AGENT", a.get("port_agent", 10020)),
        ("AMDL_POST_PY", a.get("post_py", "")),
        ("AMDL_POST_SCRIPT", a.get("post_script", "")),
    ]
    rows = [(k, v) for k, v in pairs if str(v).strip()]
    if a.get("legacy_lyrics"):
        rows.append(("AMDL_LEGACY_LYRICS", "1"))
    if bat_path:
        # 给 start.bat 用：直接 call 这个文件，避免 for /f 的引号地狱
        lines = [f'set "{k}={v}"' for k, v in rows]
        bat_path.write_text("\r\n".join(lines) + "\r\n", encoding="mbcs", errors="replace")
        return 0
    try:
        sys.stdout.reconfigure(encoding="mbcs", errors="replace")
    except Exception:                                # noqa: BLE001
        pass
    for k, v in rows:
        print(f"{k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
