#!/usr/bin/env python3
"""Deterministic helpers for V4-3 report planning and artifact reuse."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit


REPORT_CONTRACT_VERSION = "V4.3-REPORT-20260817.1"
PART1_HEADINGS = ("Part 1｜外销员询盘分析报告", "Part 1｜供应链/工程师询盘分析报告")
PART2_HEADING = "Part 2｜背调结论与销售决策"
PART3_HEADING = "Part 3｜GPT 深度背调原文（证据附件）"
PAGE_CENTER_X_MM = 105.0
SECTION_BAND_WIDTH_MM = 181.0
SECTION_BAND_X0_MM = 14.5
SECTION_BAND_X1_MM = 195.5
REPORT_TABLE_WIDTH_MM = 177.0
REPORT_TABLE_X0_MM = 16.5
REPORT_TABLE_X1_MM = 193.5
REPORT_CONTENT_WIDTH_MM = SECTION_BAND_WIDTH_MM
SECTION_BAND_GAP_BEFORE_MM = 2.0
SECTION_BAND_GAP_AFTER_MM = 1.2
TEMPLATE_BASELINE = {
    "relative_path": "references/ghazanfar-report-template.md",
    "version": "GHAZANFAR-CANONICAL-20260817-V3",
    "sha256": "331c1a23ad41a066ccf61209a79b342f905cef3c8347801ff0a906f6d7726b2c",
}
WATERMARK_BASELINE: dict[str, Any] = {
    "relative_path": "assets/agico_logo_watermark.png",
    "version": "AGICO-20260813-V1",
    "sha256": "49f777ec34529d56a2509e4095caac69572bcf4b6932fca28490a65fb89e0f6e",
    "pixel_width": 1000,
    "pixel_height": 271,
    "width_mm": 64.0,
    "height_mm": 20.48,
    "opacity": 0.16,
    "position": "page-center",
}

GPT_ONLY_FAMILIES = frozenset({"碳化", "活化", "再生", "固废", "相关外热窑"})
AUDIENCES = ("外销员版", "供应链技术版")
SUPPLY_ONLY_AUDIENCE = ("供应链技术版",)


@dataclass(frozen=True)
class ReportPlan:
    audiences: tuple[str, ...]
    parts: tuple[str, ...]
    reason: str


def normalize_product_family(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip()
    if "固废" in text:
        return "固废"
    for token in ("活化", "再生", "碳化"):
        if token in text:
            return token
    if "外热窑" in text:
        return "相关外热窑"
    return text or "待确认"


def report_plan(grade: str, product_family: str) -> ReportPlan:
    grade = unicodedata.normalize("NFKC", grade or "").strip().upper()
    family = normalize_product_family(product_family)
    if grade in {"D", "E", "N"}:
        return ReportPlan((), (), "D/E/N不进入报告")
    if grade == "C1":
        return ReportPlan(SUPPLY_ONLY_AUDIENCE, ("Part 1", "Part 2", "Part 3"), "C1只生成供应链技术版，不运行九章")
    if family in GPT_ONLY_FAMILIES and grade in {"AA", "A", "B", "C"}:
        return ReportPlan(AUDIENCES, ("Part 1", "Part 2", "Part 3"), "特殊产品族不运行九章，Part 2为决策摘要，Part 3为GPT原文")
    if grade in {"AA", "A", "B"}:
        return ReportPlan(AUDIENCES, ("Part 1", "Part 2", "Part 3"), "完整九章内部研究，Part 2为决策摘要，Part 3为GPT原文")
    if grade == "C":
        return ReportPlan(AUDIENCES, ("Part 1", "Part 2", "Part 3"), "不运行九章，Part 2为决策摘要，Part 3为GPT原文")
    raise ValueError(f"unsupported grade: {grade!r}")


def _normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "").strip().casefold())


def _root_domain(value: str) -> str:
    text = _normalize_space(value)
    if not text:
        return ""
    parsed = urlsplit(text if "://" in text else f"//{text}")
    host = (parsed.hostname or "").rstrip(".").casefold()
    return host[4:] if host.startswith("www.") else host


def canonical_entity_key(legal_name: str, root_domain: str, country: str) -> str:
    material = "|".join((_normalize_space(legal_name), _root_domain(root_domain), _normalize_space(country)))
    return "entity-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def remove_external_domain(value: str) -> str:
    """Return the required display value for a customer official website/domain."""
    del value
    return ""


def remove_external_email(value: str) -> str:
    """Return the required display value for an email address."""
    del value
    return ""


def mask_external_phone(value: str) -> str:
    """Keep an explicit international prefix and final two digits only."""
    text = unicodedata.normalize("NFKC", value or "").strip()
    digits = re.sub(r"\D", "", text)
    tail = digits[-2:] if len(digits) >= 2 else "**"
    prefix_match = re.match(r"^\s*(\+\d{1,3})(?=\s|[-(])", text)
    prefix = prefix_match.group(1) + " " if prefix_match else ""
    return f"{prefix}*** **{tail}"


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def report_fingerprint(snapshot: Mapping[str, Any], audience: str) -> str:
    envelope = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "audience": audience,
        "snapshot": snapshot,
    }
    return hashlib.sha256(_canonical_json(envelope)).hexdigest()


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def validate_source_snapshot(snapshot: Mapping[str, Any]) -> list[str]:
    """Return structural errors before a report snapshot may enter rendering."""
    errors: list[str] = []
    required = (
        "contract_version", "run_id", "client_key", "source_mail_ids", "source_mail_sha256",
        "final_grade", "maturity", "priority", "product_family", "report_plan",
        "part1_content_sha256", "decision_digest_sha256", "gpt_part3_sha256", "privacy_manifest_sha256",
        "template_sha256", "watermark_sha256", "font_bundle_sha256", "renderer_version",
        "sales_note_ids",
    )
    for key in required:
        if key not in snapshot:
            errors.append(f"缺少快照字段：{key}")
    if errors:
        return errors
    if snapshot.get("contract_version") != REPORT_CONTRACT_VERSION:
        errors.append("报告合同版本错误")
    if not re.fullmatch(r"entity-[0-9a-f]{32}", str(snapshot.get("client_key", ""))):
        errors.append("client_key 格式错误")
    source_ids = snapshot.get("source_mail_ids")
    if not isinstance(source_ids, list) or not source_ids or len(source_ids) != len(set(source_ids)):
        errors.append("source_mail_ids 必须为非空且不重复的列表")
        source_ids = []
    source_hashes = snapshot.get("source_mail_sha256")
    if not isinstance(source_hashes, Mapping) or set(source_hashes) != set(source_ids):
        errors.append("source_mail_sha256 与 source_mail_ids 不对应")
    elif not all(_is_sha256(value) for value in source_hashes.values()):
        errors.append("来源邮件哈希格式错误")
    if not re.fullmatch(r"M[0-3]", str(snapshot.get("maturity", ""))):
        errors.append("成熟度格式错误")
    if not re.fullmatch(r"P[1-3]", str(snapshot.get("priority", ""))):
        errors.append("优先级格式错误")
    try:
        expected = report_plan(str(snapshot.get("final_grade", "")), str(snapshot.get("product_family", "")))
    except ValueError as exc:
        errors.append(str(exc))
        expected = ReportPlan((), (), "invalid")
    plan_value = snapshot.get("report_plan")
    if not isinstance(plan_value, Mapping):
        errors.append("report_plan 必须为对象")
    else:
        if tuple(plan_value.get("audiences", ())) != expected.audiences or tuple(plan_value.get("parts", ())) != expected.parts:
            errors.append("report_plan 与等级/产品矩阵不一致")
    for key in ("part1_content_sha256", "decision_digest_sha256", "gpt_part3_sha256", "template_sha256", "watermark_sha256", "font_bundle_sha256"):
        if not _is_sha256(snapshot.get(key)):
            errors.append(f"{key} 格式错误")
    if snapshot.get("watermark_sha256") != WATERMARK_BASELINE["sha256"]:
        errors.append("watermark_sha256 不是批准基线")
    if snapshot.get("template_sha256") != TEMPLATE_BASELINE["sha256"]:
        errors.append("template_sha256 不是 Ghazanfar 批准模板基线")
    family = normalize_product_family(str(snapshot.get("product_family", "")))
    grade = str(snapshot.get("final_grade", "")).upper()
    if family not in GPT_ONLY_FAMILIES and grade in {"AA", "A", "B"} and not _is_sha256(snapshot.get("nine_chapter_evidence_sha256")):
        errors.append("普通产品AA/A/B快照缺少完整九章内部证据包哈希")
    privacy = snapshot.get("privacy_manifest_sha256")
    if not isinstance(privacy, Mapping) or set(privacy) != set(expected.audiences) or not all(_is_sha256(value) for value in privacy.values()):
        errors.append("计划受众的隐私清单哈希不完整")
    notes = snapshot.get("sales_note_ids")
    if not isinstance(notes, Mapping) or set(notes) != set(expected.audiences) or len(set(notes.values())) != len(expected.audiences):
        errors.append("计划受众的销售寄语 ID 必须完整且不同")
    attachment_ids = snapshot.get("attachment_job_ids", [])
    if not isinstance(attachment_ids, list) or len(attachment_ids) != len(set(attachment_ids)):
        errors.append("attachment_job_ids 必须为不重复列表")
        attachment_ids = []
    if attachment_ids:
        attachment_hashes = snapshot.get("attachment_stage_sha256")
        if not isinstance(attachment_hashes, Mapping) or set(attachment_hashes) != set(attachment_ids):
            errors.append("attachment_stage_sha256 与 attachment_job_ids 不对应")
        else:
            for attachment_id, stages in attachment_hashes.items():
                required_stages = {"source", "translated", "redacted", "rendered"}
                if not isinstance(stages, Mapping) or not required_stages <= set(stages):
                    errors.append(f"附件阶段哈希不完整：{attachment_id}")
                elif not all(_is_sha256(stages[key]) for key in required_stages):
                    errors.append(f"附件阶段哈希格式错误：{attachment_id}")
        if not _is_sha256(snapshot.get("attachment_manifest_sha256")):
            errors.append("存在附件时必须冻结 attachment_manifest_sha256")
    return errors


def validate_report_pages(
    grade: str,
    product_family: str,
    page_texts: list[str],
    *,
    part1_fits_one_page: bool | None = None,
) -> list[str]:
    """Validate required Part headings, page breaks, and blank-page absence."""
    errors: list[str] = []
    plan = report_plan(grade, product_family)
    if not plan.parts:
        return ["该等级/产品不应生成客户报告"] if page_texts else []
    if not page_texts:
        return ["PDF 没有页面"]
    if any(not isinstance(text, str) or not text.strip() for text in page_texts):
        errors.append("PDF 存在空白页")
    part1_locations = {
        heading: [index for index, text in enumerate(page_texts) if heading in text]
        for heading in PART1_HEADINGS
    }
    selected_part1 = [heading for heading, pages in part1_locations.items() if pages]
    if len(selected_part1) != 1 or part1_locations[selected_part1[0]] != [0]:
        errors.append("两种受众的 Part 1 标题必须二选一，且只能位于第一页")
    if any("Part 1｜询盘分析" in text for text in page_texts):
        errors.append("不得保留旧的 Part 1｜询盘分析标题")
    headings = (PART2_HEADING, PART3_HEADING)
    locations: dict[str, list[int]] = {
        heading: [index for index, text in enumerate(page_texts) if heading in text]
        for heading in headings
    }
    if len(locations[headings[0]]) != 1:
        errors.append("Part 2 标题必须且只能出现一次")
    elif locations[headings[0]][0] <= 0:
        errors.append("Part 2 必须另起新页")
    elif part1_fits_one_page is True and locations[headings[0]][0] != 1:
        errors.append("Part 1 可在一页完整呈现时，Part 2 必须从第 2 页开始")
    if len(locations[headings[1]]) != 1:
        errors.append("Part 3 标题必须且只能出现一次")
    elif locations[headings[0]] and locations[headings[1]][0] <= locations[headings[0]][0]:
        errors.append("Part 3 必须在 Part 2 后另起新页")
    return errors


def inspect_existing_output(final_path: Path, artifact_record: Mapping[str, Any] | None, expected_fingerprint: str) -> str:
    """Return BUILD, REUSE, or CONFLICT without modifying the final file."""
    if not final_path.exists():
        return "BUILD"
    if not artifact_record or artifact_record.get("report_fingerprint") != expected_fingerprint:
        return "CONFLICT"
    expected_sha = artifact_record.get("pdf_sha256")
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        return "CONFLICT"
    actual_sha = hashlib.sha256(final_path.read_bytes()).hexdigest()
    return "REUSE" if actual_sha == expected_sha else "CONFLICT"


def _read_png_size(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError("not a valid PNG IHDR")
    return struct.unpack(">II", header[16:24])


def validate_watermark_asset(skill_root: Path) -> list[str]:
    errors: list[str] = []
    path = skill_root / WATERMARK_BASELINE["relative_path"]
    if not path.is_file():
        return [f"水印文件不存在：{path}"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != WATERMARK_BASELINE["sha256"]:
        errors.append("水印 SHA-256 与批准基线不一致")
    try:
        size = _read_png_size(path)
    except ValueError as exc:
        errors.append(f"水印格式无效：{exc}")
    else:
        if size != (WATERMARK_BASELINE["pixel_width"], WATERMARK_BASELINE["pixel_height"]):
            errors.append(f"水印像素尺寸错误：{size}")
    return errors


def validate_template_asset(skill_root: Path) -> list[str]:
    path = skill_root / TEMPLATE_BASELINE["relative_path"]
    if not path.is_file():
        return [f"Ghazanfar 模板文件不存在：{path}"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return [] if digest == TEMPLATE_BASELINE["sha256"] else ["Ghazanfar 模板 SHA-256 与批准基线不一致"]
