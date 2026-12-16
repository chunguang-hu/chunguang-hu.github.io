"""CI 辅助：丢弃「仅时间戳变化」的生成文件，只在语义变化时保留改动。

deploy-gh-pages.yml 在构建前重新运行 build_data / generate_cv，以保证后台在
data/overrides.json、data/site.json 里的修改真正生效。随后调用本脚本把工作区
里的生成结果与 HEAD 对比：

  * JSON 生成文件：忽略顶层 generated_at 后语义相同 → 还原（避免仅时间戳造成提交噪音）
  * CV PDF：忽略其中的日期时间后字节相同 → 还原
  * 其余（BibTeX、语义确有变化的 JSON / PDF）→ 保留，由工作流提交回仓库

只使用 Python 标准库，无第三方依赖。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

JSON_FILES = [
    "data/publications.json",
    "data/auto_news.json",
    "data/metrics.json",
    "data/profile.json",
    "data/timeline.json",
    "data/review_journals.json",
    "static/admin/candidates.json",
    "static/admin/review_journals.json",
]
PDF_FILES = ["static/downloads/cv.pdf"]
DATE_RE = re.compile(rb"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?")


def _git(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, check=check,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _head_bytes(path: str) -> bytes | None:
    r = _git("show", f"HEAD:{path}")
    return r.stdout if r.returncode == 0 else None


def _strip_volatile(obj):
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items() if k != "generated_at"}
    if isinstance(obj, list):
        return [_strip_volatile(x) for x in obj]
    return obj


def _same_json(path: str, head: bytes) -> bool:
    try:
        cur = json.loads((ROOT / path).read_text(encoding="utf-8"))
        old = json.loads(head.decode("utf-8"))
    except Exception:
        return False
    return _strip_volatile(cur) == _strip_volatile(old)


def _same_pdf(path: str, head: bytes) -> bool:
    cur = (ROOT / path).read_bytes()
    return DATE_RE.sub(b"<DATE>", cur) == DATE_RE.sub(b"<DATE>", head)


def main() -> int:
    reverted, kept = [], []
    for path in JSON_FILES:
        full = ROOT / path
        if not full.exists():
            continue
        head = _head_bytes(path)
        if head is not None and _same_json(path, head):
            _git("checkout", "--", path)
            reverted.append(path)
        else:
            kept.append(path)
    for path in PDF_FILES:
        full = ROOT / path
        if not full.exists():
            continue
        head = _head_bytes(path)
        if head is not None and _same_pdf(path, head):
            _git("checkout", "--", path)
            reverted.append(path)
        else:
            kept.append(path)
    print("[stage_generated] 语义未变、已还原:", reverted or "无")
    print("[stage_generated] 有实际变化、保留:", kept or "无")
    return 0


if __name__ == "__main__":
    sys.exit(main())
