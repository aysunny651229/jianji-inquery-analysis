#!/usr/bin/env python3
"""Five-table SQLite metadata index shared by V4-2 and V4-3.

Only workflow metadata is stored here. Mail bodies, GPT response text and PDF
binary content remain in the per-run filesystem audit directories.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _json_ids(values: Any) -> str:
    return json.dumps(sorted({str(value) for value in (values or [])}), ensure_ascii=False)


class WorkflowDatabase:
    """Cross-run workflow metadata keyed primarily by stable OKKI mail_id."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    start_at TEXT NOT NULL,
                    end_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'NEW',
                    delivery_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
                    brief_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
                    cursor_committed INTEGER NOT NULL DEFAULT 0,
                    imported_legacy INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_runs_status_start
                    ON runs(status, imported_legacy, start_at, end_at);

                CREATE TABLE IF NOT EXISTS mails (
                    mail_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    body_sha256 TEXT,
                    read_status TEXT NOT NULL DEFAULT 'NOT_READ',
                    final_result TEXT,
                    report_required INTEGER NOT NULL DEFAULT 0,
                    processing_status TEXT NOT NULL DEFAULT 'IN_PROGRESS',
                    first_seen_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES runs(run_id)
                );
                CREATE INDEX IF NOT EXISTS idx_mails_processing
                    ON mails(processing_status, updated_at);

                CREATE TABLE IF NOT EXISTS background_jobs (
                    run_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    job_type TEXT NOT NULL DEFAULT 'GPT_PART3',
                    source_mail_ids TEXT NOT NULL,
                    state TEXT NOT NULL,
                    prompt_sha256 TEXT,
                    response_path TEXT,
                    non_blocking INTEGER NOT NULL DEFAULT 0,
                    superseded_by TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, job_id),
                    FOREIGN KEY(run_id) REFERENCES runs(run_id)
                );

                CREATE TABLE IF NOT EXISTS reports (
                    run_id TEXT NOT NULL,
                    report_id TEXT NOT NULL,
                    source_mail_ids TEXT NOT NULL,
                    client_key TEXT,
                    audience TEXT,
                    report_name TEXT,
                    report_path TEXT,
                    pdf_sha256 TEXT,
                    report_fingerprint TEXT,
                    state TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, report_id),
                    FOREIGN KEY(run_id) REFERENCES runs(run_id)
                );

                CREATE TABLE IF NOT EXISTS deliveries (
                    run_id TEXT NOT NULL,
                    report_id TEXT NOT NULL,
                    target_group TEXT NOT NULL,
                    state TEXT NOT NULL,
                    delivery_id TEXT,
                    receipt_path TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, report_id, target_group),
                    FOREIGN KEY(run_id, report_id) REFERENCES reports(run_id, report_id)
                );
                """
            )
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(background_jobs)")
            }
            if "job_type" not in columns:
                connection.execute(
                    "ALTER TABLE background_jobs ADD COLUMN job_type TEXT NOT NULL DEFAULT 'GPT_PART3'"
                )
            self._migrate_two_table_index(connection)

    def _migrate_two_table_index(self, connection: sqlite3.Connection) -> None:
        """Convert the previous two-table index without losing processed IDs."""
        old_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_processing'"
        ).fetchone()
        if old_exists is None:
            return
        rows = connection.execute("SELECT * FROM mail_processing").fetchall()
        now = _now()
        for row in rows:
            item = dict(row)
            mail_id = str(item["mail_id"])
            run_id = str(item["run_id"])
            connection.execute(
                """
                INSERT OR IGNORE INTO mails(
                    mail_id,run_id,read_status,final_result,report_required,
                    processing_status,first_seen_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?)
                """,
                (
                    mail_id,
                    run_id,
                    item.get("read_status", "NOT_READ"),
                    "LEGACY_MIGRATED",
                    int(item.get("report_status") not in {"NOT_REQUIRED", "NOT_STARTED"}),
                    item.get("processing_status", "IN_PROGRESS"),
                    item.get("first_seen_at", now),
                    item.get("updated_at", now),
                ),
            )
            if item.get("background_status") == "COMPLETED":
                connection.execute(
                    """
                    INSERT OR IGNORE INTO background_jobs(
                        run_id,job_id,source_mail_ids,state,updated_at
                    ) VALUES(?,?,?,?,?)
                    """,
                    (run_id, f"legacy-bg-{mail_id}", _json_ids([mail_id]), "CAPTURED", now),
                )
            try:
                paths = json.loads(item.get("report_paths") or "[]")
            except (TypeError, json.JSONDecodeError):
                paths = []
            for index, value in enumerate(paths, 1):
                path = str(value)
                report_id = "legacy-" + hashlib.sha256(
                    f"{mail_id}|{path}".encode("utf-8")
                ).hexdigest()[:20]
                name = Path(path).name
                audience = "供应链技术版" if "供应链" in name else "外销员版" if "外销员" in name else ""
                connection.execute(
                    """
                    INSERT OR IGNORE INTO reports(
                        run_id,report_id,source_mail_ids,audience,report_name,report_path,state,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?)
                    """,
                    (run_id, report_id, _json_ids([mail_id]), audience, name, path, "DELIVERED", now),
                )
                if item.get("wecom_status") == "PUSHED":
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO deliveries(
                            run_id,report_id,target_group,state,receipt_path,updated_at
                        ) VALUES(?,?,?,?,?,?)
                        """,
                        (run_id, report_id, "LEGACY_CONFIRMED", "SEND_SUCCEEDED", None, now),
                    )
        connection.execute("DROP TABLE mail_processing")

    def register_run(self, run_id: str, start: str, end: str) -> None:
        if not run_id or not start or not end:
            raise ValueError("run_id, start and end are required")
        now = _now()
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT start_at,end_at FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if existing is not None and (existing["start_at"], existing["end_at"]) != (start, end):
                raise ValueError("run_id already exists with different window facts")
            connection.execute(
                """
                INSERT INTO runs(run_id,start_at,end_at,created_at,updated_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET updated_at=excluded.updated_at
                """,
                (run_id, start, end, now, now),
            )

    def update_run(
        self,
        run_id: str,
        *,
        mail_closure_state: str,
        run_completion_state: str,
        delivery_status: str,
        brief_status: str,
        cursor_committed: bool,
    ) -> None:
        del mail_closure_state
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT start_at,cursor_committed,imported_legacy FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if existing is None:
                raise ValueError(f"unknown run_id: {run_id}")
            if cursor_committed and not existing["cursor_committed"] and not existing["imported_legacy"]:
                previous = connection.execute(
                    "SELECT end_at FROM runs WHERE cursor_committed=1 AND run_id<>? ORDER BY end_at DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
                if previous is not None and existing["start_at"] != previous["end_at"]:
                    relation = "gap" if existing["start_at"] > previous["end_at"] else "overlap"
                    raise ValueError(f"window {relation}: expected {previous['end_at']}, got {existing['start_at']}")
            connection.execute(
                """
                UPDATE runs SET status=?,delivery_status=?,brief_status=?,cursor_committed=?,updated_at=?
                WHERE run_id=?
                """,
                (run_completion_state, delivery_status, brief_status, int(cursor_committed), _now(), run_id),
            )

    def expected_next_start(self) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT end_at FROM runs WHERE cursor_committed=1 ORDER BY end_at DESC LIMIT 1"
            ).fetchone()
        return None if row is None else str(row["end_at"])

    def assert_next_start(self, start: str) -> None:
        expected = self.expected_next_start()
        if expected is None or start == expected:
            return
        relation = "gap" if start > expected else "overlap"
        raise ValueError(f"window {relation}: expected {expected}, got {start}")

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown run_id: {run_id}")
        return dict(row)

    @staticmethod
    def _contains_mail(item: Mapping[str, Any], mail_id: str) -> bool:
        try:
            return mail_id in {str(value) for value in json.loads(item["source_mail_ids"] or "[]")}
        except (TypeError, json.JSONDecodeError):
            return False

    def lookup_mail(self, mail_id: str) -> dict[str, Any]:
        mail_id = str(mail_id)
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM mails WHERE mail_id=?", (mail_id,)).fetchone()
            jobs = [dict(item) for item in connection.execute("SELECT * FROM background_jobs")]
            reports = [dict(item) for item in connection.execute("SELECT * FROM reports")]
            deliveries = [dict(item) for item in connection.execute("SELECT * FROM deliveries")]
        if row is None:
            return {
                "classification": "NEW", "mail_id": mail_id, "read_status": "NOT_READ",
                "background_status": "NOT_STARTED", "report_status": "NOT_STARTED",
                "report_paths": [], "wecom_status": "NOT_STARTED", "processing_status": "NEW",
            }
        result = dict(row)
        linked_jobs = [item for item in jobs if self._contains_mail(item, mail_id)]
        linked_reports = [item for item in reports if self._contains_mail(item, mail_id)]
        if not linked_jobs:
            background = "NOT_STARTED" if result["report_required"] else "NOT_REQUIRED"
        elif any(item["state"] != "CAPTURED" and not item["non_blocking"] for item in linked_jobs):
            background = "PENDING"
        elif any(item["state"] == "CAPTURED" for item in linked_jobs):
            background = "COMPLETED"
        else:
            background = "PENDING"
        if not linked_reports:
            report_status = "NOT_STARTED" if result["report_required"] else "NOT_REQUIRED"
            wecom_status = "NOT_STARTED" if result["report_required"] else "NOT_REQUIRED"
        else:
            complete_states = {"BUILT", "VALIDATED", "APPROVED_FOR_DELIVERY", "DELIVERED"}
            report_status = (
                "COMPLETED" if all(item["state"] in complete_states for item in linked_reports)
                else "IN_PROGRESS"
            )
            delivered = {
                (item["run_id"], item["report_id"])
                for item in deliveries if item["state"] == "SEND_SUCCEEDED"
            }
            wecom_status = (
                "PUSHED" if all((item["run_id"], item["report_id"]) in delivered for item in linked_reports)
                else "NOT_PUSHED"
            )
        result.update(
            {
                "background_status": background,
                "report_status": report_status,
                "report_paths": sorted({item["report_path"] for item in linked_reports if item["report_path"]}),
                "wecom_status": wecom_status,
                "background_jobs": linked_jobs,
                "reports": linked_reports,
                "deliveries": [
                    item for item in deliveries
                    if any(
                        item["run_id"] == report["run_id"] and item["report_id"] == report["report_id"]
                        for report in linked_reports
                    )
                ],
            }
        )
        result["classification"] = (
            "PROCESSED" if result["processing_status"] == "COMPLETED" else "IN_PROGRESS"
        )
        return result

    def upsert_mail(
        self,
        *,
        run_id: str,
        mail_id: str,
        body_sha256: str | None = None,
        mail_state: str,
        final_result: str | None = None,
        report_required: bool = False,
    ) -> None:
        now = _now()
        read_status = "READ" if mail_state not in {"DISCOVERED", "ID_FROZEN"} else "NOT_READ"
        initial_processing = "COMPLETED" if mail_state == "CLOSED" and not report_required else "IN_PROGRESS"
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT body_sha256,processing_status FROM mails WHERE mail_id=?", (str(mail_id),)
            ).fetchone()
            if existing and existing["body_sha256"] and body_sha256 and existing["body_sha256"] != body_sha256:
                raise ValueError(f"mail_id body hash conflict: {mail_id}")
            connection.execute(
                """
                INSERT INTO mails(
                    mail_id,run_id,body_sha256,read_status,final_result,report_required,
                    processing_status,first_seen_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(mail_id) DO UPDATE SET
                    run_id=excluded.run_id,
                    body_sha256=COALESCE(mails.body_sha256,excluded.body_sha256),
                    read_status=CASE WHEN mails.read_status='READ' THEN 'READ' ELSE excluded.read_status END,
                    final_result=COALESCE(excluded.final_result,mails.final_result),
                    report_required=MAX(mails.report_required,excluded.report_required),
                    processing_status=CASE
                        WHEN mails.processing_status='COMPLETED' THEN 'COMPLETED'
                        ELSE excluded.processing_status END,
                    updated_at=excluded.updated_at
                """,
                (
                    str(mail_id), run_id, body_sha256, read_status, final_result,
                    int(report_required), initial_processing, now, now,
                ),
            )

    def _refresh_mail(self, connection: sqlite3.Connection, mail_id: str, mail_closed: bool) -> None:
        lookup = self.lookup_mail(mail_id)
        complete = mail_closed and (
            not lookup.get("report_required")
            or (
                lookup["background_status"] == "COMPLETED"
                and lookup["report_status"] == "COMPLETED"
                and lookup["wecom_status"] == "PUSHED"
            )
        )
        connection.execute(
            "UPDATE mails SET processing_status=?,updated_at=? WHERE mail_id=?",
            ("COMPLETED" if complete else "IN_PROGRESS", _now(), mail_id),
        )

    def sync_ledger(
        self,
        ledger: Mapping[str, Any],
        *,
        run_status: Mapping[str, Any] | None = None,
    ) -> None:
        run_id = str(ledger["run_id"])
        window = ledger["window"]
        self.register_run(run_id, str(window["start"]), str(window["end"]))
        mails = {str(key): value for key, value in ledger.get("mails", {}).items() if isinstance(value, Mapping)}
        jobs = {
            str(key): {**value, "job_type": "GPT_PART3"}
            for key, value in ledger.get("gpt_jobs", {}).items()
            if isinstance(value, Mapping)
        }
        jobs.update(
            {
                str(key): {**value, "job_type": "ATTACHMENT_TRANSLATION"}
                for key, value in ledger.get("attachment_jobs", {}).items()
                if isinstance(value, Mapping)
            }
        )
        reports = {str(key): value for key, value in ledger.get("reports", {}).items() if isinstance(value, Mapping)}

        for mail_id, item in mails.items():
            final_result = item.get("final_grade") or item.get("final_grade_status") or item.get("state")
            self.upsert_mail(
                run_id=run_id,
                mail_id=mail_id,
                body_sha256=item.get("body_sha256"),
                mail_state=str(item.get("state", "DISCOVERED")),
                final_result=str(final_result) if final_result else None,
                report_required=bool(item.get("report_plan")),
            )
        with self._connect() as connection:
            now = _now()
            for job_id, item in jobs.items():
                connection.execute(
                    """
                    INSERT INTO background_jobs(
                        run_id,job_id,job_type,source_mail_ids,state,prompt_sha256,response_path,
                        non_blocking,superseded_by,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(run_id,job_id) DO UPDATE SET
                        job_type=excluded.job_type,source_mail_ids=excluded.source_mail_ids,state=excluded.state,
                        prompt_sha256=excluded.prompt_sha256,response_path=excluded.response_path,
                        non_blocking=excluded.non_blocking,superseded_by=excluded.superseded_by,
                        updated_at=excluded.updated_at
                    """,
                    (
                        run_id, job_id, item.get("job_type", "GPT_PART3"),
                        _json_ids(item.get("source_mail_ids")),
                        str(item.get("state", "READY_TO_SUBMIT")),
                        item.get("prompt_sha256") or item.get("source_sha256"),
                        item.get("response_path") or item.get("rendered_pdf_path"),
                        int(bool(item.get("non_blocking"))),
                        item.get("superseded_by"), now,
                    ),
                )
            for report_id, item in reports.items():
                source_ids = [str(value) for value in item.get("source_mail_ids", [])]
                is_summary = report_id.startswith("summary-") or "汇总" in str(item.get("audience", ""))
                if not source_ids and not is_summary:
                    # Old ledgers did not link customer reports to mail IDs. They are
                    # reconstructed below from report_source_data + run_manifest.
                    continue
                path = item.get("pdf_path")
                name = item.get("filename") or (Path(str(path)).name if path else None)
                connection.execute(
                    """
                    INSERT INTO reports(
                        run_id,report_id,source_mail_ids,client_key,audience,report_name,
                        report_path,pdf_sha256,report_fingerprint,state,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(run_id,report_id) DO UPDATE SET
                        source_mail_ids=excluded.source_mail_ids,client_key=excluded.client_key,
                        audience=excluded.audience,report_name=excluded.report_name,
                        report_path=excluded.report_path,pdf_sha256=excluded.pdf_sha256,
                        report_fingerprint=excluded.report_fingerprint,state=excluded.state,
                        updated_at=excluded.updated_at
                    """,
                    (
                        run_id, report_id, _json_ids(source_ids),
                        item.get("client_key"), item.get("audience"), name, path,
                        item.get("pdf_sha256"), item.get("report_fingerprint"),
                        str(item.get("state", "PLANNED")), now,
                    ),
                )
        for mail_id, item in mails.items():
            with self._connect() as connection:
                self._refresh_mail(connection, mail_id, item.get("state") == "CLOSED")
        if run_status is not None:
            current = self.get_run(run_id)
            self.update_run(
                run_id,
                mail_closure_state=str(run_status.get("mail_closure_state", "NOT_STARTED")),
                run_completion_state=str(run_status.get("run_completion_state", "NEW")),
                delivery_status=str(run_status.get("delivery_status", current["delivery_status"])),
                brief_status=str(current["brief_status"]),
                cursor_committed=bool(current["cursor_committed"]),
            )

    def record_delivery(
        self,
        *,
        run_id: str,
        report_id: str,
        target_group: str,
        state: str,
        delivery_id: str | None = None,
        receipt_path: str | None = None,
        **_: Any,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO deliveries(
                    run_id,report_id,target_group,state,delivery_id,receipt_path,updated_at
                ) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(run_id,report_id,target_group) DO UPDATE SET
                    state=excluded.state,delivery_id=excluded.delivery_id,
                    receipt_path=excluded.receipt_path,updated_at=excluded.updated_at
                """,
                (run_id, report_id, target_group, state, delivery_id, receipt_path, _now()),
            )

    def record_brief(self, *, run_id: str, path: Path, sha256: str, state: str) -> None:
        del path, sha256
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET brief_status=?,updated_at=? WHERE run_id=?", (state, _now(), run_id)
            )

    def finalize_run(self, run_id: str) -> None:
        current = self.get_run(run_id)
        if current["delivery_status"] != "DELIVERY_COMPLETE":
            raise ValueError("RUN_COMPLETE requires completed enterprise-group delivery")
        if current["brief_status"] != "BRIEF_COMPLETED":
            raise ValueError("RUN_COMPLETE requires BRIEF_COMPLETED")
        self.update_run(
            run_id, mail_closure_state="CLOSED", run_completion_state="RUN_COMPLETE",
            delivery_status="DELIVERY_COMPLETE", brief_status="BRIEF_COMPLETED",
            cursor_committed=True,
        )

    def previous_run_gate(self) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM runs WHERE imported_legacy=0 AND status<>'RUN_COMPLETE'
                ORDER BY start_at ASC,end_at ASC LIMIT 1
                """
            ).fetchone()
        if row is None:
            return {"ready": True, "reason": "NO_INCOMPLETE_RUN"}
        result = dict(row)
        result["run_completion_state"] = result["status"]
        result.update({"ready": False, "reason": "PREVIOUS_RUN_INCOMPLETE"})
        return result

    def bootstrap_from_runs_root(self, runs_root: Path) -> dict[str, int]:
        """Best-effort historical metadata import; never imports body or PDF content."""
        imported = 0
        skipped = 0
        for ledger_path in sorted(Path(runs_root).glob("*/run_ledger.json")):
            try:
                ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
                if ledger.get("schema_version") not in {"4.2-runtime-1", "4.3-runtime-1"}:
                    raise ValueError
                run_id = str(ledger["run_id"])
                window = ledger["window"]
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                skipped += 1
                continue
            with self._connect() as connection:
                existing = connection.execute("SELECT imported_legacy FROM runs WHERE run_id=?", (run_id,)).fetchone()
            is_new = existing is None
            if is_new:
                self.register_run(run_id, str(window["start"]), str(window["end"]))
                imported += 1
            else:
                skipped += 1
            self.sync_ledger(ledger)
            source_path = ledger_path.parent / "report_source_data.json"
            manifest_path = ledger_path.parent / "run_manifest.json"
            receipt_path = ledger_path.parent / "receipts" / "delivery_receipts.json"
            try:
                source = json.loads(source_path.read_text(encoding="utf-8"))
                clients = [item for item in source.get("clients", []) if isinstance(item, dict) and item.get("mail_id")]
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                clients = []
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest_reports = [item for item in manifest.get("reports", []) if isinstance(item, dict) and item.get("file")]
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                manifest_reports = []
            try:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                receipt_complete = receipt.get("status") == "complete"
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                receipt_complete = False
                receipt = {}
            receipt_by_filename: dict[str, tuple[str, Mapping[str, Any]]] = {}
            for group, route in receipt.get("routes", {}).items():
                if not isinstance(route, Mapping):
                    continue
                for item in route.get("files", []):
                    if isinstance(item, Mapping) and item.get("filename"):
                        receipt_by_filename[str(item["filename"])] = (str(group), item)
            tracked_report_filenames = {
                Path(str(filename)).name
                for report in ledger.get("reports", {}).values()
                if isinstance(report, Mapping)
                for filename in (report.get("filename") or report.get("pdf_path"),)
                if filename
            }
            with self._connect() as connection:
                for client in clients:
                    mail_id = str(client["mail_id"])
                    names = [
                        str(value).strip().casefold()
                        for value in (client.get("company"), client.get("alias")) if value
                    ]
                    for item in manifest_reports:
                        path = str(item["file"])
                        if Path(path).name in tracked_report_filenames:
                            continue
                        if not any(Path(path).name.casefold().startswith(name) for name in names):
                            continue
                        report_id = "legacy-" + hashlib.sha256(
                            f"{mail_id}|{path}".encode("utf-8")
                        ).hexdigest()[:20]
                        connection.execute(
                            """
                            INSERT OR IGNORE INTO reports(
                                run_id,report_id,source_mail_ids,audience,report_name,report_path,
                                pdf_sha256,state,updated_at
                            ) VALUES(?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                run_id, report_id, _json_ids([mail_id]), item.get("audience"),
                                Path(path).name, path, item.get("sha256"), "DELIVERED", _now(),
                            ),
                        )
                        if receipt_complete:
                            target_group, receipt_item = receipt_by_filename.get(
                                Path(path).name, ("LEGACY_CONFIRMED", {})
                            )
                            connection.execute(
                                """
                                INSERT OR IGNORE INTO deliveries(
                                    run_id,report_id,target_group,state,delivery_id,receipt_path,updated_at
                                ) VALUES(?,?,?,?,?,?,?)
                                """,
                                (
                                    run_id, report_id, target_group, "SEND_SUCCEEDED",
                                    receipt_item.get("delivery_id"), str(receipt_path), _now(),
                                ),
                            )
                if is_new:
                    connection.execute(
                        "UPDATE runs SET status='LEGACY_INDEXED',imported_legacy=1,updated_at=? WHERE run_id=?",
                        (_now(), run_id),
                    )
            for client in clients:
                mail_id = str(client["mail_id"])
                with self._connect() as connection:
                    self._refresh_mail(connection, mail_id, True)
        return {"imported_runs": imported, "skipped_runs": skipped}
