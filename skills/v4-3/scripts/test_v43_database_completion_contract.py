#!/usr/bin/env python3
"""Acceptance tests for V4-3 cross-run deduplication and true completion."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import runtime_state as rs


def _database_class():
    assert hasattr(rs, "WorkflowDatabase"), "V4-2 must provide a SQLite workflow database"
    return rs.WorkflowDatabase


def _close_mail(store: rs.RunStateStore, mail_id: str) -> None:
    store.register_mail(mail_id, body_sha256="a" * 64)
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


def test_sqlite_database_classifies_mail_across_run_ids(tmp_path: Path) -> None:
    database = _database_class()(tmp_path / "v42_mail_index.sqlite3")
    database.register_run("run-1", "2026-08-17T00:00:00+08:00", "2026-08-17T00:20:00+08:00")
    assert database.lookup_mail("mail-1")["classification"] == "NEW"

    database.upsert_mail(
        run_id="run-1",
        mail_id="mail-1",
        body_sha256="a" * 64,
        mail_state="CLOSED",
    )
    result = database.lookup_mail("mail-1")
    assert result["classification"] == "PROCESSED"
    assert result["mail_id"] == "mail-1"
    assert result["read_status"] == "READ"
    assert result["background_status"] == "NOT_REQUIRED"
    assert result["report_status"] == "NOT_REQUIRED"
    assert result["wecom_status"] == "NOT_REQUIRED"
    assert result["processing_status"] == "COMPLETED"


def test_database_has_exactly_five_metadata_tables(tmp_path: Path) -> None:
    import sqlite3

    database = _database_class()(tmp_path / "v42_mail_index.sqlite3")
    with sqlite3.connect(database.path) as connection:
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert tables == {"runs", "mails", "background_jobs", "reports", "deliveries"}

    with sqlite3.connect(database.path) as connection:
        report_columns = {row[1] for row in connection.execute("PRAGMA table_info(reports)")}
        background_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(background_jobs)")
        }
    assert {"report_name", "report_path", "audience", "state", "source_mail_ids"} <= report_columns
    assert "pdf_content" not in report_columns
    assert "response_content" not in background_columns


def test_five_table_lookup_returns_background_report_and_delivery_metadata(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(tmp_path, run_id="run-1", start="s", end="e")
    _close_mail(store, "mail-1")
    store.register_gpt_job("gpt-1", "a" * 64, ["mail-1"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-1", state)
    store.register_report(
        "report-1", "entity-" + "a" * 32, "外销员版",
        source_mail_ids=["mail-1"], gpt_job_id="gpt-1",
    )
    for state in ("CUSTOMER_READY", "SNAPSHOT_FROZEN", "BUILT", "VALIDATED"):
        store.transition_report("report-1", state)
    store.record_report_artifact(
        "report-1", filename="Customer_A_询盘分析报告_外销员版_20260817.pdf",
        pdf_sha256="b" * 64,
    )

    lookup = store.lookup_mail("mail-1")
    assert lookup["background_status"] == "COMPLETED"
    assert lookup["report_status"] == "COMPLETED"
    assert lookup["report_paths"] == [
        str((store.run_dir / "Customer_A_询盘分析报告_外销员版_20260817.pdf").resolve())
    ]
    assert lookup["wecom_status"] == "NOT_PUSHED"


def test_database_replaces_redundant_status_manifest_and_cursor_files(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(
        tmp_path,
        run_id="run-lean",
        start="2026-08-17T12:00:00+08:00",
        end="2026-08-17T12:20:00+08:00",
    )
    assert not (store.run_dir / "run_status.json").exists()
    assert not (store.run_dir / "RUN_OUTPUT_MANIFEST.json").exists()
    assert not (tmp_path / "window_cursor.json").exists()
    assert store.status_summary()["run_completion_state"] == "NEW"


def test_run_store_updates_global_mail_lookup(tmp_path: Path) -> None:
    first = rs.RunStateStore.initialize(
        tmp_path,
        run_id="run-1",
        start="2026-08-17T00:00:00+08:00",
        end="2026-08-17T00:20:00+08:00",
    )
    _close_mail(first, "mail-1")
    lookup = first.lookup_mail("mail-1")
    assert lookup["classification"] == "PROCESSED"
    assert lookup["run_id"] == "run-1"
    assert lookup["background_status"] == "NOT_REQUIRED"
    assert lookup["report_status"] == "NOT_REQUIRED"
    assert lookup["wecom_status"] == "NOT_REQUIRED"


def test_customer_report_cannot_build_before_linked_gpt_is_captured(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(
        tmp_path,
        run_id="run-1",
        start="2026-08-17T00:00:00+08:00",
        end="2026-08-17T00:20:00+08:00",
    )
    _close_mail(store, "mail-1")
    store.register_gpt_job("gpt-1", "a" * 64, ["mail-1"])
    store.register_report(
        "report-1",
        "entity-" + "a" * 32,
        "外销员版",
        source_mail_ids=["mail-1"],
        gpt_job_id="gpt-1",
    )
    store.transition_report("report-1", "CUSTOMER_READY")

    with pytest.raises(rs.InvalidTransition, match="CAPTURED"):
        store.transition_report("report-1", "SNAPSHOT_FROZEN")

    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-1", state)
    store.transition_report("report-1", "SNAPSHOT_FROZEN")
    assert store.read_ledger()["reports"]["report-1"]["state"] == "SNAPSHOT_FROZEN"


def test_mail_report_status_requires_both_audiences_to_reach_terminal_state(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(tmp_path, run_id="run-1", start="s", end="e")
    _close_mail(store, "mail-1")
    store.register_gpt_job("gpt-1", "a" * 64, ["mail-1"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-1", state)
    for report_id, audience in (("sales", "外销员版"), ("supply", "供应链技术版")):
        store.register_report(
            report_id,
            "entity-" + "a" * 32,
            audience,
            source_mail_ids=["mail-1"],
            gpt_job_id="gpt-1",
        )
        for state in ("CUSTOMER_READY", "SNAPSHOT_FROZEN", "BUILT", "VALIDATED"):
            store.transition_report(report_id, state)
    store.transition_report("sales", "APPROVED_FOR_DELIVERY")
    store.transition_report("sales", "DELIVERED")

    lookup = store.lookup_mail("mail-1")
    assert lookup["report_status"] == "COMPLETED"
    assert lookup["wecom_status"] == "NOT_PUSHED"


def test_any_required_gpt_state_before_captured_blocks_run_completion(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(tmp_path, run_id="run-1", start="s", end="e")
    _close_mail(store, "mail-1")
    store.register_gpt_job("gpt-1", "a" * 64, ["mail-1"])

    first_status = store.status_summary()
    assert first_status["run_completion_state"] == "GPT_PENDING"
    assert first_status["pending"] == 1
    store.transition_gpt("gpt-1", "SUBMITTED")
    assert store.status_summary()["run_completion_state"] == "GPT_PENDING"
    store.transition_gpt("gpt-1", "GENERATING")
    assert store.status_summary()["run_completion_state"] == "GPT_PENDING"


def test_delivery_alone_is_not_run_complete_until_brief_is_completed(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(
        tmp_path,
        run_id="run-1",
        start="2026-08-17T00:00:00+08:00",
        end="2026-08-17T00:20:00+08:00",
    )
    _close_mail(store, "mail-1")
    store.register_gpt_job("gpt-1", "a" * 64, ["mail-1"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-1", state)
    store.register_report(
        "report-1",
        "entity-" + "a" * 32,
        "外销员版",
        source_mail_ids=["mail-1"],
        gpt_job_id="gpt-1",
    )
    for state in (
        "CUSTOMER_READY",
        "SNAPSHOT_FROZEN",
        "BUILT",
        "VALIDATED",
        "APPROVED_FOR_DELIVERY",
    ):
        store.transition_report("report-1", state)
    pdf_hash = "b" * 64
    store.record_report_artifact("report-1", filename="report.pdf", pdf_sha256=pdf_hash)
    receipt = {
        "status": "complete",
        "routes": {
            "group_1": {
                "files": [
                    {
                        "report_id": "report-1",
                        "filename": "report.pdf",
                        "sha256": pdf_hash,
                        "target_group": "group_1",
                        "status": "SEND_SUCCEEDED",
                    }
                ]
            }
        },
    }
    (store.run_dir / "receipts" / "delivery_receipts.json").write_text(
        json.dumps(receipt), encoding="utf-8"
    )

    after_delivery = store.complete_delivery()
    assert after_delivery["run_completion_state"] == "DELIVERY_COMPLETE"
    assert store.database.expected_next_start() is None

    brief_path = store.run_dir / "audits" / "run_brief.json"
    brief = {
        "run_id": "run-1",
        "status": "BRIEF_COMPLETED",
        "delivery_status": "DELIVERY_COMPLETE",
        "Y": 1,
        "X": 1,
    }
    brief_path.write_text(json.dumps(brief, ensure_ascii=False), encoding="utf-8")
    result = store.complete_run(brief_path)
    assert result["run_completion_state"] == "RUN_COMPLETE"
    assert result["brief_status"] == "BRIEF_COMPLETED"
    assert store.database.expected_next_start() == "2026-08-17T00:20:00+08:00"


def test_explicit_no_delivery_never_claims_run_complete(tmp_path: Path) -> None:
    store = rs.RunStateStore.initialize(
        tmp_path,
        run_id="run-1",
        start="2026-08-17T00:00:00+08:00",
        end="2026-08-17T00:20:00+08:00",
    )
    _close_mail(store, "mail-1")
    store.register_gpt_job("gpt-1", "a" * 64, ["mail-1"])
    for state in ("SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        store.transition_gpt("gpt-1", state)
    store.register_report(
        "report-1",
        "entity-" + "a" * 32,
        "外销员版",
        source_mail_ids=["mail-1"],
        gpt_job_id="gpt-1",
    )
    for state in ("CUSTOMER_READY", "SNAPSHOT_FROZEN", "BUILT", "VALIDATED"):
        store.transition_report("report-1", state)

    result = store.complete_without_delivery("user requested report-only preview")
    assert result["run_completion_state"] != "RUN_COMPLETE"
    assert store.database.expected_next_start() is None


def test_preflight_returns_earliest_incomplete_run_from_database(tmp_path: Path) -> None:
    database = _database_class()(tmp_path / "v42_mail_index.sqlite3")
    database.register_run("run-old", "2026-08-17T00:00:00+08:00", "2026-08-17T00:20:00+08:00")
    database.register_run("run-new", "2026-08-17T00:20:00+08:00", "2026-08-17T00:40:00+08:00")
    result = database.previous_run_gate()
    assert result["ready"] is False
    assert result["run_id"] == "run-old"


def test_bootstrap_imports_historical_mail_background_report_and_delivery(tmp_path: Path) -> None:
    run_dir = tmp_path / "legacy-run"
    (run_dir / "snapshots").mkdir(parents=True)
    (run_dir / "receipts").mkdir(parents=True)
    ledger = {
        "schema_version": "4.2-runtime-1",
        "run_id": "legacy-run",
        "window": {"start": "2026-08-16T00:00:00+08:00", "end": "2026-08-16T00:20:00+08:00"},
        "mails": {"mail-1": {"state": "CLOSED", "body_sha256": "a" * 64}},
        "gpt_jobs": {"gpt-1": {"state": "CAPTURED", "prompt_sha256": "b" * 64, "source_mail_ids": ["mail-1"]}},
        "reports": {
            "report-1": {"state": "DELIVERED", "client_key": "entity-legacy-name", "audience": "外销员版"},
            "legacy-marker": "ignore-non-object-report-record",
        },
    }
    (run_dir / "run_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    snapshot = {"client_key": "entity-" + "c" * 32, "source_mail_ids": ["mail-1"]}
    (run_dir / "snapshots" / "client.json").write_text(json.dumps(snapshot), encoding="utf-8")
    source = {"clients": [{"mail_id": "mail-1", "company": "Example Cement", "alias": "EXAM"}]}
    (run_dir / "report_source_data.json").write_text(json.dumps(source), encoding="utf-8")
    render_manifest = {"reports": [{"file": str(run_dir / "Example Cement_A_询盘分析报告_外销员版_20260817.pdf"), "audience": "外销员版"}]}
    (run_dir / "run_manifest.json").write_text(json.dumps(render_manifest), encoding="utf-8")
    receipt = {"status": "complete", "routes": {"group_1": {"files": [{"status": "SEND_SUCCEEDED"}]}}}
    (run_dir / "receipts" / "delivery_receipts.json").write_text(json.dumps(receipt), encoding="utf-8")

    database = _database_class()(tmp_path / "v42_mail_index.sqlite3")
    result = database.bootstrap_from_runs_root(tmp_path)
    lookup = database.lookup_mail("mail-1")
    assert result["imported_runs"] == 1
    assert lookup["classification"] == "PROCESSED"
    assert lookup["background_status"] == "COMPLETED"
    assert lookup["report_status"] == "COMPLETED"
    assert lookup["wecom_status"] == "PUSHED"


def test_bootstrap_does_not_duplicate_manifest_file_already_tracked_by_report_id(tmp_path: Path) -> None:
    run_dir = tmp_path / "managed-complete-run"
    (run_dir / "receipts").mkdir(parents=True)
    report_name = "Example Cement_A_询盘分析报告_外销员版_20260817.pdf"
    report_path = run_dir / report_name
    ledger = {
        "schema_version": "4.3-runtime-1",
        "run_id": "managed-complete-run",
        "window": {"start": "2026-08-17T00:00:00+08:00", "end": "2026-08-17T00:20:00+08:00"},
        "mails": {"mail-1": {"state": "CLOSED", "body_sha256": "a" * 64}},
        "gpt_jobs": {},
        "reports": {
            "report-1": {
                "state": "DELIVERED",
                "source_mail_ids": ["mail-1"],
                "client_key": "entity-example",
                "audience": "外销员版",
                "filename": report_name,
                "pdf_path": str(report_path),
                "pdf_sha256": "b" * 64,
            }
        },
    }
    (run_dir / "run_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    source = {"clients": [{"mail_id": "mail-1", "company": "Example Cement", "alias": "EXAM"}]}
    (run_dir / "report_source_data.json").write_text(json.dumps(source), encoding="utf-8")
    manifest = {"reports": [{"file": str(report_path), "audience": "外销员版", "sha256": "b" * 64}]}
    (run_dir / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    receipt = {
        "status": "complete",
        "routes": {
            "sales": {
                "files": [
                    {
                        "filename": report_name,
                        "status": "SEND_SUCCEEDED",
                        "delivery_id": "delivery-1",
                    }
                ]
            }
        },
    }
    (run_dir / "receipts" / "delivery_receipts.json").write_text(
        json.dumps(receipt), encoding="utf-8"
    )

    database = _database_class()(tmp_path / "v42_mail_index.sqlite3")
    database.bootstrap_from_runs_root(tmp_path)
    with database._connect() as connection:
        report_ids = [
            row["report_id"]
            for row in connection.execute(
                "SELECT report_id FROM reports WHERE run_id=? ORDER BY report_id",
                ("managed-complete-run",),
            ).fetchall()
        ]
    assert report_ids == ["report-1"]


def test_bootstrap_never_grandfathers_a_database_managed_incomplete_run(tmp_path: Path) -> None:
    database = _database_class()(tmp_path / "v42_mail_index.sqlite3")
    database.register_run("managed-run", "2026-08-17T00:00:00+08:00", "2026-08-17T00:20:00+08:00")
    run_dir = tmp_path / "managed-run"
    run_dir.mkdir()
    ledger = {
        "schema_version": "4.2-runtime-1",
        "run_id": "managed-run",
        "window": {"start": "2026-08-17T00:00:00+08:00", "end": "2026-08-17T00:20:00+08:00"},
        "mails": {},
        "gpt_jobs": {},
        "reports": {},
    }
    (run_dir / "run_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")

    database.bootstrap_from_runs_root(tmp_path)
    gate = database.previous_run_gate()
    assert gate["ready"] is False
    assert gate["run_id"] == "managed-run"
    assert gate["run_completion_state"] == "NEW"


def test_skill_text_makes_database_gpt_delivery_and_previous_gate_mandatory() -> None:
    skill = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
    for phrase in (
        "SQLite",
        "mail_id",
        "GPT_REQUIRED_FOR_PDF",
        "BRIEF_COMPLETED",
        "PREVIOUS_RUN_COMPLETION_GATE",
        "企业微信",
    ):
        assert phrase in skill


def test_wecom_delivery_finalizes_database_state_only_after_brief() -> None:
    delivery_script = Path(r"E:\建机询盘评级\deliver_v42_run_wecom.py").read_text(encoding="utf-8")
    assert '"complete-delivery"' in delivery_script
    assert '"complete-run"' in delivery_script
    assert "run_brief.json" in delivery_script
    assert '"BRIEF_COMPLETED"' in delivery_script
    assert '"report_id"' in delivery_script
