"""Resolve the configured interpreter without CMD code-page/path parsing."""

import json
import os
import platform
import struct
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def required_version(base=BASE):
    manifest = Path(base) / "libs/manifest.json"
    if manifest.is_file():
        value = json.loads(manifest.read_text(encoding="utf-8"))["target"]["python_version"]
        return tuple(int(part) for part in value.split("."))
    return (3, 11)


def selected_interpreter(base=BASE):
    base = Path(base)
    portable = base / "runtime/python311/python.exe"
    if portable.is_file():
        return portable.resolve()
    selection = base / "runtime/python311.path"
    return Path(selection.read_text(encoding="utf-8").strip()).resolve() if selection.is_file() else None


def main():
    target = required_version()
    if sys.version_info[:2] == target and struct.calcsize("P") == 8 and platform.python_implementation() == "CPython":
        sys.path.insert(0, str(BASE))
        if "--cli" in sys.argv:
            sys.argv.remove("--cli")
            from src.chat_cli import main as run_agent
            return run_agent()
        from web_server import main as run_web
        return run_web()
    selected = selected_interpreter()
    if selected and selected.is_file() and selected != Path(sys.executable).resolve():
        os.execv(str(selected), [str(selected), "-B", "-X", "utf8", "-I", "-S", str(Path(__file__).resolve())] + sys.argv[1:])
    print("需要 CPython {}.{} x64；请先在联网准备机运行 bootstrap_python.py，或使用匹配版本的解释器。".format(*target), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
