#!/usr/bin/env python3
"""Validate the current V4-3 operating and combined-report contract."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from output_contract import REPORT_CONTRACT_VERSION, report_plan, validate_template_asset, validate_watermark_asset


SKILL_REQUIRED = (
    "MAIL_CLOSURE",
    "RATING_REVIEW_QUEUE",
    "RESEARCH_QUEUE",
    "GPT_PART3_QUEUE",
    "ATTACHMENT_QUEUE",
    "REPORT_QUEUE",
    "DELIVERY_QUEUE",
    "已分发邮件",
    "只读观察；不得创建、补加、删除、移动、重排",
    "可编辑业务标签顺序固定为“产品 → 评级 → 国家”",
    "Part 1｜外销员询盘分析报告",
    "Part 1｜供应链/工程师询盘分析报告",
    "Part 2｜背调结论与销售决策",
    "Part 3｜GPT 深度背调原文（证据附件）",
    "普通产品 AA/A/B 必须先完整运行内部九章研究",
    "普通产品 C/C1 与特殊产品族 AA/A/B/C/C1 不运行完整九章",
    "九章背调作为内部证据包保存",
    "客户公司名或供应链别名_重要性评级_询盘分析报告_受众版_YYYYMMDD.pdf",
    "特殊产品族 AA/A/B/C 正常生成双受众三段式报告",
    "橙色左侧竖条",
    "浅灰蓝底",
    "左对齐红色粗体字",
    "资源指纹",
    "TAN_WECHAT_WEBHOOK_KEY",
    "CEMENT_WECHAT_WEBHOOK_KEY",
    "C_LEVEL_WECHAT_WEBHOOK_KEY",
    "IDENTITY_UNRESOLVED",
    "ENTITY_EVIDENCE_CACHE",
    "REPORT_SOURCE_SNAPSHOT",
    "report_fingerprint",
    "PENDING(reason=REPORT_OUTPUT_CONFLICT)",
    "references/stability-and-efficiency.md",
    "references/attachment-processing.md",
    "供应链附件合并件",
    "EXTERNAL_PRIVACY_MANIFEST",
    "内容可在一页内完整、清晰呈现时，Part 1 必须压缩为一页",
    "电子邮箱地址一律静默删除；除 Part 1 规定的询盘来源页面外",
    "Part 1 固定为八节且连续编号",
    "六、内部推进计划",
    "七、资料与报价边界",
    "角色｜姓名｜签字 / 日期｜复核意见",
    "181.0 mm",
    "177.0 mm",
    "#173D6A",
    "报告编号`，值固定为 `秘-{mail_id}`",
)

REFERENCE_REQUIRED = (
    "完整九章内部研究写法",
    "普通产品 C/C1 与碳化、活化、再生、固废及相关外热窑 AA/A/B/C/C1 不运行完整九章",
    "不得分别成册或生成独立“九章背调报告”文件",
    "实际有效中文内容至少 200 字",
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

ATTACHMENT_REQUIRED = (
    "DISCOVERED → SAFETY_CHECKED → DOWNLOADED → EXTRACTED → TRANSLATED → REDACTED → RENDERED → VALIDATED",
    "PDF、Word、图片、DWG",
    "translate-cad-drawings",
    "EXCLUDED_COMPRESSED",
    "ATTACHMENT_TRANSLATION",
    "ATTACHMENT_BUNDLE",
    "attachment_bundle_required=true",
    "外销员群不发送附件",
)

STABILITY_REQUIRED = (
    "REPORT_SOURCE_SNAPSHOT",
    "ENTITY_EVIDENCE_CACHE",
    "先做廉价校验，再执行 PDF 渲染",
    "同一客户只提交一次 GPT Part 3",
    "不得为每次运行临时编写专用报告生成器",
    "PENDING(reason=REPORT_OUTPUT_CONFLICT)",
    "浏览器写操作严格串行",
    "本地 PDF 构建默认最多 2 个并发作业",
    "邮箱：识别标准邮箱、星号化邮箱",
    "网页地址：邮件正文、Part 2 和 Part 3 中的客户官网",
)


def validate_report_filename(filename: str) -> list[str]:
    """Return naming-contract violations for a final internal PDF."""
    errors: list[str] = []
    if not filename.endswith(".pdf"):
        return ["必须是 PDF"]
    if len(filename) > 180:
        errors.append("文件名不得超过 180 个字符")
    if filename != unicodedata.normalize("NFKC", filename):
        errors.append("文件名必须使用 NFKC 规范形式")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', filename):
        errors.append("文件名包含 Windows 非法字符")
    if ".." in filename or filename[:-4].endswith((" ", ".")):
        errors.append("文件名包含不安全路径或尾随字符")
    if any(token in filename for token in ("预览", "草稿", "轻松版", "舒展版", "宽松阅读版")):
        errors.append("不得含预览或草稿性词语")
    stem = filename[:-4]
    if re.match(r"^\d{8}[_-]", stem) or re.fullmatch(r"\d+", stem):
        errors.append("客户或询盘汇总必须位于文件名第一段")
    if re.search(r"_V\d+$", stem, flags=re.IGNORECASE):
        errors.append("不得带可见版本号尾缀")
    if "九章背调报告" in stem:
        errors.append("九章背调仅作内部证据包，不得独立成册")

    summary = re.fullmatch(r"询盘汇总_(外销员版|供应链技术版)_\d{8}_\d{4}-\d{4}", stem)
    individual = re.fullmatch(
        r".+_(AA|A|B|C|C1)_询盘分析报告_(外销员版|供应链技术版)_\d{8}", stem
    )
    if summary is None and individual is None:
        errors.append("不符合正式报告命名结构")
    return errors


def validate_background_filename(filename: str) -> list[str]:
    """Independent nine-chapter PDFs are forbidden in V4-3."""
    errors = validate_report_filename(filename)
    if "九章背调报告" in filename and "九章背调仅作内部证据包，不得独立成册" not in errors:
        errors.append("九章背调仅作内部证据包，不得独立成册")
    return errors


def validate_report_composition(grade: str, product_family: str, extracted_text: str) -> list[str]:
    """Validate grade-dependent Part presence and order in extracted PDF text."""
    errors: list[str] = []
    plan = report_plan(grade, product_family)
    if not plan.parts:
        return ["该等级/产品不应生成客户报告"] if extracted_text.strip() else []
    part1_markers = ("Part 1｜外销员询盘分析报告", "Part 1｜供应链/工程师询盘分析报告")
    selected = [marker for marker in part1_markers if marker in extracted_text]
    part2_marker = "Part 2｜背调结论与销售决策"
    part3_marker = "Part 3｜GPT 深度背调原文（证据附件）"
    if len(selected) != 1:
        errors.append("Part 1 受众标题必须二选一且只出现一个")
    if "Part 1｜询盘分析" in extracted_text:
        errors.append("不得保留旧的 Part 1｜询盘分析标题")
    if part2_marker not in extracted_text:
        errors.append(f"缺少 {part2_marker}")
    if len(selected) == 1 and part2_marker in extracted_text:
        if extracted_text.index(selected[0]) >= extracted_text.index(part2_marker):
            errors.append("Part 1 与 Part 2 顺序错误")
    if part3_marker not in extracted_text:
        errors.append(f"缺少 {part3_marker}")
    elif part2_marker in extracted_text and extracted_text.index(part3_marker) <= extracted_text.index(part2_marker):
        errors.append("Part 3 必须位于 Part 2 之后")
    if "Part 3｜九章背调" in extracted_text:
        errors.append("不得把九章逐章排入 Part 3")
    return errors


def validate_delivery(path: Path, errors: list[str]) -> None:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"无法读取交付配置：{exc}")
        return
    if config.get("schema_version") != "4.0":
        errors.append("交付配置 schema_version 必须为 4.0")
    if config.get("delivery_enabled") is not True:
        errors.append("自动交付总开关未启用")
    if config.get("authorization_mode") != "standing_active":
        errors.append("自动交付授权模式不正确")
    if config.get("require_per_run_user_confirmation") is not False:
        errors.append("不应要求逐次人工确认")
    if config.get("unknown_result_policy") != "do_not_auto_retry":
        errors.append("未知交付结果不得自动重试")
    if config.get("delivery_id_formula") != "SHA256(run_id|slot|audience|basename|pdf_sha256)":
        errors.append("delivery_id 公式不稳定")
    expected_precedence = [
        "excluded_no_report",
        "external_AA_A_B_C_to_sales_group",
        "supply_C1_to_group_5",
        "supply_AA_A_B_C_by_product",
    ]
    if config.get("routing_precedence") != expected_precedence:
        errors.append("交付路由优先级不正确")
    targets = {item.get("slot"): item for item in config.get("targets", [])}
    required = {
        "sales_group": "OKKI_WECHAT_WEBHOOK_KEY",
        "group_1": "CEMENT_WECHAT_WEBHOOK_KEY",
        "group_2": "LIME_WECHAT_WEBHOOK_KEY",
        "group_3": "TAN_WECHAT_WEBHOOK_KEY",
        "group_4": "CONCRETE_WECHAT_WEBHOOK_KEY",
        "group_5": "C_LEVEL_WECHAT_WEBHOOK_KEY",
    }
    for slot, env_name in required.items():
        target = targets.get(slot, {})
        if target.get("enabled") is not True or target.get("environment_variable") != env_name:
            errors.append(f"{slot} 路由配置不完整")
    if "固废" not in targets.get("group_3", {}).get("audience", ""):
        errors.append("group_3 必须包含固废")
    if "固废" in targets.get("group_4", {}).get("audience", ""):
        errors.append("group_4 不得包含固废")
    group3 = targets.get("group_3", {}).get("audience", "")
    if "AA/A/B/C级碳化、活化、再生、固废及相关外热窑" not in group3:
        errors.append("group_3 必须包含特殊产品族 AA/A/B/C 供应链报告")
    if "仅C1" not in targets.get("group_5", {}).get("audience", ""):
        errors.append("group_5 必须仅包含供应链汇总和 C1 供应链报告")
    exceptions = config.get("routing_exceptions", {})
    if "carbonization_activation_regeneration_solid_waste_AA_A_B_C" not in exceptions:
        errors.append("交付例外缺少特殊产品族 AA/A/B/C 规则")
    if "all_C1" not in exceptions:
        errors.append("交付例外缺少所有 C1 供应链专线路由")


def require_text(path: Path, markers: tuple[str, ...], errors: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    for marker in markers:
        if marker not in text:
            errors.append(f"{path.name} 缺少合同标记：{marker}")


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    errors: list[str] = []
    require_text(root / "SKILL.md", SKILL_REQUIRED, errors)
    require_text(root / "references" / "deep-background-and-delivery.md", REFERENCE_REQUIRED, errors)
    require_text(root / "references" / "attachment-processing.md", ATTACHMENT_REQUIRED, errors)
    require_text(root / "references" / "stability-and-efficiency.md", STABILITY_REQUIRED, errors)
    validate_delivery(root / "references" / "delivery-targets.example.json", errors)
    errors.extend(validate_watermark_asset(root))
    errors.extend(validate_template_asset(root))
    if errors:
        print("V4-3_CONTRACT=FAIL")
        for error in errors:
            print(f"- {error}")
        return 1
    print("V4-3_CONTRACT=PASS")
    print("combined_report_contract=PASS")
    print(f"report_contract_version={REPORT_CONTRACT_VERSION}")
    print("stability_efficiency_contract=PASS")
    print("report_delivery_contract=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
