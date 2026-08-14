#!/usr/bin/env python3
"""Nạp cấu hình local từ ``.env`` rồi chạy practice bằng model thật.

Không cần cài ``python-dotenv`` và không dùng ``source``/``eval``. Các biến
môi trường đã export bên ngoài luôn được ưu tiên hơn giá trị trong file.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path


LAB_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = LAB_ROOT / ".env"
REQUIRED_ENV = ("ARENA_API_KEY", "ARENA_BASE_URL", "ARENA_MODEL")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_env_file(path: Path = DEFAULT_ENV_FILE) -> None:
    """Nạp một tập con an toàn của cú pháp dotenv, không thực thi shell."""
    if not path.is_file():
        raise ValueError(
            f"Không tìm thấy {path}. Hãy sao chép .env.example thành .env."
        )

    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValueError(f"{path}:{line_number}: thiếu dấu '='.")

        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not ENV_NAME.fullmatch(name):
            raise ValueError(f"{path}:{line_number}: tên biến không hợp lệ: {name!r}.")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(name, value)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--model" in args or any(arg.startswith("--model=") for arg in args):
        print(
            "run_real_preview.py luôn dùng --model real; hãy bỏ tham số --model.",
            file=sys.stderr,
        )
        return 2

    try:
        load_env_file()
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Lỗi cấu hình .env: {exc}", file=sys.stderr)
        return 2

    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        print(
            "Thiếu cấu hình trong .env: "
            + ", ".join(missing)
            + ". Hãy dán OpenAI API key vào ARENA_API_KEY.",
            file=sys.stderr,
        )
        return 2

    # Import sau khi nạp env để đường chạy thật nhìn thấy đủ cấu hình.
    from run_practice import main as run_practice_main

    return run_practice_main(["--model", "real", "--strict", *args])


if __name__ == "__main__":
    raise SystemExit(main())
