#!/usr/bin/env python3
"""Regression checks for V4-2 stable and efficient output behavior."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from output_contract import (
    PAGE_CENTER_X_MM,
    REPORT_CONTRACT_VERSION,
    REPORT_TABLE_WIDTH_MM,
    SECTION_BAND_WIDTH_MM,
    TEMPLATE_BASELINE,
    WATERMARK_BASELINE,
    canonical_entity_key,
    inspect_existing_output,
    mask_external_phone,
    remove_external_domain,
    remove_external_email,
    report_fingerprint,
    report_plan,
    validate_report_pages,
    validate_source_snapshot,
    validate_template_asset,
    validate_watermark_asset,
)


ROOT = Path(__file__).resolve().parents[1]
STABILITY_REF = (ROOT / "references" / "stability-and-efficiency.md").read_text(encoding="utf-8")


def main() -> int:
    failures: list[str] = []

    if (SECTION_BAND_WIDTH_MM, REPORT_TABLE_WIDTH_MM, PAGE_CENTER_X_MM) != (181.0, 177.0, 105.0):
        failures.append("章节条181 mm、Part 1/Part 2表格177 mm及页面中心线105 mm合同不一致")

    for marker in (
        "`SPAM_GATE` 必须先于四轴评分、GPT 和公开深度研究",
        "`spam_gate=D` 的邮件立即裁剪全部下游任务",
    ):
        if marker not in STABILITY_REF:
            failures.append(f"缺少垃圾询盘效率合同：{marker}")

    expected_plans = (
        ("A", "水泥", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("C", "水泥", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("C", "固废", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("C1", "固废", ("供应链技术版",), ("Part 1", "Part 2", "Part 3")),
        ("B", "固废", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("B", "碳化", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("B", "活化", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("A", "再生", ("外销员版", "供应链技术版"), ("Part 1", "Part 2", "Part 3")),
        ("C1", "再生", ("供应链技术版",), ("Part 1", "Part 2", "Part 3")),
        ("C1", "水泥", ("供应链技术版",), ("Part 1", "Part 2", "Part 3")),
        ("D", "水泥", (), ()),
    )
    for grade, family, expected_audiences, expected_parts in expected_plans:
        plan = report_plan(grade, family)
        if tuple(plan.parts) != expected_parts:
            failures.append(f"报告矩阵错误：{grade}/{family} -> {plan.parts}")
        if tuple(plan.audiences) != expected_audiences:
            failures.append(f"报告受众计划错误：{grade}/{family} -> {plan.audiences}")

    key_a = canonical_entity_key("Example Industrial Ltd.", "https://example.com/about", "US")
    key_b = canonical_entity_key(" example   industrial ltd. ", "www.example.com", "us")
    if key_a != key_b or not key_a.startswith("entity-"):
        failures.append("规范化实体缓存键不稳定")

    if remove_external_email("medhat@example.com") != "":
        failures.append("外销员邮箱静默删除算法不稳定")
    if remove_external_domain("https://www.example.com/projects?id=1") != "":
        failures.append("外销员客户官网静默删除算法不稳定")
    if mask_external_phone("+1 202-555-0199") != "+1 *** **99":
        failures.append("外销员电话遮盖算法不稳定")

    snapshot_a = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "run_id": "run-1",
        "client_key": key_a,
        "source_mail_ids": ["2", "1"],
        "source_mail_sha256": {"1": "a" * 64, "2": "b" * 64},
        "final_grade": "A",
        "maturity": "M2",
        "priority": "P1",
        "product_family": "水泥",
        "report_plan": {"audiences": ["外销员版", "供应链技术版"], "parts": ["Part 1", "Part 2", "Part 3"]},
        "part1_content_sha256": "1" * 64,
        "decision_digest_sha256": "c" * 64,
        "gpt_part3_sha256": "d" * 64,
        "nine_chapter_evidence_sha256": "4" * 64,
        "privacy_manifest_sha256": {"外销员版": "2" * 64, "供应链技术版": "3" * 64},
        "template_sha256": TEMPLATE_BASELINE["sha256"],
        "watermark_sha256": WATERMARK_BASELINE["sha256"],
        "font_bundle_sha256": "f" * 64,
        "renderer_version": "renderer-1",
        "sales_note_ids": {"外销员版": "note-1", "供应链技术版": "note-2"},
    }
    if validate_source_snapshot(snapshot_a):
        failures.append(f"完整快照被拒绝：{validate_source_snapshot(snapshot_a)}")
    incomplete = dict(snapshot_a)
    incomplete.pop("privacy_manifest_sha256")
    if not validate_source_snapshot(incomplete):
        failures.append("缺少隐私清单哈希的快照未被拒绝")

    valid_a_pages = [
        "Part 1｜外销员询盘分析报告\n首页内容",
        "Part 1续页",
        "Part 2｜背调结论与销售决策\n摘要",
        "Part 2续页",
        "Part 3｜GPT 深度背调原文（证据附件）\n原文",
    ]
    if validate_report_pages("A", "水泥", valid_a_pages):
        failures.append(f"合法分页被拒绝：{validate_report_pages('A', '水泥', valid_a_pages)}")
    compact_pages = ["Part 1｜外销员询盘分析报告\n完整内容", "Part 2｜背调结论与销售决策\n摘要", "Part 3｜GPT 深度背调原文（证据附件）\n原文"]
    if validate_report_pages("A", "水泥", compact_pages, part1_fits_one_page=True):
        failures.append("一页 Part 1 的合法动态分页被拒绝")
    if not validate_report_pages("A", "水泥", valid_a_pages, part1_fits_one_page=True):
        failures.append("可压为一页的 Part 1 留到两页时没有被拒绝")
    if not validate_report_pages("A", "水泥", ["Part 1｜外销员询盘分析报告\nPart 2｜背调结论与销售决策", "Part 3｜GPT 深度背调原文（证据附件）"]):
        failures.append("Part 2 未另起新页时没有被拒绝")
    if validate_report_pages("C1", "水泥", ["Part 1｜供应链/工程师询盘分析报告", "Part 2｜背调结论与销售决策", "Part 3｜GPT 深度背调原文（证据附件）"]):
        failures.append("C1 三段式合法结构被拒绝")
    if validate_report_pages("B", "固废", ["Part 1｜供应链/工程师询盘分析报告", "Part 2｜背调结论与销售决策", "Part 3｜GPT 深度背调原文（证据附件）"]):
        failures.append("固废 B 三段式合法结构被拒绝")
    snapshot_b = dict(reversed(list(snapshot_a.items())))
    fp_a = report_fingerprint(snapshot_a, "外销员版")
    fp_b = report_fingerprint(snapshot_b, "外销员版")
    if fp_a != fp_b:
        failures.append("快照字段顺序改变了报告指纹")
    if fp_a == report_fingerprint(snapshot_a, "供应链技术版"):
        failures.append("不同受众错误共享同一报告指纹")

    watermark_errors = validate_watermark_asset(ROOT)
    if watermark_errors:
        failures.extend(f"水印基线：{item}" for item in watermark_errors)
    template_errors = validate_template_asset(ROOT)
    if template_errors:
        failures.extend(f"模板基线：{item}" for item in template_errors)

    with tempfile.TemporaryDirectory() as temp_dir:
        final_path = Path(temp_dir) / "report.pdf"
        if inspect_existing_output(final_path, None, fp_a) != "BUILD":
            failures.append("不存在的成品没有进入 BUILD")
        payload = b"stable-pdf"
        final_path.write_bytes(payload)
        record = {
            "report_fingerprint": fp_a,
            "pdf_sha256": hashlib.sha256(payload).hexdigest(),
        }
        if inspect_existing_output(final_path, record, fp_a) != "REUSE":
            failures.append("一致成品没有进入 REUSE")
        if inspect_existing_output(final_path, record, "0" * 64) != "CONFLICT":
            failures.append("同名不同指纹成品没有阻断")

    stability = (ROOT / "references" / "stability-and-efficiency.md")
    if not stability.exists():
        failures.append("缺少稳定与效率执行合同")
    else:
        text = stability.read_text(encoding="utf-8")
        for marker in (
            "REPORT_SOURCE_SNAPSHOT",
            "ENTITY_EVIDENCE_CACHE",
            "先做廉价校验，再执行 PDF 渲染",
            "同一客户只提交一次 GPT Part 3",
            "不得为每次运行临时编写专用报告生成器",
            "PENDING(reason=REPORT_OUTPUT_CONFLICT)",
            "浏览器写操作严格串行",
            "本地 PDF 构建默认最多 2 个并发作业",
            "run_manifest.json",
            "S_expected = S_built = S_watermarked = S_validated = S_ready",
            "output/okki-runs/<run_id>/snapshots/",
            "output/pdf/<run_id>/",
        ):
            if marker not in text:
                failures.append(f"稳定效率合同缺少：{marker}")

    main_text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    gpt_text = (ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")
    for marker in (
        "EXTERNAL_PRIVACY_MANIFEST",
        "电子邮箱地址一律静默删除；除 Part 1 规定的询盘来源页面外",
        "询盘来源页面网址",
        "不是客户官网",
        "内容可在一页内完整、清晰呈现时，Part 1 必须压缩为一页",
    ):
        if marker not in main_text + gpt_text:
            failures.append(f"外销员隐私合同缺少：{marker}")
    for obsolete in (
        "外销员版 Part 3 逐字使用该原文",
        "外销员版 Part 3 与 GPT 主原文逐字一致",
    ):
        if obsolete in main_text + gpt_text:
            failures.append(f"仍存在未经遮盖的外销员 Part 3 旧规则：{obsolete}")

    delivery = json.loads((ROOT / "references" / "delivery-targets.example.json").read_text(encoding="utf-8"))
    expected_precedence = [
        "excluded_no_report",
        "external_AA_A_B_C_to_sales_group",
        "supply_C1_to_group_5",
        "supply_AA_A_B_C_by_product",
    ]
    if delivery.get("routing_precedence") != expected_precedence:
        failures.append("交付路由优先级不稳定")
    targets = {item["slot"]: item for item in delivery["targets"]}
    if targets["group_1"]["environment_variable"] != "CEMENT_WECHAT_WEBHOOK_KEY":
        failures.append("group_1 未使用 CEMENT_WECHAT_WEBHOOK_KEY")
    if "仅C1" not in targets["group_5"]["audience"]:
        failures.append("group_5 未限制为供应链汇总和 C1 报告")
    group3 = targets["group_3"]["audience"]
    if "AA/A/B/C级碳化、活化、再生、固废及相关外热窑" not in group3:
        failures.append("group_3 未包含四类业务的 AA/A/B/C")
    if "每份供应链报告只能命中一个群" not in main_text:
        failures.append("主技能没有禁止供应链报告重复路由")

    if failures:
        print("STABILITY_EFFICIENCY_CONTRACT=FAIL")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("STABILITY_EFFICIENCY_CONTRACT=PASS")
    print("report_matrix=PASS")
    print("snapshot_fingerprint=PASS")
    print("idempotent_output=PASS")
    print("watermark_baseline=PASS")
    print("ghazanfar_template_baseline=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
