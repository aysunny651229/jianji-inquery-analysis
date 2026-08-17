#!/usr/bin/env python3
"""Regression checks for the V4-3 combined-report contract."""

from __future__ import annotations

import json
from pathlib import Path

from validate_v43_contract import (
    validate_background_filename,
    validate_report_composition,
    validate_report_filename,
)


CHAPTERS = (
    "主体识别与询盘概览",
    "官网自述信息",
    "客户性质、经营与产能",
    "项目与投资动态",
    "与中国公司的往来线索",
    "联系人与抄送人",
    "需求与采购判断",
    "五项风险筛查",
    "结论与行动建议",
)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    skill = (root / "SKILL.md").read_text(encoding="utf-8")
    reference = (root / "references" / "deep-background-and-delivery.md").read_text(encoding="utf-8")
    failures: list[str] = []

    for marker in ("MAIL_CLOSURE", "RATING_REVIEW_QUEUE", "RESEARCH_QUEUE", "GPT_PART3_QUEUE", "REPORT_QUEUE", "DELIVERY_QUEUE"):
        if marker not in skill:
            failures.append(f"缺少独立队列：{marker}")
    for marker in (
        "Part 1｜外销员询盘分析报告",
        "Part 1｜供应链/工程师询盘分析报告",
        "Part 2｜背调结论与销售决策",
        "Part 3｜GPT 深度背调原文（证据附件）",
        "完整运行内部九章",
        "普通产品 C/C1 与特殊产品族 AA/A/B/C/C1 不运行完整九章",
        "181.0 mm",
        "177.0 mm",
        "Ghazanfar 规范模板",
    ):
        if marker not in skill:
            failures.append(f"缺少合并报告合同：{marker}")
    if "背调报告不是询盘分析报告的附件或替代品；两者分别成册、分别审计" in reference:
        failures.append("仍存在九章背调分别成册的旧规则")
    for chapter in CHAPTERS:
        if chapter not in reference:
            failures.append(f"九章背调缺章：{chapter}")

    accepted = (
        "询盘汇总_外销员版_20260812_1756-2000.pdf",
        "询盘汇总_供应链技术版_20260812_1756-2000.pdf",
        "Ghazanfar_Group_AA_询盘分析报告_外销员版_20260813.pdf",
        "GHAZ_AA_询盘分析报告_供应链技术版_20260813.pdf",
        "CUST_C_询盘分析报告_外销员版_20260813.pdf",
        "CUST_C_询盘分析报告_供应链技术版_20260813.pdf",
        "CUST_C1_询盘分析报告_外销员版_20260813.pdf",
        "CUST_C1_询盘分析报告_供应链技术版_20260813.pdf",
    )
    rejected = (
        "询盘汇总_外销员版_预览_V4_20260812_1756-2000.pdf",
        "Ghazanfar_Group_AA_九章背调报告_外销员版_20260813.pdf",
        "GHAZ_AA_九章背调报告_供应链技术版_20260813.pdf",
        "20260813_GHAZ_AA_询盘分析报告_供应链技术版.pdf",
        "1718390021.pdf",
        "Bad/Name_A_询盘分析报告_外销员版_20260813.pdf",
        "Bad:Name_A_询盘分析报告_外销员版_20260813.pdf",
        "Bad*Name_A_询盘分析报告_供应链技术版_20260813.pdf",
    )
    for filename in accepted:
        if validate_report_filename(filename):
            failures.append(f"规范文件名被拒绝：{filename}")
    for filename in rejected:
        if not validate_report_filename(filename):
            failures.append(f"不规范文件名未被拒绝：{filename}")
    for filename in rejected[1:3]:
        if not validate_background_filename(filename):
            failures.append(f"独立九章背调文件名未被拒绝：{filename}")

    composition_cases = (
        ("A", "水泥", "Part 1｜外销员询盘分析报告\nPart 2｜背调结论与销售决策\nPart 3｜GPT 深度背调原文（证据附件）"),
        ("B", "水泥", "Part 1｜外销员询盘分析报告\nPart 2｜背调结论与销售决策\nPart 3｜GPT 深度背调原文（证据附件）"),
        ("C", "水泥", "Part 1｜供应链/工程师询盘分析报告\nPart 2｜背调结论与销售决策\nPart 3｜GPT 深度背调原文（证据附件）"),
        ("B", "碳化", "Part 1｜外销员询盘分析报告\nPart 2｜背调结论与销售决策\nPart 3｜GPT 深度背调原文（证据附件）"),
        ("A", "固废", "Part 1｜供应链/工程师询盘分析报告\nPart 2｜背调结论与销售决策\nPart 3｜GPT 深度背调原文（证据附件）"),
    )
    for grade, family, text in composition_cases:
        if validate_report_composition(grade, family, text):
            failures.append(f"{grade}/{family} 合法 Part 结构被拒绝")
    if not validate_report_composition("A", "水泥", "Part 1｜外销员询盘分析报告\nPart 2｜背调结论与销售决策"):
        failures.append("A 缺失 Part 3 未被拒绝")
    if not validate_report_composition("C1", "水泥", "Part 1｜外销员询盘分析报告\nPart 2｜背调结论与销售决策\nPart 3｜九章背调"):
        failures.append("C1 错把九章作为 Part 3 未被拒绝")

    delivery = json.loads((root / "references" / "delivery-targets.example.json").read_text(encoding="utf-8"))
    targets = {item.get("slot"): item for item in delivery.get("targets", [])}
    if "固废" not in targets.get("group_3", {}).get("audience", ""):
        failures.append("固废没有路由至 group_3")
    if "固废" in targets.get("group_4", {}).get("audience", ""):
        failures.append("固废仍错误路由至 group_4")
    group3 = targets.get("group_3", {}).get("audience", "")
    if "AA/A/B/C级碳化、活化、再生、固废及相关外热窑" not in group3:
        failures.append("group_3 没有包含四类业务的 AA/A/B/C")
    if targets.get("group_1", {}).get("environment_variable") != "CEMENT_WECHAT_WEBHOOK_KEY":
        failures.append("group_1 未使用 CEMENT_WECHAT_WEBHOOK_KEY")
    if "仅C1" not in targets.get("group_5", {}).get("audience", ""):
        failures.append("group_5 未限制为供应链汇总和 C1 报告")

    if failures:
        print("V4-3_TESTS=FAIL")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("V4-3_TESTS=PASS")
    print(f"filename_cases={len(accepted) + len(rejected)}")
    print("combined_report_contract=PASS")
    print("nine_chapter_internal_evidence_contract=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
