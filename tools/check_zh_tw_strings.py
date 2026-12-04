#!/usr/bin/env python3
"""zh-rTW string quality gate.

Compares values/strings.xml with values-zh-rTW/strings.xml and checks for:

  * missing keys   -- translatable base keys without a zh-rTW translation
  * extra keys     -- zh-rTW keys that do not exist in the base strings
  * placeholders   -- format specifiers (%s, %1$d, %2$.0f ...) that differ
  * empty strings  -- base text is non-empty but the translation is blank
  * simplified     -- simplified-only Chinese characters left in zh-rTW text

Existing violations are recorded in a baseline file (one ID per line).  The
check only fails on violations that are NOT in the baseline, so the tree can
start green while any newly introduced problem turns the check red.  Baseline
IDs are stable: ``missing:<key>``, ``extra:<key>``, ``placeholder:<key>``,
``empty:<key>``, ``simplified:<key>:<char>``.  Plural items use
``<name>[<quantity>]`` as key.

Usage:
    python tools/check_zh_tw_strings.py [--res-dir app/src/main/res]
                                        [--baseline tools/zh-tw-strings-baseline.txt]
                                        [--update-baseline]
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

# Simplified-only characters commonly seen in Chinese UI text.  Characters
# that are also standard Traditional Chinese (e.g. 台, 里, 后, 出, 表, 回) are
# deliberately NOT listed: they are valid in Traditional text and would only
# produce false positives.
SIMPLIFIED_CHARS = frozenset(
    "这说国门时间现点电话马鸟鱼龙风飞见让认识试验语读写听请谢欢乐爱楼"
    "数据网络线连续继断变换转达运动态势质宽简体设应该钱铁银错误题页项"
    "选择确删复杂单双击录标签显隐启开关头条张种类级统机构权员组织备软"
    "视频径务户载败号储颜声暂触滚缩对蓝无码账注册证邮摄麦扬键盘戏结编"
    "辑贴销过滤详帮馈问报协议档测调订阅评传导压书钥会缓优迟帧饱画浅齐"
    "边圆阴钮块进闭"
)

# Android/Java format specifiers, e.g. %s %d %% %1$s %2$.0f %-4d
FORMAT_RE = re.compile(r"%(?:\d+\$)?[-#+0,(]*\d*(?:\.\d+)?[a-zA-Z]")
# Conversion characters that count as real placeholders.
VALID_CONVERSIONS = frozenset("sdfoxXeEgGcChHbn")


def format_tokens(text: str) -> Counter:
    """Return the multiset of format specifiers in *text*."""
    tokens = []
    for match in FORMAT_RE.finditer(text or ""):
        token = match.group(0)
        if token[-1] not in VALID_CONVERSIONS:
            continue  # literal '%%', stray percents like '1% low'
        tokens.append(token)
    return Counter(tokens)


def token_shape(token: str) -> str:
    """Drop the positional prefix: %2$.0f -> %.0f."""
    return re.sub(r"^%\d+\$", "%", token)


def shapes(counter: Counter) -> Counter:
    out: Counter = Counter()
    for token, count in counter.items():
        out[token_shape(token)] += count
    return out


def load_entries(path: Path) -> dict[str, tuple[str, str]]:
    """Entry key -> (text, translatable attribute) for a strings.xml file.

    Plain strings use their name as key; plural items use ``name[quantity]``.
    """
    root = ET.parse(path).getroot()
    result: dict[str, tuple[str, str]] = {}
    for element in root:
        if not isinstance(element.tag, str):
            continue
        name = element.get("name")
        if not name:
            continue
        translatable = element.get("translatable") or ""
        if element.tag == "string":
            result[name] = (element.text or "", translatable)
        elif element.tag == "plurals":
            for item in element:
                if not isinstance(item.tag, str) or item.tag != "item":
                    continue
                quantity = item.get("quantity")
                if quantity:
                    result[f"{name}[{quantity}]"] = (item.text or "", translatable)
    return result


def collect_findings(res_dir: Path) -> list[tuple[str, str]]:
    """Return a sorted list of (baseline_id, human readable detail)."""
    findings: list[tuple[str, str]] = []
    base = load_entries(res_dir / "values" / "strings.xml")
    tw = load_entries(res_dir / "values-zh-rTW" / "strings.xml")

    translatable = {
        name: text for name, (text, t) in base.items() if t != "false"
    }

    for name in sorted(translatable):
        if name not in tw:
            findings.append((f"missing:{name}", f"missing zh-rTW key {name!r}"))

    for name in sorted(tw):
        if name not in base:
            findings.append((f"extra:{name}", f"zh-rTW key {name!r} not in base"))

    for name in sorted(tw):
        if name not in base:
            continue
        base_text = base[name][0]
        tw_text = tw[name][0]
        base_tokens = format_tokens(base_text)
        tw_tokens = format_tokens(tw_text)
        if base_tokens != tw_tokens and shapes(base_tokens) != shapes(tw_tokens):
            findings.append(
                (
                    f"placeholder:{name}",
                    f"placeholder mismatch in {name!r}: "
                    f"base {sorted(base_tokens.elements())} "
                    f"vs zh-rTW {sorted(tw_tokens.elements())}",
                )
            )
        if base_text.strip() and not tw_text.strip():
            findings.append((f"empty:{name}", f"empty zh-rTW translation for {name!r}"))

    for xml_file in sorted((res_dir / "values-zh-rTW").glob("*.xml")):
        try:
            root = ET.parse(xml_file).getroot()
        except ET.ParseError as exc:  # pragma: no cover - malformed file
            findings.append(
                (f"parse:{xml_file.name}", f"cannot parse {xml_file.name}: {exc}")
            )
            continue
        for element in root:
            name = element.get("name") if isinstance(element.tag, str) else None
            if not name:
                continue
            text = element.text or ""
            for char in dict.fromkeys(text):
                if char in SIMPLIFIED_CHARS:
                    findings.append(
                        (
                            f"simplified:{name}:{char}",
                            f"simplified character {char!r} in {xml_file.name} "
                            f"key {name!r}: {text.strip()[:80]!r}",
                        )
                    )

    findings.sort()
    return findings


def load_baseline(path: Path) -> set[str]:
    ids: set[str] = set()
    if not path.exists():
        return ids
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            ids.add(line)
    return ids


def write_baseline(path: Path, ids: list[str]) -> None:
    header = [
        "# zh-rTW string check baseline.",
        "# One violation ID per line; the check fails only on IDs not listed here.",
        "# Regenerate with: python tools/check_zh_tw_strings.py --update-baseline",
    ]
    path.write_text("\n".join(header + sorted(ids)) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--res-dir",
        type=Path,
        default=Path("app/src/main/res"),
        help="Android res directory (default: app/src/main/res)",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=Path("tools/zh-tw-strings-baseline.txt"),
        help="baseline file with known violations",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="rewrite the baseline with the current findings instead of failing",
    )
    args = parser.parse_args(argv)

    if not (args.res_dir / "values" / "strings.xml").is_file():
        print(f"error: {args.res_dir}/values/strings.xml not found", file=sys.stderr)
        return 2
    if not (args.res_dir / "values-zh-rTW" / "strings.xml").is_file():
        print(f"error: {args.res_dir}/values-zh-rTW/strings.xml not found", file=sys.stderr)
        return 2

    findings = collect_findings(args.res_dir)
    ids = [finding_id for finding_id, _ in findings]

    if args.update_baseline:
        write_baseline(args.baseline, ids)
        print(f"baseline updated: {args.baseline} ({len(ids)} entries)")
        return 0

    baseline = load_baseline(args.baseline)
    new = [(finding_id, detail) for finding_id, detail in findings if finding_id not in baseline]
    stale = sorted(baseline - set(ids))

    print(f"checked {args.res_dir}")
    print(f"findings: {len(findings)} (baseline: {len(baseline)})")
    if stale:
        print(f"note: {len(stale)} baseline entries no longer occur (safe to prune):")
        for entry in stale[:10]:
            print(f"  - {entry}")
        if len(stale) > 10:
            print(f"  ... and {len(stale) - 10} more")

    if new:
        print(f"\nFAIL: {len(new)} new violation(s) not in the baseline:")
        for finding_id, detail in new:
            print(f"  + {finding_id}: {detail}")
        return 1

    print("\nOK: no new zh-rTW string violations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
