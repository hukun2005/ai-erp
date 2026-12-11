"""保证后端始终兼容 Python 3.8（Windows 7 兼容运行环境）。

为什么需要这个测试：主版本在 Python 3.11+ 上运行，新语法很容易在评审中漏过，
一旦混入 3.9+ 写法，Windows 7 兼容版会在启动阶段直接 ImportError。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def test_backend_has_no_python_39_only_syntax():
    """静态扫描 app 与 tests，不允许出现 Python 3.8 无法解析/求值的写法。"""
    result = subprocess.run(
        [sys.executable, str(BACKEND_DIR / "scripts" / "check_py38_compat.py")],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, f"发现 Python 3.8 不兼容写法：\n{result.stdout}\n{result.stderr}"
