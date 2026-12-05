#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反向对照：故意破坏文案，证明三条断言会红。

每条样例把 docs/ 复制到临时目录，只改一处，再以子进程跑 tools/validate_sop.py，
比对退出码与逐条 AC 结果。任何一条没有按预期变红（或按预期变绿），本脚本退出 1。

用法: python tools/run_negative_controls.py
记录: docs/checks/negative-controls.log
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "tools" / "validate_sop.py"
DOC_FILES = ("recruit-visit-sop.md", "platform-value-talk.md", "faq.md")

sys.path.insert(0, str(ROOT / "tools"))
from validate_sop import display_width, pad  # noqa: E402


def prepare(tmp: Path) -> Path:
    root = tmp / "repo"
    (root / "docs").mkdir(parents=True)
    for name in DOC_FILES:
        shutil.copy2(ROOT / "docs" / name, root / "docs" / name)
    return root


def rewrite(root: Path, name: str, transform) -> None:
    path = root / "docs" / name
    path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8")


def cut_faq(text: str, keep: int) -> str:
    out, seen = [], 0
    for line in text.split("\n"):
        if line.startswith("## Q"):
            seen += 1
        if seen > keep:
            break
        out.append(line)
    return "\n".join(out)


def append_field(text: str, qid: str, field: str, extra: str) -> str:
    out, inside = [], False
    for line in text.split("\n"):
        if line.startswith("## "):
            inside = line.startswith("## " + qid + " ")
        if inside and line.startswith("- " + field + "："):
            line = line + extra
        out.append(line)
    return "\n".join(out)


def set_first_bullet(text: str, heading: str, bullet: str) -> str:
    out, armed, done = [], False, False
    for line in text.split("\n"):
        if line.startswith(heading):
            armed = True
        elif line.startswith("## "):
            armed = False
        if armed and not done and line.startswith("- "):
            line = "- " + bullet
            done = True
        out.append(line)
    return "\n".join(out)


def only_two_bullets(text: str, heading: str) -> str:
    out, armed, seen = [], False, 0
    for line in text.split("\n"):
        if line.startswith(heading):
            armed = True
        elif line.startswith("## "):
            armed = False
        if armed and line.startswith("- "):
            seen += 1
            if seen > 2:
                continue
        out.append(line)
    return "\n".join(out)


def case_cut_19(root: Path) -> None:
    rewrite(root, "faq.md", lambda t: cut_faq(t, 19))


def case_price_number(root: Path) -> None:
    rewrite(root, "faq.md", lambda t: append_field(t, "Q01", "答复", "参考价 38 元/㎡。"))


def case_bare_number(root: Path) -> None:
    rewrite(root, "faq.md", lambda t: append_field(t, "Q01", "口径", "（底价 8000）"))


def case_101(root: Path) -> None:
    rewrite(root, "recruit-visit-sop.md", lambda t: set_first_bullet(t, "## 点位 01", "甲" * 101))


def case_two_bullets(root: Path) -> None:
    rewrite(root, "recruit-visit-sop.md", lambda t: only_two_bullets(t, "## 点位 06"))


def case_100(root: Path) -> None:
    rewrite(root, "recruit-visit-sop.md", lambda t: set_first_bullet(t, "## 点位 01", "甲" * 100))


CASES = (
    ("N1", "FAQ 减到 19 条", case_cut_19, {"AC1": False}, 1),
    ("N2", "价格答复塞入「38 元/㎡」", case_price_number, {"AC2": False}, 1),
    ("N3", "价格口径塞入裸数字 8000", case_bare_number, {"AC2": False}, 1),
    ("N4", "某条要点写到 101 码点", case_101, {"AC3": False}, 1),
    ("N5", "某点位只剩 2 条要点", case_two_bullets, {"AC3": False}, 1),
    ("B1", "边界：某条要点恰好 100 码点", case_100, {"AC1": True, "AC2": True, "AC3": True}, 0),
)


def run_case(root: Path):
    report_path = root / "report.json"
    proc = subprocess.run(
        [sys.executable, str(VALIDATOR), "--root", str(root), "--json", str(report_path), "--quiet"],
        capture_output=True, text=True, encoding="utf-8",
    )
    data = json.loads(report_path.read_text(encoding="utf-8"))
    status = {r["ac"]: r["ok"] for r in data["acs"]}
    return proc.returncode, status, data


def first_problem(data, ac: str) -> str:
    for r in data["acs"]:
        if r["ac"] == ac:
            detail = r["detail"]
            if ac == "AC2":
                # 金额正则命中比裸数字更贴近 AC2 的语义，优先展示。
                for d in reversed(detail):
                    if "命中 " in d and any(tag in d for tag in ("ARABIC_AMOUNT", "UNIT_PRICE", "CNY_SYMBOL", "CN_AMOUNT")):
                        return d
            # 其余失败项固定追加在 detail 末尾：摘要、逐点位明细、问题清单。
            return detail[-1] if detail else ""
    return ""


def main() -> int:
    print("反向对照：改坏一处文案，看断言是否变红")
    print("校验器: " + str(VALIDATOR))
    print("命令: python tools/run_negative_controls.py")
    print("")
    print(pad("序号", 8) + pad("对照含义", 36) + pad("期望", 10) + pad("实测（AC1/AC2/AC3）", 30) + pad("退出码", 8) + "判定")
    print("-" * 108)
    bad = 0
    for cid, title, apply_case, expect, expect_exit in CASES:
        with tempfile.TemporaryDirectory(prefix="sop-mutant-") as tmp:
            root = prepare(Path(tmp))
            apply_case(root)
            code, status, data = run_case(root)
            ok = (code == expect_exit) and all(status[ac] == want for ac, want in expect.items())
            if not ok:
                bad += 1
            got = " ".join(ac + "=" + ("PASS" if status[ac] else "FAIL") for ac in ("AC1", "AC2", "AC3"))
            print(pad(cid, 8) + pad(title, 36) + pad("exit=" + str(expect_exit), 10) + pad(got, 30) + pad("exit=" + str(code), 8) + ("OK" if ok else "MISMATCH"))
            if not ok:
                print("     实际: " + got + ", exit=" + str(code))
            else:
                for ac, want in expect.items():
                    if want is False:
                        print("     " + ac + " 红在: " + first_problem(data, ac))
    print("-" * 108)
    print("对照结论: " + ("全部按预期（五条变红、一条边界保持全绿）" if bad == 0 else str(bad) + " 条不符合预期"))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
