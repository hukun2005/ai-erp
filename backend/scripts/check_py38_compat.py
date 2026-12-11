"""Python 3.8 / Windows 7 兼容性静态检查。

用途：CI 与本地在提交前就能发现「现代 Python 语法/标准库」悄悄混进后端，
避免后续功能开发只在 Python 3.11+ 上验证、上线后 Windows 7 兼容版起不来。

检查三类问题：
1. 语法超出 Python 3.8（ast.parse 以 feature_version=(3, 8) 解析）；
2. 运行期会被求值的注解使用了 PEP 604/585 写法：没有 future import 的模块，
   所有函数/变量注解都会在 def 时求值；有 future import 时，Pydantic / FastAPI /
   SQLAlchemy 仍会在运行期求值这些模块的注解；
3. 使用 Python 3.9+ 才有的标准库 API。

用法：
    python scripts/check_py38_compat.py            # 检查整个 backend
    python scripts/check_py38_compat.py --verbose
"""
from __future__ import annotations

import argparse
import ast
import pathlib
import sys

BACKEND_DIR = pathlib.Path(__file__).resolve().parent.parent

# 这些模块的注解会在运行期被 Pydantic / FastAPI / SQLAlchemy 求值，
# 因此即使有 from __future__ import annotations 也不能用 3.9+ 写法。
RUNTIME_INTROSPECTED = {"models.py", "schemas.py", "deps.py", "security.py"}

NEW_STDLIB_APIS = {
    "removeprefix": "str.removeprefix 需要 Python 3.9+",
    "removesuffix": "str.removesuffix 需要 Python 3.9+",
    "zoneinfo": "zoneinfo 需要 Python 3.9+",
    "graphlib": "graphlib 需要 Python 3.9+",
    "tomllib": "tomllib 需要 Python 3.11+",
    "pairwise": "itertools.pairwise 需要 Python 3.10+",
}

BUILTIN_GENERICS = {"list", "dict", "tuple", "set", "frozenset", "type"}


def iter_annotations(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
                if arg.annotation is not None:
                    yield arg.annotation
            if args.vararg is not None and args.vararg.annotation is not None:
                yield args.vararg.annotation
            if args.kwarg is not None and args.kwarg.annotation is not None:
                yield args.kwarg.annotation
            if node.returns is not None:
                yield node.returns
        elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
            yield node.annotation


def uses_new_typing(expr: ast.AST) -> bool:
    for sub in ast.walk(expr):
        if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
            return True
        if (
            isinstance(sub, ast.Subscript)
            and isinstance(sub.value, ast.Name)
            and sub.value.id in BUILTIN_GENERICS
        ):
            return True
    return False


def is_introspected(path: pathlib.Path) -> bool:
    if path.name in RUNTIME_INTROSPECTED:
        return True
    return "routers" in path.parts


def has_future_annotations(tree: ast.AST) -> bool:
    """模块是否通过 future import 把注解延迟成字符串。"""
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            if any(alias.name == "annotations" for alias in node.names):
                return True
    return False


def check_file(path: pathlib.Path) -> list[str]:
    problems: list[str] = []
    source = path.read_text(encoding="utf-8")
    rel = path.relative_to(BACKEND_DIR)

    try:
        ast.parse(source, filename=str(path), feature_version=(3, 8))
    except SyntaxError as exc:
        problems.append(f"{rel}:{exc.lineno}: 语法超出 Python 3.8 支持范围：{exc.msg}")
        return problems

    tree = ast.parse(source, filename=str(path))

    # 没有 future import 时，函数和变量注解在 def 阶段就会被求值；list[str]
    # / X | None 在 3.8 会直接 TypeError。有 future import 时只需检查会被框架
    # 再次求值的模块。
    if not has_future_annotations(tree) or is_introspected(path):
        for annotation in iter_annotations(tree):
            if uses_new_typing(annotation):
                problems.append(
                    f"{rel}:{annotation.lineno}: 运行期注解不能使用 PEP 604/585 写法（改用 typing.Optional/List/Dict）："
                    f"{ast.get_source_segment(source, annotation) or '<annotation>'}"
                )

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in NEW_STDLIB_APIS:
            problems.append(f"{rel}:{node.lineno}: {NEW_STDLIB_APIS[node.attr]}（属性 {node.attr}）")
        elif isinstance(node, ast.Name) and node.id in NEW_STDLIB_APIS and isinstance(node.ctx, ast.Load):
            problems.append(f"{rel}:{node.lineno}: {NEW_STDLIB_APIS[node.id]}（名字 {node.id}）")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in NEW_STDLIB_APIS:
                    problems.append(f"{rel}:{node.lineno}: {NEW_STDLIB_APIS[root]}（import {alias.name}）")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in NEW_STDLIB_APIS:
                problems.append(f"{rel}:{node.lineno}: {NEW_STDLIB_APIS[root]}（from {node.module} import ...）")

    return problems


EXCLUDED_DIRS = {".venv", ".venv-win7", "dist", "build", "__pycache__", ".pytest_cache"}


def scan(paths: list[pathlib.Path]) -> list[str]:
    problems: list[str] = []
    for base in paths:
        candidates = [base] if base.is_file() else [
            path
            for path in sorted(base.rglob("*.py"))
            if not EXCLUDED_DIRS.intersection(path.relative_to(base).parts)
        ]
        for path in candidates:
            problems.extend(check_file(path))
    return problems


def main() -> int:
    # Windows 控制台/CI 默认可能是 cp1252，中文输出会直接抛 UnicodeEncodeError，
    # 让"检查通过"反而变成构建失败。统一按 UTF-8 输出，无法编码的字符替换掉。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="检查后端是否仍兼容 Python 3.8 / Windows 7")
    parser.add_argument("paths", nargs="*", help="要检查的文件或目录，默认整个 backend")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    targets = (
        [pathlib.Path(p).resolve() for p in args.paths]
        if args.paths
        else [BACKEND_DIR]
    )
    problems = scan(targets)

    if problems:
        print(f"发现 {len(problems)} 处 Python 3.8 不兼容写法：")
        for item in problems:
            print(f"  - {item}")
        return 1

    if args.verbose:
        total = sum(len(list(path.rglob("*.py"))) for path in targets)
        print(f"通过：{total} 个文件未发现 Python 3.8 不兼容写法")
    return 0


if __name__ == "__main__":
    sys.exit(main())
