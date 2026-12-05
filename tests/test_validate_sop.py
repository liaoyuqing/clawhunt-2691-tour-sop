# -*- coding: utf-8 -*-
"""三条验收标准的边界与反向用例。

这里只断言校验器的判定结果，不复制文案内容：基线全绿、边界 20/100 通过、
19 条 / 101 码点 / 两条要点 / 价格数字分别把对应判据打红。
"""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import validate_sop as vs  # noqa: E402

DOC_FILES = ("recruit-visit-sop.md", "platform-value-talk.md", "faq.md")


def make_root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    for name in DOC_FILES:
        src = ROOT / "docs" / name
        (root / "docs" / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def result(report, code):
    return next(r for r in report["acs"] if r["ac"] == code)


def edit_doc(root: Path, name: str, transform):
    path = root / "docs" / name
    path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8")
    return root


def faq_cut(text: str, keep: int) -> str:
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
    assert done, "未找到可替换的要点"
    return "\n".join(out)


def test_baseline_all_green():
    report = vs.validate_root(ROOT)
    assert report["ok"] is True
    assert result(report, "AC1")["actual"] == "total=24, missing=0"
    assert "price_hits=0" in result(report, "AC2")["actual"]
    assert "digit_hits=0" in result(report, "AC2")["actual"]


def test_ac1_exactly_twenty_passes(tmp_path):
    root = edit_doc(make_root(tmp_path), "faq.md", lambda t: faq_cut(t, 20))
    report = vs.validate_root(root)
    assert result(report, "AC1")["ok"] is True
    assert "total=20" in result(report, "AC1")["actual"]


def test_ac1_nineteen_fails(tmp_path):
    root = edit_doc(make_root(tmp_path), "faq.md", lambda t: faq_cut(t, 19))
    report = vs.validate_root(root)
    assert report["ok"] is False
    assert result(report, "AC1")["ok"] is False
    assert any("19 < 20" in d for d in result(report, "AC1")["detail"])


def test_ac2_price_amount_fails(tmp_path):
    root = edit_doc(make_root(tmp_path), "faq.md",
                    lambda t: append_field(t, "Q01", "答复", "参考价 38 元/㎡。"))
    report = vs.validate_root(root)
    assert report["ok"] is False
    assert result(report, "AC2")["ok"] is False
    detail = " ".join(result(report, "AC2")["detail"])
    assert "ARABIC_AMOUNT" in detail or "UNIT_PRICE" in detail


def test_ac2_bare_number_fails(tmp_path):
    root = edit_doc(make_root(tmp_path), "faq.md",
                    lambda t: append_field(t, "Q01", "口径", "（底价 8000）"))
    report = vs.validate_root(root)
    assert report["ok"] is False
    assert result(report, "AC2")["ok"] is False
    assert any("阿拉伯数字" in d for d in result(report, "AC2")["detail"])


def test_ac3_100_codepoints_passes(tmp_path):
    root = edit_doc(make_root(tmp_path), "recruit-visit-sop.md",
                    lambda t: set_first_bullet(t, "## 点位 01", "甲" * 100))
    report = vs.validate_root(root)
    assert result(report, "AC3")["ok"] is True
    assert "max_codepoints=100" in result(report, "AC3")["actual"]


def test_ac3_101_codepoints_fails(tmp_path):
    root = edit_doc(make_root(tmp_path), "recruit-visit-sop.md",
                    lambda t: set_first_bullet(t, "## 点位 01", "甲" * 101))
    report = vs.validate_root(root)
    assert report["ok"] is False
    assert result(report, "AC3")["ok"] is False
    assert any("101 码点" in d for d in result(report, "AC3")["detail"])


def test_ac3_counts_codepoints_not_bytes(tmp_path):
    """一百个 ASCII 字符 = 一百码点，必须通过；按字节算会误判为超限。"""
    root = edit_doc(make_root(tmp_path), "recruit-visit-sop.md",
                    lambda t: set_first_bullet(t, "## 点位 01", "x" * 100))
    report = vs.validate_root(root)
    assert result(report, "AC3")["ok"] is True


def test_ac3_two_bullets_fails(tmp_path):
    def only_two(text):
        out, armed, seen = [], False, 0
        for line in text.split("\n"):
            if line.startswith("## 点位 06"):
                armed = True
            elif line.startswith("## "):
                armed = False
            if armed and line.startswith("- "):
                seen += 1
                if seen > 2:
                    continue
            out.append(line)
        return "\n".join(out)

    root = edit_doc(make_root(tmp_path), "recruit-visit-sop.md", only_two)
    report = vs.validate_root(root)
    assert report["ok"] is False
    assert any("要点数 2" in d for d in result(report, "AC3")["detail"])


def test_required_topic_gap_fails(tmp_path):
    """删掉停车问题：条数仍 >= 20，但话题集合断言必须红。"""
    def drop_parking(text):
        blocks = text.split("## Q")
        kept = [b for b in blocks if "停车" not in b.split("\n")[0]]
        return "## Q".join(kept)

    root = edit_doc(make_root(tmp_path), "faq.md", drop_parking)
    report = vs.validate_root(root)
    assert result(report, "AC1")["ok"] is False
    assert any("未覆盖必需话题: 停车" in d for d in result(report, "AC1")["detail"])


def test_missing_document_is_input_error():
    with pytest.raises(vs.DocError):
        vs.read_text(ROOT / "does-not-exist", "docs/faq.md")
