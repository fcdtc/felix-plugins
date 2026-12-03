#!/usr/bin/env python3
"""Compatibility entry point: ui updates are managed by the felix-skills plugin."""

from __future__ import annotations

import sys

MESSAGE = "ui 随 felix-skills 插件更新；独立更新器已停用，请按仓库 README 更新插件。"


def utf8_output() -> None:
    """Keep compatibility with the image helper's output-encoding tests."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def main() -> int:
    utf8_output()
    print(MESSAGE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
