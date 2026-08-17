from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_ROOT / "scripts"


def _runtime_module():
    assert (SCRIPTS / "runtime_state.py").is_file(), "V4-3 runtime is not implemented"
    sys.path.insert(0, str(SCRIPTS))
    import runtime_state as rs

    return rs


def _validated_store(tmp_path: Path):
    rs = _runtime_module()
    store = rs.RunStateStore.initialize(
        tmp_path,
        run_id="run-v43",
        start="2026-08-17T12:00:00+08:00",
        end="2026-08-17T12:20:00+08:00",
    )
    store.register_mail("mail-1", body_sha256="a" * 64)
    for state in (
        "ID_FROZEN", "BODY_CACHED", "PROVISIONAL_GRADED", "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED", "WRITE_STARTED", "CLOSED",
    ):
        store.transition_mail("mail-1", state)
    store.register_gpt_job("gpt-1", "b" * 64, ["mail-1"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-1", state)
    store.register_report(
        "report-1", "entity-" + "c" * 32, "外销员版",
        source_mail_ids=["mail-1"], gpt_job_id="gpt-1",
    )
    for state in ("CUSTOMER_READY", "SNAPSHOT_FROZEN", "BUILT", "VALIDATED"):
        store.transition_report("report-1", state)
    store.record_report_artifact("report-1", filename="report.pdf", pdf_sha256="d" * 64)
    return rs, store


def _finish_delivery(store) -> Path:
    store.transition_report("report-1", "APPROVED_FOR_DELIVERY")
    receipt = {
        "status": "complete",
        "routes": {"sales": {"files": [{
            "report_id": "report-1", "filename": "report.pdf", "sha256": "d" * 64,
            "target_group": "sales", "status": "SEND_SUCCEEDED",
        }]}}
    }
    receipt_path = store.run_dir / "receipts" / "delivery_receipts.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    store.complete_delivery()
    brief_path = store.run_dir / "audits" / "run_brief.json"
    brief_path.write_text(json.dumps({
        "run_id": "run-v43", "status": "BRIEF_COMPLETED",
        "delivery_status": "DELIVERY_COMPLETE", "Y": 1, "X": 1,
    }), encoding="utf-8")
    return brief_path


def test_v43_skill_defines_machine_checked_tab_cleanup_gate() -> None:
    skill_path = SKILL_ROOT / "SKILL.md"
    assert skill_path.is_file(), "V4-3 production skill not implemented"
    skill = skill_path.read_text(encoding="utf-8")
    for phrase in (
        "TAB_CLOSURE", "DEDICATED_TABS_CLOSED", "用户原有标签不得关闭",
        "APPROVED_FOR_DELIVERY", "RUN_COMPLETE",
    ):
        assert phrase in skill


def test_complete_run_is_blocked_until_every_registered_dedicated_tab_is_closed(tmp_path: Path) -> None:
    rs, store = _validated_store(tmp_path)
    store.register_dedicated_tabs(okki_tab_id="okki-101", gpt_tab_id="gpt-202")

    with pytest.raises(rs.InvalidTransition, match="DEDICATED_TABS_CLOSED"):
        store.transition_report("report-1", "APPROVED_FOR_DELIVERY")
    assert store.database.expected_next_start() is None

    store.record_tab_closed("okki-101", close_result="CLOSED_AND_ABSENT")
    with pytest.raises(rs.InvalidTransition, match="DEDICATED_TABS_CLOSED"):
        store.transition_report("report-1", "APPROVED_FOR_DELIVERY")
    assert store.database.expected_next_start() is None

    store.record_tab_closed("gpt-202", close_result="CLOSED_AND_ABSENT")
    brief_path = _finish_delivery(store)
    result = store.complete_run(brief_path)
    assert result["run_completion_state"] == "RUN_COMPLETE"
    assert result["tab_closure_state"] == "DEDICATED_TABS_CLOSED"
    assert store.database.expected_next_start() == "2026-08-17T12:20:00+08:00"


def test_user_tabs_are_never_registered_as_cleanup_targets(tmp_path: Path) -> None:
    rs = _runtime_module()
    store = rs.RunStateStore.initialize(tmp_path, run_id="run-v43", start="s", end="e")
    store.register_dedicated_tabs(okki_tab_id="okki-101", gpt_tab_id=None)
    cleanup = store.read_ledger()["tab_closure"]
    assert cleanup["required_tab_ids"] == ["okki-101"]
    assert "user-tab-999" not in cleanup["required_tab_ids"]
