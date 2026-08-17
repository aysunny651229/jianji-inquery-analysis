#!/usr/bin/env python3
"""Behavior tests for V4-3 resumable runtime state."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from runtime_state import (
    InvalidTransition,
    LeaseLockStore,
    LockBusy,
    RunStateStore,
    gpt_poll_interval_seconds,
)


def _close_dedicated_tabs(store: RunStateStore) -> None:
    store.register_dedicated_tabs(okki_tab_id="okki-tab", gpt_tab_id="gpt-tab")
    store.record_tab_closed("okki-tab", close_result="CLOSED_AND_ABSENT")
    store.record_tab_closed("gpt-tab", close_result="CLOSED_AND_ABSENT")


def test_initialize_run_creates_lean_standard_artifacts(tmp_path: Path) -> None:
    store = RunStateStore.initialize(
        tmp_path,
        run_id="OKKI-V42-20260816-102000-104000",
        start="2026-08-16T10:20:00+08:00",
        end="2026-08-16T10:40:00+08:00",
    )

    assert store.ledger_path.exists()
    assert not (store.run_dir / "run_status.json").exists()
    assert not (store.run_dir / "RUN_OUTPUT_MANIFEST.json").exists()
    assert not (tmp_path / "window_cursor.json").exists()
    assert (store.run_dir / "snapshots").is_dir()
    assert (store.run_dir / "private" / "gpt-part3").is_dir()
    assert (store.run_dir / "audits").is_dir()
    assert (store.run_dir / "receipts" / "delivery_receipts.json").exists()

    ledger = json.loads(store.ledger_path.read_text(encoding="utf-8"))
    assert ledger["run_id"] == "OKKI-V42-20260816-102000-104000"
    assert ledger["window"] == {
        "start": "2026-08-16T10:20:00+08:00",
        "end": "2026-08-16T10:40:00+08:00",
    }


def test_mail_transition_rejects_skipping_write_intent(tmp_path: Path) -> None:
    store = RunStateStore.initialize(
        tmp_path,
        run_id="r1",
        start="2026-08-16T10:20:00+08:00",
        end="2026-08-16T10:40:00+08:00",
    )
    store.register_mail("mail-a")
    store.transition_mail("mail-a", "ID_FROZEN")
    store.transition_mail("mail-a", "BODY_CACHED")
    store.transition_mail("mail-a", "PROVISIONAL_GRADED")
    store.transition_mail("mail-a", "FINAL_GRADE_READY")

    with pytest.raises(InvalidTransition):
        store.transition_mail("mail-a", "WRITE_STARTED")


def test_unknown_write_result_resumes_with_read_only_verification(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r2", start="s", end="e")
    store.register_mail("mail-b")
    for state in (
        "ID_FROZEN",
        "BODY_CACHED",
        "PROVISIONAL_GRADED",
        "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED",
        "WRITE_STARTED",
        "WRITE_UNKNOWN",
    ):
        store.transition_mail("mail-b", state)

    assert store.next_mail_action("mail-b") == "VERIFY_CURRENT_STATE_BY_STABLE_ID"


def test_gpt_polling_is_fast_for_typical_short_answers_then_backs_off() -> None:
    assert gpt_poll_interval_seconds(0) == 3
    assert gpt_poll_interval_seconds(14.9) == 3
    assert gpt_poll_interval_seconds(15) == 5
    assert gpt_poll_interval_seconds(59.9) == 5
    assert gpt_poll_interval_seconds(60) == 15
    assert gpt_poll_interval_seconds(900) == 15


def test_gpt_submission_is_idempotent_by_job_and_prompt_hash(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r3", start="s", end="e")
    first = store.register_gpt_job("g1", "a" * 64, ["mail-a"])
    second = store.register_gpt_job("g1", "a" * 64, ["mail-a"])

    assert first == second
    assert len(store.read_ledger()["gpt_jobs"]) == 1

    with pytest.raises(ValueError):
        store.register_gpt_job("g1", "b" * 64, ["mail-a"])


def test_database_cursor_rejects_gap_and_overlap(tmp_path: Path) -> None:
    database = RunStateStore.initialize(
        tmp_path, run_id="r1", start="2026-08-16T10:00:00+08:00",
        end="2026-08-16T10:20:00+08:00",
    ).database
    database.update_run(
        "r1", mail_closure_state="CLOSED", run_completion_state="RUN_COMPLETE",
        delivery_status="DELIVERY_COMPLETE", brief_status="BRIEF_COMPLETED",
        cursor_committed=True,
    )
    assert database.expected_next_start() == "2026-08-16T10:20:00+08:00"
    with pytest.raises(ValueError, match="gap"):
        database.assert_next_start("2026-08-16T10:25:00+08:00")
    with pytest.raises(ValueError, match="overlap"):
        database.assert_next_start("2026-08-16T10:15:00+08:00")


def test_lease_lock_blocks_second_owner_and_requires_safe_expired_takeover(tmp_path: Path) -> None:
    lock = LeaseLockStore(tmp_path / "runtime.lock.json")
    first = lock.acquire(
        owner="scanner-1",
        process_id=101,
        now="2026-08-16T10:00:00+08:00",
        lease_seconds=300,
    )

    with pytest.raises(LockBusy):
        lock.acquire(
            owner="scanner-2",
            process_id=202,
            now="2026-08-16T10:01:00+08:00",
            lease_seconds=300,
        )

    with pytest.raises(LockBusy, match="confirmation"):
        lock.acquire(
            owner="scanner-2",
            process_id=202,
            now="2026-08-16T10:06:00+08:00",
            lease_seconds=300,
        )

    second = lock.acquire(
        owner="scanner-2",
        process_id=202,
        now="2026-08-16T10:06:00+08:00",
        lease_seconds=300,
        expired_owner_confirmed_absent=True,
    )
    assert second["owner"] == "scanner-2"
    assert second["token"] != first["token"]


def test_generating_gpt_job_can_yield_browser_after_checkpoint(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r4", start="s", end="e")
    store.register_gpt_job("g1", "a" * 64, ["mail-a"])
    store.transition_gpt("g1", "SUBMITTED")
    store.transition_gpt("g1", "GENERATING")

    assert store.checkpoint_gpt_and_release_browser("g1") is True
    assert store.read_ledger()["gpt_jobs"]["g1"]["browser_lock_held"] is False


def test_report_state_requires_snapshot_before_build(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r5", start="s", end="e")
    store.register_mail("mail-a")
    for state in (
        "ID_FROZEN", "BODY_CACHED", "PROVISIONAL_GRADED", "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED", "WRITE_STARTED", "CLOSED",
    ):
        store.transition_mail("mail-a", state)
    store.register_gpt_job("g1", "a" * 64, ["mail-a"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("g1", state)
    first = store.register_report(
        "report-1", "entity-" + "a" * 32, "外销员版",
        source_mail_ids=["mail-a"], gpt_job_id="g1",
    )
    second = store.register_report(
        "report-1", "entity-" + "a" * 32, "外销员版",
        source_mail_ids=["mail-a"], gpt_job_id="g1",
    )
    assert first == second

    store.transition_report("report-1", "CUSTOMER_READY")
    with pytest.raises(InvalidTransition):
        store.transition_report("report-1", "BUILT")

    _close_dedicated_tabs(store)
    for state in ("SNAPSHOT_FROZEN", "BUILT", "VALIDATED", "APPROVED_FOR_DELIVERY"):
        store.transition_report("report-1", state)
    assert store.read_ledger()["reports"]["report-1"]["state"] == "APPROVED_FOR_DELIVERY"
    assert store.read_ledger()["reports"]["report-1"]["state"] == "APPROVED_FOR_DELIVERY"


def test_derived_status_tracks_mail_completion_and_pending_counts(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r6", start="s", end="e")
    store.register_mail("mail-a")
    store.register_mail("mail-b")
    for state in (
        "ID_FROZEN",
        "BODY_CACHED",
        "PROVISIONAL_GRADED",
        "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED",
        "WRITE_STARTED",
        "CLOSED",
    ):
        store.transition_mail("mail-a", state)
    store.transition_mail("mail-b", "HUMAN_REVIEW")

    status = store.status_summary()
    assert status["Y"] == 2
    assert status["X"] == 1
    assert status["pending"] == 1
    assert status["mail_closure_state"] == "PARTIAL_CLOSED"
    assert status["run_completion_state"] == "MAIL_PROCESSING"


def test_mail_closed_is_not_the_same_as_run_complete(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r7", start="s", end="e")
    store.register_mail("mail-a")
    for state in (
        "ID_FROZEN",
        "BODY_CACHED",
        "PROVISIONAL_GRADED",
        "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED",
        "WRITE_STARTED",
        "CLOSED",
    ):
        store.transition_mail("mail-a", state)

    status = store.status_summary()
    assert status["mail_closure_state"] == "CLOSED"
    assert status["run_completion_state"] == "MAIL_CLOSED"
    assert status["run_state"] != "CLOSED"


def test_completed_delivery_waits_for_brief_before_run_complete(tmp_path: Path) -> None:
    store = RunStateStore.initialize(
        tmp_path,
        run_id="r8",
        start="2026-08-17T10:00:00+08:00",
        end="2026-08-17T10:20:00+08:00",
    )
    store.register_mail("mail-a")
    for state in (
        "ID_FROZEN", "BODY_CACHED", "PROVISIONAL_GRADED", "FINAL_GRADE_READY",
        "WRITE_INTENT_SAVED", "WRITE_STARTED", "CLOSED",
    ):
        store.transition_mail("mail-a", state)
    store.register_gpt_job("g1", "a" * 64, ["mail-a"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("g1", state)
    store.register_report(
        "report-1", "entity-" + "a" * 32, "外销员版",
        source_mail_ids=["mail-a"], gpt_job_id="g1",
    )
    _close_dedicated_tabs(store)
    for state in (
        "CUSTOMER_READY", "SNAPSHOT_FROZEN", "BUILT", "VALIDATED",
        "APPROVED_FOR_DELIVERY",
    ):
        store.transition_report("report-1", state)
    store.record_report_artifact("report-1", filename="a.pdf", pdf_sha256="b" * 64)
    receipt = {
        "status": "complete",
        "routes": {"group_1": {"files": [{
            "report_id": "report-1", "filename": "a.pdf", "sha256": "b" * 64,
            "target_group": "group_1", "status": "SEND_SUCCEEDED",
        }]}},
    }
    receipt_path = store.run_dir / "receipts" / "delivery_receipts.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    result = store.complete_delivery()

    assert result["run_completion_state"] == "DELIVERY_COMPLETE"
    assert store.read_ledger()["reports"]["report-1"]["state"] == "DELIVERED"
    assert store.database.expected_next_start() is None
