#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工单 2691 文案验收校验器：把三条验收标准变成可比较等式 / 集合断言。

用法:
    python tools/validate_sop.py --root .
    python tools/validate_sop.py --root . --json docs/checks/validate-report.json

退出码: 0 三条全绿; 1 任一断言失败; 2 参数或文件错误。

判据（与交付正文「逐条 AC」一一对应）:
    AC1  len(faq) >= 20（并校验必需话题覆盖、问题不重复、答复与口径非空）
    AC2  价格类答复不命中金额正则，且全部文案语料中阿拉伯数字命中数为 0
    AC3  每个点位 3 <= 要点数 <= 5 且 max(len(bullet)) <= 100（Unicode 码点）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

SOP_DOC = "docs/recruit-visit-sop.md"
VALUE_DOC = "docs/platform-value-talk.md"
FAQ_DOC = "docs/faq.md"

POINT_HEADING = re.compile(r"^## 点位 *([0-9]{1,3}) *[·・] *(.+?) *$")
FAQ_HEADING = re.compile(r"^## Q([0-9]{1,3}) *[·・] *(.+?) *$")
FIELD_LINE = re.compile(r"^- *(归类|答复|口径) *[:：] *(.*)$")
BULLET_LINE = re.compile(r"^- +(.+?) *$")

# 金额正则：覆盖货币符号、阿拉伯数字金额、单价/按量计价、中文数字金额四类写法。
PRICE_RULES = [
    ("CNY_SYMBOL", re.compile(r"[¥￥][ \t]*[0-9]"), "货币符号后跟金额"),
    ("ARABIC_AMOUNT", re.compile(r"[0-9]+([.][0-9]+)?[ \t]*(元|圆|块|万元|万)"), "阿拉伯数字后跟货币单位"),
    ("UNIT_PRICE", re.compile(r"[0-9]+([.][0-9]+)?[ \t]*(/|每)[ \t]*(㎡|m²|m2|平方米|平米|平|月|天|小时|工位|人)"), "单价 / 按量计价"),
    ("CN_AMOUNT", re.compile(r"[零一二三四五六七八九十百千万两]+(元|万元|块钱)"), "中文数字金额"),
]
DIGIT = re.compile(r"[0-9]+")

REQUIRED_TOPICS = {
    "价格构成": ("构成",),
    "租期": ("租期", "会籍期限"),
    "押金": ("押金", "保证金"),
    "注册地址": ("注册地址", "注册"),
    "会议室": ("会议室",),
    "停车": ("停车", "车位"),
    "门禁": ("门禁",),
    "发票": ("发票",),
}

TAGS = ("价格", "商务", "空间", "服务", "合规")
MIN_FAQ = 20
MIN_PRICE_ITEMS = 3
MIN_BULLETS = 3
MAX_BULLETS = 5
MAX_BULLET_CODEPOINTS = 100
MIN_ANSWER_CHARS = 15

# 白名单：以下三类行在进入「文案语料」前被剥离，因为它们是结构编号或分类标签，
# 不是给客户看的文案。修改文档格式时必须同步维护本表与对应正则。
STRUCTURAL_WHITELIST = (
    ("POINT_HEADING", POINT_HEADING, "点位标题行的序号，如 ## 点位 01 · 入口"),
    ("FAQ_HEADING", FAQ_HEADING, "问题标题行的题号，如 ## Q01 · 报价构成"),
    ("FIELD_LINE", FIELD_LINE, "字段标签行，如 - 归类：价格 / - 答复：… / - 口径：…"),
)

# 文案语料内允许出现的例外片段及理由。当前为空，即对阿拉伯数字零容忍：
# 价格话术靠「按您的组合出报价单」承接，不靠数字；楼层、时长等一律用中文数字。
ALLOW_PROSE = ()


class DocError(Exception):
    """文档缺失或格式不符，属于校验器输入错误（退出码 2）。"""


def read_text(root: Path, rel: str) -> str:
    path = root / rel
    if not path.is_file():
        raise DocError("缺少文件: " + rel)
    text = path.read_text(encoding="utf-8")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_points(text: str, rel: str):
    points = []
    cur = None
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip()
        m = POINT_HEADING.match(line)
        if m:
            cur = {"id": m.group(1), "name": m.group(2), "bullets": [], "line": lineno}
            points.append(cur)
            continue
        if line.startswith("## "):
            cur = None
            continue
        if cur is None or not line.strip():
            continue
        if line.startswith("#"):
            continue
        b = BULLET_LINE.match(line)
        if b is None or FIELD_LINE.match(line):
            raise DocError(rel + ":" + str(lineno) + " 点位下只允许「- 」开头的要点: " + line[:50])
        cur["bullets"].append(b.group(1).strip())
    if not points:
        raise DocError(rel + " 未解析到任何点位，标题格式应为「## 点位 01 · 名称」")
    return points


def parse_faq(text: str, rel: str):
    items = []
    cur = None
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip()
        m = FAQ_HEADING.match(line)
        if m:
            cur = {"id": "Q" + m.group(1).zfill(2), "question": m.group(2), "tag": "",
                   "answer": "", "scope": "", "line": lineno}
            items.append(cur)
            continue
        if line.startswith("## "):
            cur = None
            continue
        if cur is None or not line.strip():
            continue
        f = FIELD_LINE.match(line)
        if f is None:
            raise DocError(rel + ":" + str(lineno) + " 问题下只允许「- 归类/答复/口径」字段: " + line[:50])
        key, val = f.group(1), f.group(2).strip()
        if key == "归类":
            cur["tag"] = val
        elif key == "答复":
            cur["answer"] = val
        else:
            cur["scope"] = val
    if not items:
        raise DocError(rel + " 未解析到任何问题，标题格式应为「## Q01 · 问句」")
    return items


def parse_value(text: str):
    paras = []
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        paras.append((lineno, line))
    return paras


def prose_corpus(points, faq, value_paras):
    """返回 (位置, 文本) 列表：所有会直接呈现给客户的句子。"""
    entries = []
    for p in points:
        for i, b in enumerate(p["bullets"], 1):
            entries.append(("点位 " + p["id"] + " 要点" + str(i), b))
    for q in faq:
        entries.append((q["id"] + " 答复", q["answer"]))
        if q["scope"]:
            entries.append((q["id"] + " 口径", q["scope"]))
    for lineno, para in value_paras:
        entries.append(("价值话术第" + str(lineno) + "行", para))
    return entries


def check_ac1(faq):
    problems = []
    if len(faq) < MIN_FAQ:
        problems.append("问题条数 " + str(len(faq)) + " < " + str(MIN_FAQ))
    seen = {}
    for q in faq:
        key = q["question"].strip()
        if key in seen:
            problems.append(q["id"] + " 与 " + seen[key] + " 问题重复: " + key)
        seen[key] = q["id"]
        if q["tag"] not in TAGS:
            problems.append(q["id"] + " 归类非法: " + repr(q["tag"]))
        if len(q["answer"].strip()) < MIN_ANSWER_CHARS:
            problems.append(q["id"] + " 答复过短（" + str(len(q["answer"].strip())) + " 字）")
        if not q["scope"].strip():
            problems.append(q["id"] + " 缺少口径字段")
    covered = {}
    for topic, kws in REQUIRED_TOPICS.items():
        hit = [q["id"] for q in faq if any(k in (q["question"] + q["answer"]) for k in kws)]
        covered[topic] = hit
        if not hit:
            problems.append("未覆盖必需话题: " + topic)
    ok = not problems
    detail = [
        "问题条数=" + str(len(faq)),
        "必需话题覆盖=" + str(sum(1 for v in covered.values() if v)) + "/" + str(len(REQUIRED_TOPICS)),
        "话题映射=" + json.dumps(covered, ensure_ascii=False, sort_keys=True),
        "归类分布=" + json.dumps({t: sum(1 for q in faq if q["tag"] == t) for t in TAGS}, ensure_ascii=False),
    ] + problems
    return {"ac": "AC1", "name": "常见问题不少于 20 个", "ok": ok,
            "expected": "total >= " + str(MIN_FAQ) + " 且 8 类话题全覆盖",
            "actual": "total=" + str(len(faq)) + ", missing=" + str(sum(1 for v in covered.values() if not v)),
            "detail": detail}


def check_ac2(faq, corpus):
    price_items = [q for q in faq if q["tag"] == "价格"]
    hits = []
    for q in price_items:
        for field, label in (("answer", "答复"), ("scope", "口径")):
            text = q[field]
            for name, rx, desc in PRICE_RULES:
                for m in rx.finditer(text):
                    hits.append(q["id"] + " " + label + " 命中 " + name + ": " + repr(m.group(0)) + "（" + desc + "）")
    digits = []
    for where, text in corpus:
        for m in DIGIT.finditer(text):
            digits.append(where + " 出现阿拉伯数字 " + repr(m.group(0)))
    problems = []
    if len(price_items) < MIN_PRICE_ITEMS:
        problems.append("价格类问题仅 " + str(len(price_items)) + " 条，少于 " + str(MIN_PRICE_ITEMS) + " 条，AC2 会空跑通过")
    problems.extend(hits)
    problems.extend(digits)
    ok = not problems
    detail = [
        "价格类问题数=" + str(len(price_items)) + "（" + ",".join(q["id"] for q in price_items) + "）",
        "价格类金额命中=" + str(len(hits)),
        "全量语料句数=" + str(len(corpus)) + ", 阿拉伯数字命中=" + str(len(digits)),
        "金额正则=" + ", ".join(name for name, _, _ in PRICE_RULES),
] + problems
    return {"ac": "AC2", "name": "价格类问题只写口径，全文无具体价格", "ok": ok,
            "expected": "price_hits == 0 且 digit_hits == 0",
            "actual": "price_hits=" + str(len(hits)) + ", digit_hits=" + str(len(digits)),
            "detail": detail}


def check_ac3(points):
    problems = []
    rows = []
    for p in points:
        n = len(p["bullets"])
        lens = [len(b) for b in p["bullets"]]
        longest = max(lens) if lens else 0
        rows.append((p["id"], p["name"], n, longest))
        if not (MIN_BULLETS <= n <= MAX_BULLETS):
            problems.append("点位 " + p["id"] + " 要点数 " + str(n) + " 不在 " + str(MIN_BULLETS) + ".." + str(MAX_BULLETS) + " 区间")
        for i, b in enumerate(p["bullets"], 1):
            if len(b) > MAX_BULLET_CODEPOINTS:
                problems.append("点位 " + p["id"] + " 要点" + str(i) + " 长 " + str(len(b)) + " 码点 > " + str(MAX_BULLET_CODEPOINTS))
    ok = not problems
    detail = ["点位" + r[0] + " 「" + r[1] + "」要点=" + str(r[2]) + ", 最长=" + str(r[3]) + "码点" for r in rows]
    detail += ["单条要点最长=" + str(max((r[3] for r in rows), default=0)) + " 码点（上限 " + str(MAX_BULLET_CODEPOINTS) + "，等于上限通过）"]
    detail += problems
    return {"ac": "AC3", "name": "每个点位讲解要点不超过 100 字", "ok": ok,
            "expected": "每条 <= " + str(MAX_BULLET_CODEPOINTS) + " 码点 且 每个点位 " + str(MIN_BULLETS) + ".." + str(MAX_BULLETS) + " 条",
            "actual": "点位=" + str(len(points)) + ", max_codepoints=" + str(max((r[3] for r in rows), default=0)),
            "detail": detail}


def validate_root(root: Path):
    points = parse_points(read_text(root, SOP_DOC), SOP_DOC)
    faq = parse_faq(read_text(root, FAQ_DOC), FAQ_DOC)
    value_paras = parse_value(read_text(root, VALUE_DOC))
    corpus = prose_corpus(points, faq, value_paras)
    results = [check_ac1(faq), check_ac2(faq, corpus), check_ac3(points)]
    return {"root": str(root.resolve()), "ok": all(r["ok"] for r in results), "acs": results}


def display_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s: str, n: int) -> str:
    return s + " " * max(0, n - display_width(s))


SHORT_LABEL = {
    "AC1": "AC1 常见问题 >= 20 条",
    "AC2": "AC2 价格类只写口径 / 无金额",
    "AC3": "AC3 每条要点 <= 100 字",
}


def render(report, verbose=False) -> str:
    rows = [(SHORT_LABEL.get(r["ac"], r["ac"]), r["expected"], r["actual"], r["ok"]) for r in report["acs"]]
    w0 = max([display_width(x[0]) for x in rows] + [display_width("判据")]) + 4
    w1 = max([display_width(x[1]) for x in rows] + [display_width("期望判据")]) + 4
    w2 = max([display_width(x[2]) for x in rows] + [display_width("实测值")]) + 4
    lines = ["验收判据校验  root=" + report["root"], ""]
    lines.append(pad("判据", w0) + pad("期望判据", w1) + pad("实测值", w2) + "结论")
    lines.append("-" * (w0 + w1 + w2 + 6))
    for label, expected, actual, ok in rows:
        lines.append(pad(label, w0) + pad(expected, w1) + pad(actual, w2) + ("PASS" if ok else "FAIL"))
    lines.append("-" * (w0 + w1 + w2 + 6))
    for r in report["acs"]:
        for d in r["detail"]:
            lines.append("  " + r["ac"] + " | " + d)
    lines.append("")
    lines.append("总结论: " + ("PASS（三条断言全部成立）" if report["ok"] else "FAIL（见上方失败明细）"))
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="工单 2691 文案验收校验器")
    parser.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    parser.add_argument("--json", dest="json_path", default="", help="把机读结果写入指定文件")
    parser.add_argument("--quiet", action="store_true", help="只输出总结论")
    parser.add_argument("--verbose", action="store_true", help="保留参数位，输出更多说明")
    args = parser.parse_args(argv)
    try:
        report = validate_root(Path(args.root))
    except DocError as exc:
        sys.stderr.write("输入错误: " + str(exc) + "\n")
        return 2
    if args.json_path:
        out = Path(args.json_path)
        if not out.is_absolute():
            out = Path(args.root) / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.quiet:
        sys.stdout.write(("PASS" if report["ok"] else "FAIL") + "\n")
    else:
        sys.stdout.write(render(report, args.verbose) + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
