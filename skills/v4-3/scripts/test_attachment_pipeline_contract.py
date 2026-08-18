from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

spec = importlib.util.spec_from_file_location("runtime_state", SCRIPTS / "runtime_state.py")
runtime_state = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(runtime_state)
RunStateStore = runtime_state.RunStateStore
InvalidTransition = runtime_state.InvalidTransition


def _close_mail(store: RunStateStore, mail_id: str) -> None:
    for state in (
        "ID_FROZEN",
        "BODY_CACHED",
        "PROVISIONAL_GRADED",
        "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED",
        "WRITE_STARTED",
        "CLOSED",
    ):
        store.transition_mail(mail_id, state)


def test_attachment_jobs_are_resumable_without_adding_a_sixth_table(tmp_path: Path) -> None:
    store = RunStateStore.initialize(
        tmp_path,
        run_id="attachment-run",
        start="2026-08-18T12:00:00+08:00",
        end="2026-08-18T14:00:00+08:00",
    )
    store.register_mail("mail-1", "a" * 64)

    first = store.register_attachment_job(
        "attachment-mail-1-001",
        source_mail_id="mail-1",
        ordinal=1,
        original_filename="technical-specification.pdf",
        media_type="application/pdf",
        source_sha256="b" * 64,
    )
    assert first["state"] == "DISCOVERED"
    assert first["job_type"] == "ATTACHMENT_TRANSLATION"

    for state in (
        "SAFETY_CHECKED",
        "DOWNLOADED",
        "EXTRACTED",
        "TRANSLATED",
        "REDACTED",
        "RENDERED",
        "VALIDATED",
    ):
        store.transition_attachment("attachment-mail-1-001", state)

    ledger = store.read_ledger()
    assert ledger["attachment_jobs"]["attachment-mail-1-001"]["state"] == "VALIDATED"

    with sqlite3.connect(tmp_path / "v42_mail_index.sqlite3") as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert tables == {"runs", "mails", "background_jobs", "reports", "deliveries"}
        row = connection.execute(
            "SELECT job_type,state FROM background_jobs WHERE run_id=? AND job_id=?",
            ("attachment-run", "attachment-mail-1-001"),
        ).fetchone()
        assert row == ("ATTACHMENT_TRANSLATION", "VALIDATED")


def test_supply_attachment_bundle_waits_for_every_safe_attachment(tmp_path: Path) -> None:
    store = RunStateStore.initialize(
        tmp_path,
        run_id="bundle-run",
        start="2026-08-18T12:00:00+08:00",
        end="2026-08-18T14:00:00+08:00",
    )
    store.register_mail("mail-2", "c" * 64)
    _close_mail(store, "mail-2")
    for ordinal, filename in ((1, "scan.pdf"), (2, "scope.docx")):
        store.register_attachment_job(
            f"attachment-mail-2-{ordinal:03d}",
            source_mail_id="mail-2",
            ordinal=ordinal,
            original_filename=filename,
            media_type="application/pdf" if ordinal == 1 else "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            source_sha256=("d" if ordinal == 1 else "e") * 64,
        )

    store.register_gpt_job("gpt-mail-2", "f" * 64, ["mail-2"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-mail-2", state)
    store.register_report(
        "supply-report-1",
        "entity-test",
        "供应链技术版",
        source_mail_ids=["mail-2"],
        gpt_job_id="gpt-mail-2",
    )

    store.register_report(
        "attachment-bundle-1",
        "entity-test",
        "供应链附件合并件",
        source_mail_ids=["mail-2"],
        attachment_job_ids=["attachment-mail-2-001", "attachment-mail-2-002"],
        paired_report_id="supply-report-1",
    )

    try:
        store.transition_report("attachment-bundle-1", "CUSTOMER_READY")
    except InvalidTransition as exc:
        assert "attachment" in str(exc).lower()
    else:
        raise AssertionError("an incomplete attachment must block the bundle")

    for job_id in ("attachment-mail-2-001", "attachment-mail-2-002"):
        for state in (
            "SAFETY_CHECKED",
            "DOWNLOADED",
            "EXTRACTED",
            "TRANSLATED",
            "REDACTED",
            "RENDERED",
            "VALIDATED",
        ):
            store.transition_attachment(job_id, state)

    result = store.transition_report("attachment-bundle-1", "CUSTOMER_READY")
    assert result["state"] == "CUSTOMER_READY"
    assert result["artifact_kind"] == "ATTACHMENT_BUNDLE"


def test_skill_contract_defines_attachment_stage_privacy_and_delivery_bundle() -> None:
    main = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    attachment = (ROOT / "references" / "attachment-processing.md").read_text(encoding="utf-8")
    stability = (ROOT / "references" / "stability-and-efficiency.md").read_text(encoding="utf-8")
    delivery_script = Path(r"E:\建机询盘评级\deliver_v42_run_wecom.py").read_text(encoding="utf-8")

    required_main = (
        "ATTACHMENT_QUEUE",
        "供应链附件合并件",
        "附件中文翻译",
        "逐文件均为 `SEND_SUCCEEDED`",
        "外销员群不发送附件",
        "不增加第六张表",
    )
    for marker in required_main:
        assert marker in main

    required_reference = (
        "DISCOVERED → SAFETY_CHECKED → DOWNLOADED → EXTRACTED → TRANSLATED → REDACTED → RENDERED → VALIDATED",
        "PDF、Word、图片、DWG",
        "压缩文件",
        "translate-cad-drawings",
        "电子邮箱",
        "客户官网",
        "原附件数量",
        "输出页数",
        "16GB",
        "最多一个附件处理作业",
    )
    for marker in required_reference:
        assert marker in attachment

    assert "附件处理" in stability
    assert "供应链主报告与附件合并件" in stability
    assert "attachment_bundle_required" in delivery_script
    assert "ATTACHMENT_ROUTE_MISMATCH" in delivery_script
    assert "ATTACHMENT_ROUTED_TO_SALES" in delivery_script


def test_delivery_requires_attachment_bundle_and_supply_report_in_same_group(tmp_path: Path) -> None:
    store = RunStateStore.initialize(
        tmp_path,
        run_id="delivery-run",
        start="2026-08-18T12:00:00+08:00",
        end="2026-08-18T14:00:00+08:00",
    )
    store.register_mail("mail-3", "1" * 64)
    _close_mail(store, "mail-3")
    store.register_gpt_job("gpt-mail-3", "2" * 64, ["mail-3"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-mail-3", state)
    store.register_attachment_job(
        "attachment-mail-3-001",
        source_mail_id="mail-3",
        ordinal=1,
        original_filename="drawing.pdf",
        media_type="application/pdf",
        source_sha256="3" * 64,
    )
    for state in (
        "SAFETY_CHECKED", "DOWNLOADED", "EXTRACTED", "TRANSLATED",
        "REDACTED", "RENDERED", "VALIDATED",
    ):
        store.transition_attachment("attachment-mail-3-001", state)

    store.register_report(
        "supply-report-3", "entity-test", "供应链技术版",
        source_mail_ids=["mail-3"], gpt_job_id="gpt-mail-3",
    )
    store.register_report(
        "attachment-bundle-3", "entity-test", "供应链附件合并件",
        source_mail_ids=["mail-3"],
        attachment_job_ids=["attachment-mail-3-001"],
        paired_report_id="supply-report-3",
    )
    for report_id in ("supply-report-3", "attachment-bundle-3"):
        for state in (
            "CUSTOMER_READY", "SNAPSHOT_FROZEN", "BUILT", "VALIDATED",
            "APPROVED_FOR_DELIVERY",
        ):
            store.transition_report(report_id, state)

    artifacts = {
        "supply-report-3": ("TEST_A_询盘分析报告_供应链技术版_20260818.pdf", "4" * 64),
        "attachment-bundle-3": ("TEST_A_询盘附件中文翻译_供应链版_20260818.pdf", "5" * 64),
    }
    for report_id, (filename, digest) in artifacts.items():
        store.record_report_artifact(report_id, filename=filename, pdf_sha256=digest)

    receipt_path = store.run_dir / "receipts" / "delivery_receipts.json"

    def write_receipt(bundle_group: str) -> None:
        routes = {
            "group_1": {
                "files": [
                    {
                        "report_id": "supply-report-3",
                        "filename": artifacts["supply-report-3"][0],
                        "sha256": artifacts["supply-report-3"][1],
                        "status": "SEND_SUCCEEDED",
                    }
                ]
            }
        }
        routes.setdefault(bundle_group, {"files": []})["files"].append(
            {
                "report_id": "attachment-bundle-3",
                "filename": artifacts["attachment-bundle-3"][0],
                "sha256": artifacts["attachment-bundle-3"][1],
                "status": "SEND_SUCCEEDED",
            }
        )
        receipt_path.write_text(
            json.dumps(
                {
                    "status": "complete",
                    "routes": routes,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    write_receipt("group_2")
    try:
        store.complete_delivery()
    except ValueError as exc:
        assert "same" in str(exc).lower() or "route" in str(exc).lower()
    else:
        raise AssertionError("a mismatched supply route must block delivery completion")

    write_receipt("group_1")
    result = store.complete_delivery()
    assert result["run_completion_state"] == "DELIVERY_COMPLETE"
