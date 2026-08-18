#!/usr/bin/env python3
"""Atomic, resumable state helpers for the browser-only V4-3 workflow.

This module never reads or writes OKKI and never sends WeCom messages.  It only
persists local orchestration facts so a visible-browser run can resume safely.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from state_db import WorkflowDatabase


class InvalidTransition(ValueError):
    """Raised when a persisted workflow state would skip a safety gate."""


class LockBusy(RuntimeError):
    """Raised when another live or unverified owner holds the runtime lease."""


MAIL_TRANSITIONS: dict[str, frozenset[str]] = {
    "DISCOVERED": frozenset({"ID_FROZEN", "HUMAN_REVIEW"}),
    "ID_FROZEN": frozenset({"BODY_CACHED", "HUMAN_REVIEW"}),
    "BODY_CACHED": frozenset({"PROVISIONAL_GRADED", "HUMAN_REVIEW"}),
    "PROVISIONAL_GRADED": frozenset({"FINAL_GRADE_READY", "HUMAN_REVIEW"}),
    "FINAL_GRADE_READY": frozenset(
        {"WRITE_INTENT_SAVED", "DELETE_INTENT_SAVED", "HUMAN_REVIEW"}
    ),
    "WRITE_INTENT_SAVED": frozenset({"WRITE_STARTED", "HUMAN_REVIEW"}),
    "WRITE_STARTED": frozenset({"CLOSED", "WRITE_UNKNOWN", "HUMAN_REVIEW"}),
    "WRITE_UNKNOWN": frozenset({"CLOSED", "HUMAN_REVIEW"}),
    "DELETE_INTENT_SAVED": frozenset({"DELETE_STARTED", "HUMAN_REVIEW"}),
    "DELETE_STARTED": frozenset({"CLOSED", "DELETE_UNKNOWN", "HUMAN_REVIEW"}),
    "DELETE_UNKNOWN": frozenset({"CLOSED", "HUMAN_REVIEW"}),
    "HUMAN_REVIEW": frozenset(),
    "CLOSED": frozenset(),
}

GPT_TRANSITIONS: dict[str, frozenset[str]] = {
    "READY_TO_SUBMIT": frozenset({"SUBMITTED", "PENDING"}),
    "SUBMITTED": frozenset({"GENERATING", "COPY_READY", "PENDING"}),
    "GENERATING": frozenset({"COPY_READY", "PENDING"}),
    "COPY_READY": frozenset({"CAPTURED", "PENDING"}),
    "CAPTURED": frozenset(),
    "PENDING": frozenset(),
}

ATTACHMENT_TRANSITIONS: dict[str, frozenset[str]] = {
    "DISCOVERED": frozenset(
        {"SAFETY_CHECKED", "EXCLUDED_COMPRESSED", "QUARANTINED", "PENDING"}
    ),
    "SAFETY_CHECKED": frozenset({"DOWNLOADED", "QUARANTINED", "PENDING"}),
    "DOWNLOADED": frozenset({"EXTRACTED", "PENDING"}),
    "EXTRACTED": frozenset({"TRANSLATED", "PENDING"}),
    "TRANSLATED": frozenset({"REDACTED", "PENDING"}),
    "REDACTED": frozenset({"RENDERED", "PENDING"}),
    "RENDERED": frozenset({"VALIDATED", "PENDING"}),
    "VALIDATED": frozenset(),
    "EXCLUDED_COMPRESSED": frozenset(),
    "QUARANTINED": frozenset(),
    "PENDING": frozenset(),
}

ATTACHMENT_NON_BLOCKING_TERMINAL = frozenset(
    {"VALIDATED", "EXCLUDED_COMPRESSED", "QUARANTINED"}
)

REPORT_TRANSITIONS: dict[str, frozenset[str]] = {
    "PLANNED": frozenset({"CUSTOMER_READY", "PENDING"}),
    "CUSTOMER_READY": frozenset({"SNAPSHOT_FROZEN", "PENDING"}),
    "SNAPSHOT_FROZEN": frozenset({"BUILT", "PENDING"}),
    "BUILT": frozenset({"VALIDATED", "PENDING"}),
    "VALIDATED": frozenset({"APPROVED_FOR_DELIVERY", "PENDING"}),
    "APPROVED_FOR_DELIVERY": frozenset({"DELIVERED", "PENDING"}),
    "DELIVERED": frozenset(),
    "PENDING": frozenset(),
}


def _atomic_write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _transition(
    item: dict[str, Any],
    target: str,
    contract: Mapping[str, frozenset[str]],
) -> bool:
    current = str(item["state"])
    if target == current:
        return False
    if target not in contract.get(current, frozenset()):
        raise InvalidTransition(f"invalid transition: {current} -> {target}")
    item["state"] = target
    item.setdefault("history", []).append(target)
    return True


def gpt_poll_interval_seconds(elapsed_seconds: float) -> int:
    """Return the canonical adaptive GPT polling interval."""
    if elapsed_seconds < 0:
        raise ValueError("elapsed_seconds must be non-negative")
    if elapsed_seconds < 15:
        return 3
    if elapsed_seconds < 60:
        return 5
    return 15


class RunStateStore:
    """Persist one V4-3 run using atomic UTF-8 JSON updates."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.ledger_path = run_dir / "run_ledger.json"
        self.database = WorkflowDatabase(run_dir.parent / "v42_mail_index.sqlite3")

    @classmethod
    def initialize(
        cls,
        runs_root: Path,
        *,
        run_id: str,
        start: str,
        end: str,
    ) -> "RunStateStore":
        run_dir = Path(runs_root) / run_id
        store = cls(run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        for relative in (
            "snapshots",
            "private/gpt-part3",
            "private/attachments",
            "audits",
            "receipts",
        ):
            (run_dir / relative).mkdir(parents=True, exist_ok=True)

        if not store.ledger_path.exists():
            store.database.register_run(run_id, start, end)
            _atomic_write_json(
                store.ledger_path,
                {
                    "schema_version": "4.3-runtime-1",
                    "run_id": run_id,
                    "window": {"start": start, "end": end},
                    "mails": {},
                    "gpt_jobs": {},
                    "attachment_jobs": {},
                    "reports": {},
                    "browser_page_gate": {
                        "policy": "DEDICATED_TABS_ONE_PER_ROLE",
                        "OKKI": "NOT_PREPARED",
                        "GPT": "NOT_PREPARED",
                    },
                    "metrics": {},
                },
            )
        else:
            ledger = store.read_ledger()
            expected = {"start": start, "end": end}
            if ledger.get("run_id") != run_id or ledger.get("window") != expected:
                raise ValueError("existing run identity or frozen window does not match")
            store.database.register_run(run_id, start, end)

        receipt_path = run_dir / "receipts" / "delivery_receipts.json"
        if not receipt_path.exists():
            _atomic_write_json(
                receipt_path,
                {"schema_version": "3.2", "run_id": run_id, "receipts": []},
            )
        return store

    def read_ledger(self) -> dict[str, Any]:
        ledger = _read_json(self.ledger_path)
        ledger.pop("tab_closure", None)
        ledger.setdefault("attachment_jobs", {})
        ledger.setdefault(
            "browser_page_gate",
            {
                "policy": "DEDICATED_TABS_ONE_PER_ROLE",
                "OKKI": "NOT_PREPARED",
                "GPT": "NOT_PREPARED",
            },
        )
        if ledger["browser_page_gate"].get("policy") == "EXISTING_TABS_ONLY":
            ledger["browser_page_gate"] = {
                "policy": "DEDICATED_TABS_ONE_PER_ROLE",
                "OKKI": "NOT_PREPARED",
                "GPT": "NOT_PREPARED",
            }
        return ledger

    def _write_ledger(self, ledger: Mapping[str, Any]) -> None:
        status = self._refresh_derived_artifacts(ledger)
        self.database.sync_ledger(ledger, run_status=status)
        _atomic_write_json(self.ledger_path, ledger)

    def _refresh_derived_artifacts(self, ledger: Mapping[str, Any]) -> dict[str, Any]:
        mails = ledger.get("mails", {})
        gpt_jobs = ledger.get("gpt_jobs", {})
        attachment_jobs = ledger.get("attachment_jobs", {})
        reports = ledger.get("reports", {})
        y_count = len(mails)
        x_count = sum(1 for item in mails.values() if item.get("state") == "CLOSED")
        pending_mail_states = {"WRITE_UNKNOWN", "DELETE_UNKNOWN", "HUMAN_REVIEW"}
        pending_count = sum(1 for item in mails.values() if item.get("state") in pending_mail_states)
        pending_count += sum(1 for item in reports.values() if item.get("state") == "PENDING")
        if y_count == 0 and not reports:
            mail_closure_state = "NOT_STARTED"
        elif x_count == y_count:
            mail_closure_state = "CLOSED"
        elif any(item.get("state") in pending_mail_states for item in mails.values()):
            mail_closure_state = "PARTIAL_CLOSED"
        else:
            mail_closure_state = "OPEN"

        def gpt_job_blocks(item: Mapping[str, Any]) -> bool:
            if item.get("state") == "CAPTURED":
                return False
            replacement_id = item.get("superseded_by")
            replacement = gpt_jobs.get(replacement_id, {}) if replacement_id else {}
            safely_superseded = (
                item.get("non_blocking", False)
                and replacement_id
                and replacement.get("state") == "CAPTURED"
                and replacement.get("prompt_sha256") == item.get("prompt_sha256")
                and replacement.get("source_mail_ids") == item.get("source_mail_ids")
            )
            return not safely_superseded

        blocking_gpt = any(gpt_job_blocks(item) for item in gpt_jobs.values())
        pending_count += sum(1 for item in gpt_jobs.values() if gpt_job_blocks(item))
        blocking_attachments = any(
            item.get("state") not in ATTACHMENT_NON_BLOCKING_TERMINAL
            for item in attachment_jobs.values()
        )
        pending_count += sum(
            1
            for item in attachment_jobs.values()
            if item.get("state") not in ATTACHMENT_NON_BLOCKING_TERMINAL
        )
        report_states = {str(item.get("state")) for item in reports.values()}
        database_run = self.database.get_run(str(ledger["run_id"]))
        brief_status = str(database_run["brief_status"])
        if mail_closure_state not in {"CLOSED"}:
            run_completion_state = "NEW" if mail_closure_state == "NOT_STARTED" else "MAIL_PROCESSING"
        elif blocking_gpt:
            run_completion_state = "GPT_PENDING"
        elif blocking_attachments:
            run_completion_state = "ATTACHMENT_PENDING"
        elif not reports:
            run_completion_state = "MAIL_CLOSED"
        elif "PENDING" in report_states:
            run_completion_state = "REPORT_PENDING"
        elif report_states == {"DELIVERED"}:
            if database_run["status"] == "RUN_COMPLETE":
                run_completion_state = "RUN_COMPLETE"
            elif brief_status == "BRIEF_COMPLETED":
                run_completion_state = "BRIEF_COMPLETED"
            else:
                run_completion_state = "DELIVERY_COMPLETE"
        elif ledger.get("run_stop_reason") == "USER_REQUESTED_NO_DELIVERY" and report_states.issubset(
            {"VALIDATED", "APPROVED_FOR_DELIVERY", "DELIVERED"}
        ):
            run_completion_state = "REPORTS_VALIDATED"
        elif report_states.issubset({"VALIDATED", "APPROVED_FOR_DELIVERY", "DELIVERED"}):
            run_completion_state = (
                "DELIVERY_PROCESSING" if "DELIVERED" in report_states else "REPORTS_VALIDATED"
            )
        else:
            run_completion_state = "REPORT_PROCESSING"

        delivery_status = (
            "DELIVERY_COMPLETE" if report_states == {"DELIVERED"} else "NOT_STARTED"
        )
        status = {
            "schema_version": "4.3-status-1",
            "run_id": ledger["run_id"],
            "run_state": run_completion_state,
            "mail_closure_state": mail_closure_state,
            "run_completion_state": run_completion_state,
            "delivery_status": delivery_status,
            "brief_status": brief_status,
            "browser_page_policy": ledger.get("browser_page_gate", {}).get(
                "policy", "DEDICATED_TABS_ONE_PER_ROLE"
            ),
            "Y": y_count,
            "X": x_count,
            "pending": pending_count,
            "gpt_captured": sum(1 for item in gpt_jobs.values() if item.get("state") == "CAPTURED"),
            "attachments_validated": sum(
                1 for item in attachment_jobs.values() if item.get("state") == "VALIDATED"
            ),
            "reports_validated": sum(
                1
                for item in reports.values()
                if item.get("state") in {"VALIDATED", "APPROVED_FOR_DELIVERY", "DELIVERED"}
            ),
        }
        return status

    def status_summary(self, ledger: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Return a derived view without creating a second state file."""
        target = ledger if ledger is not None else self.read_ledger()
        return self._refresh_derived_artifacts(target)

    def complete_delivery(self) -> dict[str, Any]:
        """Close enterprise-group delivery; the run still needs a completed brief."""
        ledger = self.read_ledger()
        current_status = self.status_summary(ledger)
        if current_status.get("mail_closure_state") != "CLOSED":
            raise ValueError("delivery completion requires X=Y and all mails CLOSED")
        if current_status.get("run_completion_state") == "GPT_PENDING":
            raise ValueError("delivery completion requires every planned GPT job CAPTURED")
        attachment_jobs = ledger.get("attachment_jobs", {})
        if any(
            item.get("state") not in ATTACHMENT_NON_BLOCKING_TERMINAL
            for item in attachment_jobs.values()
        ):
            raise ValueError("delivery completion requires every attachment job terminal")
        reports = ledger.get("reports", {})
        if not reports:
            raise ValueError("delivery completion requires registered reports")
        if not all(
            item.get("state") in {"APPROVED_FOR_DELIVERY", "DELIVERED"}
            for item in reports.values()
        ):
            raise ValueError("all reports must be approved before delivery completion")

        receipt_path = self.run_dir / "receipts" / "delivery_receipts.json"
        receipt = _read_json(receipt_path)
        files = []
        for target_group, route in receipt.get("routes", {}).items():
            for value in route.get("files", []):
                item = dict(value)
                item.setdefault("target_group", target_group)
                files.append(item)
        if receipt.get("status") != "complete" or not files:
            raise ValueError("delivery receipt is not complete")
        if len(files) != len(reports) or any(item.get("status") != "SEND_SUCCEEDED" for item in files):
            raise ValueError("delivery receipt does not cover every registered report")

        received_by_report = {str(item.get("report_id")): item for item in files}
        if set(received_by_report) != set(reports) or len(received_by_report) != len(files):
            raise ValueError("delivery receipt report_id set does not match registered reports")
        for report_id, report in reports.items():
            receipt_item = received_by_report[report_id]
            if not report.get("filename") or not report.get("pdf_sha256"):
                raise ValueError(f"report artifact is not frozen: {report_id}")
            if (
                receipt_item.get("filename") != report.get("filename")
                or receipt_item.get("sha256") != report.get("pdf_sha256")
            ):
                raise ValueError(f"delivery receipt artifact mismatch: {report_id}")

        validated_attachment_ids = {
            job_id
            for job_id, item in attachment_jobs.items()
            if item.get("state") == "VALIDATED"
        }
        bundle_reports = {
            report_id: item
            for report_id, item in reports.items()
            if item.get("artifact_kind") == "ATTACHMENT_BUNDLE"
        }
        bundled_attachment_ids = {
            job_id
            for item in bundle_reports.values()
            for job_id in item.get("attachment_job_ids", [])
        }
        if validated_attachment_ids != bundled_attachment_ids:
            raise ValueError("validated attachments must map exactly to attachment bundle reports")
        for bundle_id, bundle in bundle_reports.items():
            paired_report_id = str(bundle.get("paired_report_id", ""))
            if paired_report_id not in reports:
                raise ValueError(f"attachment bundle has no paired supply report: {bundle_id}")
            bundle_receipt = received_by_report[bundle_id]
            paired_receipt = received_by_report[paired_report_id]
            if bundle_receipt.get("target_group") in {"sales", "sales_group"}:
                raise ValueError("external sales group must not receive attachment bundles")
            if bundle_receipt.get("target_group") != paired_receipt.get("target_group"):
                raise ValueError("attachment bundle must use the paired supply report route")

        for item in reports.values():
            if item.get("state") == "APPROVED_FOR_DELIVERY":
                _transition(item, "DELIVERED", REPORT_TRANSITIONS)
        self._write_ledger(ledger)
        for report_id, receipt_item in received_by_report.items():
            self.database.record_delivery(
                run_id=str(ledger["run_id"]),
                report_id=report_id,
                target_group=str(receipt_item["target_group"]),
                filename=str(receipt_item["filename"]),
                pdf_sha256=str(receipt_item["sha256"]),
                state="SEND_SUCCEEDED",
                delivery_id=receipt_item.get("delivery_id"),
                receipt_path=str(receipt_path),
            )
        self.database.sync_ledger(ledger)
        refreshed = self.status_summary()
        if refreshed.get("run_completion_state") not in {"DELIVERY_COMPLETE", "RUN_COMPLETE"}:
            raise ValueError("delivery completed but run did not reach DELIVERY_COMPLETE")
        return refreshed

    def complete_run(self, brief_path: Path) -> dict[str, Any]:
        """Commit RUN_COMPLETE only after delivery and the final run brief."""
        ledger = self.read_ledger()
        current = self.status_summary(ledger)
        if current.get("run_completion_state") != "DELIVERY_COMPLETE":
            raise ValueError("RUN_COMPLETE requires completed enterprise-group delivery")
        receipt = _read_json(self.run_dir / "receipts" / "delivery_receipts.json")
        receipt_files = [
            item
            for route in receipt.get("routes", {}).values()
            for item in route.get("files", [])
        ]
        if (
            receipt.get("status") != "complete"
            or not receipt_files
            or any(item.get("status") != "SEND_SUCCEEDED" for item in receipt_files)
        ):
            raise ValueError("RUN_COMPLETE requires complete enterprise-group receipts")
        brief_path = Path(brief_path)
        brief = _read_json(brief_path)
        if (
            brief.get("run_id") != ledger.get("run_id")
            or brief.get("status") != "BRIEF_COMPLETED"
            or brief.get("delivery_status") != "DELIVERY_COMPLETE"
            or brief.get("Y") != current.get("Y")
            or brief.get("X") != current.get("X")
        ):
            raise ValueError("final brief does not match the completed run")
        self._write_ledger(ledger)
        brief_sha256 = hashlib.sha256(brief_path.read_bytes()).hexdigest()
        self.database.record_brief(
            run_id=str(ledger["run_id"]),
            path=brief_path,
            sha256=brief_sha256,
            state="BRIEF_COMPLETED",
        )
        self.database.finalize_run(str(ledger["run_id"]))
        refreshed = self.status_summary()
        if refreshed.get("run_completion_state") != "RUN_COMPLETE":
            raise ValueError("run is not complete after brief and cursor reconciliation")
        return refreshed

    def reconcile(self) -> dict[str, Any]:
        """Regenerate derived state from the canonical ledger without external actions."""
        ledger = self.read_ledger()
        self._write_ledger(ledger)
        return self.status_summary()

    def complete_without_delivery(self, reason: str) -> dict[str, Any]:
        """Record a report-only stop without falsely claiming successful completion."""
        if not reason.strip():
            raise ValueError("an auditable user waiver reason is required")
        ledger = self.read_ledger()
        reports = ledger.get("reports", {})
        allowed = {"VALIDATED", "APPROVED_FOR_DELIVERY", "DELIVERED"}
        if not reports or any(item.get("state") not in allowed for item in reports.values()):
            raise ValueError("all reports must be validated before delivery can be skipped")
        ledger["delivery_waiver_reason"] = reason.strip()
        ledger["run_stop_reason"] = "USER_REQUESTED_NO_DELIVERY"
        self._write_ledger(ledger)
        return self.status_summary()

    def register_mail(self, mail_id: str, body_sha256: str | None = None) -> dict[str, Any]:
        if not mail_id:
            raise ValueError("mail_id is required")
        if body_sha256 is not None and (
            len(body_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in body_sha256)
        ):
            raise ValueError("body_sha256 must be lowercase SHA-256")
        ledger = self.read_ledger()
        mails = ledger.setdefault("mails", {})
        item = mails.setdefault(
            mail_id,
            {"state": "DISCOVERED", "history": ["DISCOVERED"], "body_sha256": body_sha256},
        )
        existing_hash = item.get("body_sha256")
        if existing_hash and body_sha256 and existing_hash != body_sha256:
            raise ValueError(f"mail_id body hash conflict: {mail_id}")
        if body_sha256 and not existing_hash:
            item["body_sha256"] = body_sha256
        self._write_ledger(ledger)
        return dict(item)

    def lookup_mail(self, mail_id: str) -> dict[str, Any]:
        """Classify a stable mail ID before any browser mutation or research."""
        return self.database.lookup_mail(mail_id)

    def transition_mail(self, mail_id: str, target: str) -> dict[str, Any]:
        ledger = self.read_ledger()
        try:
            item = ledger["mails"][mail_id]
        except KeyError as exc:
            raise KeyError(f"unknown mail_id: {mail_id}") from exc
        if _transition(item, target, MAIL_TRANSITIONS):
            self._write_ledger(ledger)
        return dict(item)

    def next_mail_action(self, mail_id: str) -> str:
        state = self.read_ledger()["mails"][mail_id]["state"]
        if state in {"WRITE_UNKNOWN", "DELETE_UNKNOWN"}:
            return "VERIFY_CURRENT_STATE_BY_STABLE_ID"
        if state == "CLOSED":
            return "NONE"
        if state == "HUMAN_REVIEW":
            return "WAIT_FOR_HUMAN_REVIEW"
        return f"CONTINUE_FROM_{state}"

    def register_gpt_job(
        self,
        gpt_job_id: str,
        prompt_sha256: str,
        source_mail_ids: list[str],
    ) -> dict[str, Any]:
        if len(prompt_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in prompt_sha256):
            raise ValueError("prompt_sha256 must be lowercase SHA-256")
        if not source_mail_ids or len(source_mail_ids) != len(set(source_mail_ids)):
            raise ValueError("source_mail_ids must be non-empty and unique")
        ledger = self.read_ledger()
        jobs = ledger.setdefault("gpt_jobs", {})
        existing = jobs.get(gpt_job_id)
        candidate = {
            "state": "READY_TO_SUBMIT",
            "history": ["READY_TO_SUBMIT"],
            "prompt_sha256": prompt_sha256,
            "source_mail_ids": list(source_mail_ids),
            "browser_lock_held": False,
        }
        if existing is not None:
            identity = (existing.get("prompt_sha256"), existing.get("source_mail_ids"))
            if identity != (prompt_sha256, list(source_mail_ids)):
                raise ValueError("gpt_job_id already exists with different immutable input")
            return dict(existing)
        jobs[gpt_job_id] = candidate
        self._write_ledger(ledger)
        return dict(candidate)

    def transition_gpt(self, gpt_job_id: str, target: str) -> dict[str, Any]:
        ledger = self.read_ledger()
        try:
            item = ledger["gpt_jobs"][gpt_job_id]
        except KeyError as exc:
            raise KeyError(f"unknown gpt_job_id: {gpt_job_id}") from exc
        if _transition(item, target, GPT_TRANSITIONS):
            item["browser_lock_held"] = target in {"SUBMITTED", "GENERATING", "COPY_READY"}
            self._write_ledger(ledger)
        return dict(item)

    def checkpoint_gpt_and_release_browser(self, gpt_job_id: str) -> bool:
        ledger = self.read_ledger()
        item = ledger["gpt_jobs"][gpt_job_id]
        if item["state"] != "GENERATING":
            raise InvalidTransition("browser may be yielded only from GENERATING")
        item["browser_lock_held"] = False
        item["checkpointed"] = True
        self._write_ledger(ledger)
        return True

    def register_attachment_job(
        self,
        attachment_job_id: str,
        *,
        source_mail_id: str,
        ordinal: int,
        original_filename: str,
        media_type: str,
        source_sha256: str,
        size_bytes: int | None = None,
    ) -> dict[str, Any]:
        if not attachment_job_id or not source_mail_id or ordinal <= 0:
            raise ValueError("attachment job identity, source mail and positive ordinal are required")
        if not original_filename or not media_type:
            raise ValueError("attachment filename and media type are required")
        if len(source_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in source_sha256):
            raise ValueError("source_sha256 must be lowercase SHA-256")
        if size_bytes is not None and size_bytes < 0:
            raise ValueError("size_bytes must be non-negative")
        ledger = self.read_ledger()
        if source_mail_id not in ledger.get("mails", {}):
            raise ValueError("attachment references an unknown source mail")
        jobs = ledger.setdefault("attachment_jobs", {})
        candidate = {
            "job_type": "ATTACHMENT_TRANSLATION",
            "state": "DISCOVERED",
            "history": ["DISCOVERED"],
            "source_mail_ids": [source_mail_id],
            "ordinal": ordinal,
            "original_filename": Path(original_filename).name,
            "media_type": media_type,
            "source_sha256": source_sha256,
            "size_bytes": size_bytes,
            "artifacts": {},
            "non_blocking": False,
        }
        existing = jobs.get(attachment_job_id)
        if existing is not None:
            immutable = (
                existing.get("source_mail_ids"),
                existing.get("ordinal"),
                existing.get("original_filename"),
                existing.get("media_type"),
                existing.get("source_sha256"),
                existing.get("size_bytes"),
            )
            expected = (
                [source_mail_id], ordinal, Path(original_filename).name,
                media_type, source_sha256, size_bytes,
            )
            if immutable != expected:
                raise ValueError("attachment_job_id already exists with different immutable input")
            return dict(existing)
        jobs[attachment_job_id] = candidate
        self._write_ledger(ledger)
        return dict(candidate)

    def transition_attachment(self, attachment_job_id: str, target: str) -> dict[str, Any]:
        ledger = self.read_ledger()
        try:
            item = ledger["attachment_jobs"][attachment_job_id]
        except KeyError as exc:
            raise KeyError(f"unknown attachment_job_id: {attachment_job_id}") from exc
        if _transition(item, target, ATTACHMENT_TRANSITIONS):
            item["non_blocking"] = target in {"EXCLUDED_COMPRESSED", "QUARANTINED"}
            self._write_ledger(ledger)
        return dict(item)

    def record_attachment_artifact(
        self,
        attachment_job_id: str,
        *,
        stage: str,
        path: str,
        sha256: str,
        page_count: int | None = None,
    ) -> dict[str, Any]:
        if stage not in {"source", "extracted", "translated", "redacted", "rendered"}:
            raise ValueError("unknown attachment artifact stage")
        if len(sha256) != 64 or any(ch not in "0123456789abcdef" for ch in sha256):
            raise ValueError("attachment artifact SHA-256 must be lowercase")
        if page_count is not None and page_count <= 0:
            raise ValueError("page_count must be positive")
        ledger = self.read_ledger()
        try:
            item = ledger["attachment_jobs"][attachment_job_id]
        except KeyError as exc:
            raise KeyError(f"unknown attachment_job_id: {attachment_job_id}") from exc
        candidate = Path(path)
        artifact = {
            "path": str(candidate if candidate.is_absolute() else (self.run_dir / candidate).resolve()),
            "sha256": sha256,
            "page_count": page_count,
        }
        existing = item.setdefault("artifacts", {}).get(stage)
        if existing is not None and existing != artifact:
            raise ValueError("attachment stage artifact already exists with different immutable input")
        item["artifacts"][stage] = artifact
        if stage == "rendered":
            item["rendered_pdf_path"] = artifact["path"]
        self._write_ledger(ledger)
        return dict(item)

    def register_report(
        self,
        report_id: str,
        client_key: str,
        audience: str,
        *,
        source_mail_ids: list[str] | None = None,
        gpt_job_id: str | None = None,
        attachment_job_ids: list[str] | None = None,
        paired_report_id: str | None = None,
    ) -> dict[str, Any]:
        if not report_id or not client_key.startswith("entity-") or audience not in {
            "外销员版",
            "供应链技术版",
            "询盘汇总外销员版",
            "询盘汇总供应链技术版",
            "供应链附件合并件",
        }:
            raise ValueError("valid report_id, client_key and audience are required")
        ledger = self.read_ledger()
        customer_report = audience in {"外销员版", "供应链技术版"}
        attachment_bundle = audience == "供应链附件合并件"
        source_mail_ids = list(source_mail_ids or [])
        if customer_report:
            if not source_mail_ids or len(source_mail_ids) != len(set(source_mail_ids)):
                raise ValueError("customer report requires unique source_mail_ids")
            if any(mail_id not in ledger.get("mails", {}) for mail_id in source_mail_ids):
                raise ValueError("customer report references an unknown source mail")
            job = ledger.get("gpt_jobs", {}).get(gpt_job_id or "")
            if job is None or job.get("source_mail_ids") != source_mail_ids:
                raise ValueError("customer report requires one matching GPT job")
        attachment_job_ids = list(attachment_job_ids or [])
        if attachment_bundle:
            if not source_mail_ids or len(source_mail_ids) != len(set(source_mail_ids)):
                raise ValueError("attachment bundle requires unique source_mail_ids")
            if not attachment_job_ids or len(attachment_job_ids) != len(set(attachment_job_ids)):
                raise ValueError("attachment bundle requires unique attachment_job_ids")
            if any(mail_id not in ledger.get("mails", {}) for mail_id in source_mail_ids):
                raise ValueError("attachment bundle references an unknown source mail")
            jobs = ledger.get("attachment_jobs", {})
            if any(job_id not in jobs for job_id in attachment_job_ids):
                raise ValueError("attachment bundle references an unknown attachment job")
            paired = ledger.get("reports", {}).get(paired_report_id or "")
            if paired is None or paired.get("audience") != "供应链技术版":
                raise ValueError("attachment bundle requires one paired supply report")
            if paired.get("source_mail_ids") != source_mail_ids:
                raise ValueError("attachment bundle and supply report must use the same source mails")
        reports = ledger.setdefault("reports", {})
        existing = reports.get(report_id)
        candidate = {
            "state": "PLANNED",
            "history": ["PLANNED"],
            "client_key": client_key,
            "audience": audience,
            "source_mail_ids": source_mail_ids,
            "gpt_job_id": gpt_job_id,
            "attachment_job_ids": attachment_job_ids,
            "paired_report_id": paired_report_id,
            "artifact_kind": "ATTACHMENT_BUNDLE" if attachment_bundle else "INQUIRY_REPORT",
        }
        if existing is not None:
            if (
                existing.get("client_key"),
                existing.get("audience"),
                existing.get("source_mail_ids", []),
                existing.get("gpt_job_id"),
                existing.get("attachment_job_ids", []),
                existing.get("paired_report_id"),
            ) != (
                client_key, audience, source_mail_ids, gpt_job_id,
                attachment_job_ids, paired_report_id,
            ):
                raise ValueError("report_id already exists with different immutable input")
            return dict(existing)
        reports[report_id] = candidate
        self._write_ledger(ledger)
        return dict(candidate)

    def transition_report(self, report_id: str, target: str) -> dict[str, Any]:
        ledger = self.read_ledger()
        try:
            item = ledger["reports"][report_id]
        except KeyError as exc:
            raise KeyError(f"unknown report_id: {report_id}") from exc
        if target == "CUSTOMER_READY" and item.get("source_mail_ids"):
            if any(
                ledger.get("mails", {}).get(mail_id, {}).get("state") != "CLOSED"
                for mail_id in item["source_mail_ids"]
            ):
                raise InvalidTransition("CUSTOMER_READY requires all source mails CLOSED")
            if item.get("artifact_kind") == "ATTACHMENT_BUNDLE":
                jobs = ledger.get("attachment_jobs", {})
                source_mail_ids = set(item.get("source_mail_ids", []))
                relevant = {
                    job_id: job
                    for job_id, job in jobs.items()
                    if source_mail_ids.intersection(job.get("source_mail_ids", []))
                }
                if any(
                    job.get("state") not in ATTACHMENT_NON_BLOCKING_TERMINAL
                    for job in relevant.values()
                ):
                    raise InvalidTransition("attachment bundle requires every source attachment terminal")
                validated = {
                    job_id for job_id, job in relevant.items() if job.get("state") == "VALIDATED"
                }
                if validated != set(item.get("attachment_job_ids", [])):
                    raise InvalidTransition("attachment bundle must contain every validated attachment")
        if target in {"SNAPSHOT_FROZEN", "BUILT", "VALIDATED", "APPROVED_FOR_DELIVERY", "DELIVERED"} and item.get("source_mail_ids"):
            if item.get("artifact_kind") != "ATTACHMENT_BUNDLE":
                gpt_job = ledger.get("gpt_jobs", {}).get(item.get("gpt_job_id"), {})
                if gpt_job.get("state") != "CAPTURED":
                    raise InvalidTransition("GPT_REQUIRED_FOR_PDF: linked GPT job must be CAPTURED")
        if _transition(item, target, REPORT_TRANSITIONS):
            self._write_ledger(ledger)
        return dict(item)

    def record_report_artifact(
        self,
        report_id: str,
        *,
        filename: str,
        pdf_sha256: str,
        report_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        if not filename or len(pdf_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in pdf_sha256):
            raise ValueError("filename and lowercase PDF SHA-256 are required")
        ledger = self.read_ledger()
        try:
            item = ledger["reports"][report_id]
        except KeyError as exc:
            raise KeyError(f"unknown report_id: {report_id}") from exc
        candidate = Path(filename)
        item["filename"] = candidate.name
        item["pdf_path"] = str(candidate if candidate.is_absolute() else (self.run_dir / candidate).resolve())
        item["pdf_sha256"] = pdf_sha256
        if report_fingerprint is not None:
            item["report_fingerprint"] = report_fingerprint
        self._write_ledger(ledger)
        return dict(item)


class LeaseLockStore:
    """A local lease lock preventing concurrent scheduled or manual runs."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def read(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        return _read_json(self.path)

    def acquire(
        self,
        *,
        owner: str,
        process_id: int,
        now: str,
        lease_seconds: int,
        expired_owner_confirmed_absent: bool = False,
    ) -> dict[str, Any]:
        if not owner or process_id <= 0 or lease_seconds <= 0:
            raise ValueError("owner, positive process_id and lease_seconds are required")
        now_dt = datetime.fromisoformat(now)
        existing = self.read()
        if existing is not None:
            expires_dt = datetime.fromisoformat(str(existing["lease_expires_at"]))
            same_owner = existing.get("owner") == owner and existing.get("process_id") == process_id
            if now_dt < expires_dt:
                if same_owner:
                    return existing
                raise LockBusy(f"runtime lease held by {existing.get('owner')}")
            if not expired_owner_confirmed_absent:
                raise LockBusy("expired lease requires process-absence confirmation before takeover")

        record = {
            "schema_version": "4.3-lease-1",
            "owner": owner,
            "process_id": process_id,
            "token": uuid4().hex,
            "acquired_at": now,
            "heartbeat_at": now,
            "lease_expires_at": (now_dt + timedelta(seconds=lease_seconds)).isoformat(),
        }
        _atomic_write_json(self.path, record)
        return record

    def heartbeat(
        self,
        *,
        owner: str,
        token: str,
        now: str,
        lease_seconds: int,
    ) -> dict[str, Any]:
        record = self.read()
        if record is None or record.get("owner") != owner or record.get("token") != token:
            raise LockBusy("runtime lease ownership mismatch")
        now_dt = datetime.fromisoformat(now)
        record["heartbeat_at"] = now
        record["lease_expires_at"] = (now_dt + timedelta(seconds=lease_seconds)).isoformat()
        _atomic_write_json(self.path, record)
        return record

    def release(self, *, owner: str, token: str) -> None:
        record = self.read()
        if record is None:
            return
        if record.get("owner") != owner or record.get("token") != token:
            raise LockBusy("runtime lease ownership mismatch")
        self.path.unlink()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage V4-3 local resumable runtime state")
    subparsers = parser.add_subparsers(dest="command", required=True)
    init = subparsers.add_parser("init-run")
    init.add_argument("--runs-root", type=Path, required=True)
    init.add_argument("--run-id", required=True)
    init.add_argument("--start", required=True)
    init.add_argument("--end", required=True)
    summary = subparsers.add_parser("summary")
    summary.add_argument("--run-dir", type=Path, required=True)
    register_mail = subparsers.add_parser("register-mail")
    register_mail.add_argument("--run-dir", type=Path, required=True)
    register_mail.add_argument("--mail-id", required=True)
    register_mail.add_argument("--body-sha256")
    lookup_mail = subparsers.add_parser("lookup-mail")
    lookup_mail.add_argument("--runs-root", type=Path, required=True)
    lookup_mail.add_argument("--mail-id", required=True)
    transition_mail = subparsers.add_parser("transition-mail")
    transition_mail.add_argument("--run-dir", type=Path, required=True)
    transition_mail.add_argument("--mail-id", required=True)
    transition_mail.add_argument("--target", required=True)
    register_gpt = subparsers.add_parser("register-gpt")
    register_gpt.add_argument("--run-dir", type=Path, required=True)
    register_gpt.add_argument("--gpt-job-id", required=True)
    register_gpt.add_argument("--prompt-sha256", required=True)
    register_gpt.add_argument("--source-mail-id", action="append", required=True)
    transition_gpt = subparsers.add_parser("transition-gpt")
    transition_gpt.add_argument("--run-dir", type=Path, required=True)
    transition_gpt.add_argument("--gpt-job-id", required=True)
    transition_gpt.add_argument("--target", required=True)
    register_attachment = subparsers.add_parser("register-attachment")
    register_attachment.add_argument("--run-dir", type=Path, required=True)
    register_attachment.add_argument("--attachment-job-id", required=True)
    register_attachment.add_argument("--source-mail-id", required=True)
    register_attachment.add_argument("--ordinal", type=int, required=True)
    register_attachment.add_argument("--original-filename", required=True)
    register_attachment.add_argument("--media-type", required=True)
    register_attachment.add_argument("--source-sha256", required=True)
    register_attachment.add_argument("--size-bytes", type=int)
    transition_attachment = subparsers.add_parser("transition-attachment")
    transition_attachment.add_argument("--run-dir", type=Path, required=True)
    transition_attachment.add_argument("--attachment-job-id", required=True)
    transition_attachment.add_argument("--target", required=True)
    record_attachment_artifact = subparsers.add_parser("record-attachment-artifact")
    record_attachment_artifact.add_argument("--run-dir", type=Path, required=True)
    record_attachment_artifact.add_argument("--attachment-job-id", required=True)
    record_attachment_artifact.add_argument("--stage", required=True)
    record_attachment_artifact.add_argument("--path", required=True)
    record_attachment_artifact.add_argument("--sha256", required=True)
    record_attachment_artifact.add_argument("--page-count", type=int)
    register_report = subparsers.add_parser("register-report")
    register_report.add_argument("--run-dir", type=Path, required=True)
    register_report.add_argument("--report-id", required=True)
    register_report.add_argument("--client-key", required=True)
    register_report.add_argument("--audience", required=True)
    register_report.add_argument("--source-mail-id", action="append")
    register_report.add_argument("--gpt-job-id")
    register_report.add_argument("--attachment-job-id", action="append")
    register_report.add_argument("--paired-report-id")
    transition_report = subparsers.add_parser("transition-report")
    transition_report.add_argument("--run-dir", type=Path, required=True)
    transition_report.add_argument("--report-id", required=True)
    transition_report.add_argument("--target", required=True)
    record_artifact = subparsers.add_parser("record-report-artifact")
    record_artifact.add_argument("--run-dir", type=Path, required=True)
    record_artifact.add_argument("--report-id", required=True)
    record_artifact.add_argument("--filename", required=True)
    record_artifact.add_argument("--pdf-sha256", required=True)
    record_artifact.add_argument("--report-fingerprint")
    reconcile = subparsers.add_parser("reconcile-run")
    reconcile.add_argument("--run-dir", type=Path, required=True)
    complete_delivery = subparsers.add_parser("complete-delivery")
    complete_delivery.add_argument("--run-dir", type=Path, required=True)
    complete_run = subparsers.add_parser("complete-run")
    complete_run.add_argument("--run-dir", type=Path, required=True)
    complete_run.add_argument("--brief-path", type=Path, required=True)
    complete_without_delivery = subparsers.add_parser("complete-without-delivery")
    complete_without_delivery.add_argument("--run-dir", type=Path, required=True)
    complete_without_delivery.add_argument("--reason", required=True)
    preflight = subparsers.add_parser("preflight")
    preflight.add_argument("--runs-root", type=Path, required=True)
    bootstrap = subparsers.add_parser("bootstrap-db")
    bootstrap.add_argument("--runs-root", type=Path, required=True)
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    if args.command == "init-run":
        database = WorkflowDatabase(Path(args.runs_root) / "v42_mail_index.sqlite3")
        database.bootstrap_from_runs_root(args.runs_root)
        previous = database.previous_run_gate()
        if not previous.get("ready") and previous.get("run_id") != args.run_id:
                print(
                    json.dumps(
                        {
                            "ready": False,
                            "reason": "PREVIOUS_RUN_INCOMPLETE",
                            "run_id": previous.get("run_id"),
                            "run_completion_state": previous.get("run_completion_state"),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 2
        database.assert_next_start(args.start)
        store = RunStateStore.initialize(
            args.runs_root,
            run_id=args.run_id,
            start=args.start,
            end=args.end,
        )
        print(store.run_dir)
        return 0
    if args.command == "summary":
        print(json.dumps(RunStateStore(args.run_dir).read_ledger(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "register-mail":
        result = RunStateStore(args.run_dir).register_mail(args.mail_id, args.body_sha256)
    elif args.command == "lookup-mail":
        result = WorkflowDatabase(Path(args.runs_root) / "v42_mail_index.sqlite3").lookup_mail(args.mail_id)
    elif args.command == "transition-mail":
        result = RunStateStore(args.run_dir).transition_mail(args.mail_id, args.target)
    elif args.command == "register-gpt":
        result = RunStateStore(args.run_dir).register_gpt_job(
            args.gpt_job_id, args.prompt_sha256, args.source_mail_id
        )
    elif args.command == "transition-gpt":
        result = RunStateStore(args.run_dir).transition_gpt(args.gpt_job_id, args.target)
    elif args.command == "register-attachment":
        result = RunStateStore(args.run_dir).register_attachment_job(
            args.attachment_job_id,
            source_mail_id=args.source_mail_id,
            ordinal=args.ordinal,
            original_filename=args.original_filename,
            media_type=args.media_type,
            source_sha256=args.source_sha256,
            size_bytes=args.size_bytes,
        )
    elif args.command == "transition-attachment":
        result = RunStateStore(args.run_dir).transition_attachment(
            args.attachment_job_id, args.target
        )
    elif args.command == "record-attachment-artifact":
        result = RunStateStore(args.run_dir).record_attachment_artifact(
            args.attachment_job_id,
            stage=args.stage,
            path=args.path,
            sha256=args.sha256,
            page_count=args.page_count,
        )
    elif args.command == "register-report":
        result = RunStateStore(args.run_dir).register_report(
            args.report_id,
            args.client_key,
            args.audience,
            source_mail_ids=args.source_mail_id,
            gpt_job_id=args.gpt_job_id,
            attachment_job_ids=args.attachment_job_id,
            paired_report_id=args.paired_report_id,
        )
    elif args.command == "transition-report":
        result = RunStateStore(args.run_dir).transition_report(args.report_id, args.target)
    elif args.command == "record-report-artifact":
        result = RunStateStore(args.run_dir).record_report_artifact(
            args.report_id,
            filename=args.filename,
            pdf_sha256=args.pdf_sha256,
            report_fingerprint=args.report_fingerprint,
        )
    elif args.command == "reconcile-run":
        result = RunStateStore(args.run_dir).reconcile()
    elif args.command == "complete-delivery":
        result = RunStateStore(args.run_dir).complete_delivery()
    elif args.command == "complete-run":
        result = RunStateStore(args.run_dir).complete_run(args.brief_path)
    elif args.command == "complete-without-delivery":
        result = RunStateStore(args.run_dir).complete_without_delivery(args.reason)
    elif args.command == "preflight":
        database = WorkflowDatabase(Path(args.runs_root) / "v42_mail_index.sqlite3")
        database.bootstrap_from_runs_root(args.runs_root)
        result = database.previous_run_gate()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ready"] else 2
    elif args.command == "bootstrap-db":
        result = WorkflowDatabase(Path(args.runs_root) / "v42_mail_index.sqlite3").bootstrap_from_runs_root(
            args.runs_root
        )
    else:
        raise AssertionError("unreachable")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
