from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RUN_ID = os.environ.get("V42_RUN_ID", "").strip()
if not RUN_ID:
    raise RuntimeError("V42_RUN_ID is required")
RUN_DIR = ROOT / "output" / "okki-runs" / RUN_ID
REPORT_DIR = ROOT / "output" / "pdf" / RUN_ID
SOURCE = json.loads((RUN_DIR / "report_source_data.json").read_text(encoding="utf-8"))
AUDIT_PATH = RUN_DIR / "audits" / "report_audit.json"
MANIFEST_PATH = RUN_DIR / "run_manifest.json"
LEDGER_PATH = RUN_DIR / "run_ledger.json"
APPROVAL_PATH = RUN_DIR / "audits" / "delivery_approval.json"
RECEIPT_PATH = RUN_DIR / "receipts" / "delivery_receipts.json"
RUNTIME_STATE = Path(
    os.environ.get(
        "V43_RUNTIME_STATE",
        r"C:\Users\Administrator\.codex\skills\v4-3\scripts\runtime_state.py",
    )
)


def now_bj() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def external_name(client: dict) -> str:
    return f"{client['company']}_{client['grade']}_询盘分析报告_外销员版_{SOURCE['report_date']}.pdf"


def supply_name(client: dict) -> str:
    return f"{client['alias']}_{client['grade']}_询盘分析报告_供应链技术版_{SOURCE['report_date']}.pdf"


def attachment_name(client: dict) -> str:
    return f"{client['alias']}_{client['grade']}_询盘附件中文翻译_供应链版_{SOURCE['report_date']}.pdf"


def routes() -> dict[str, dict]:
    result = {
        "sales": {"env": "OKKI_WECHAT_WEBHOOK_KEY", "files": []},
        "group_1": {"env": "CEMENT_WECHAT_WEBHOOK_KEY", "files": []},
        "group_2": {"env": "LIME_WECHAT_WEBHOOK_KEY", "files": []},
        "group_3": {"env": "TAN_WECHAT_WEBHOOK_KEY", "files": []},
        "group_4": {"env": "CONCRETE_WECHAT_WEBHOOK_KEY", "files": []},
        "group_5": {"env": "C_LEVEL_WECHAT_WEBHOOK_KEY", "files": []},
    }
    env_to_group = {route["env"]: group for group, route in result.items()}
    for client in SOURCE["clients"]:
        if client["grade"].upper() != "C1":
            result["sales"]["files"].append(REPORT_DIR / external_name(client))
        route_env = client["supply_route"]
        if route_env not in env_to_group:
            raise RuntimeError(f"UNKNOWN_SUPPLY_ROUTE:{route_env}")
        supply_group = env_to_group[route_env]
        result[supply_group]["files"].append(REPORT_DIR / supply_name(client))
        if client.get("attachment_bundle_required") is True:
            result[supply_group]["files"].append(REPORT_DIR / attachment_name(client))
    result["sales"]["files"].append(
        REPORT_DIR / f"询盘汇总_外销员版_{SOURCE['report_date']}_{SOURCE['window_label']}.pdf"
    )
    result["group_5"]["files"].append(
        REPORT_DIR / f"询盘汇总_供应链技术版_{SOURCE['report_date']}_{SOURCE['window_label']}.pdf"
    )
    return {group: route for group, route in result.items() if route["files"]}


def webhook_key(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"WEBHOOK_KEY_MISSING:{name}")
    return value


def upload(key: str, path: Path) -> dict:
    url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media?key={key}&type=file"
    raw = path.read_bytes()
    boundary = "----CodexWeCom" + uuid.uuid4().hex
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="media"; filename="{path.name}"; filelength={len(raw)}\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode("utf-8")
    body = header + raw + f"\r\n--{boundary}--\r\n".encode("ascii")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        result = json.loads(response.read().decode("utf-8"))
    if result.get("errcode") != 0 or not result.get("media_id"):
        raise RuntimeError(f"UPLOAD_FAILED:{result.get('errcode')}:{result.get('errmsg')}")
    return result


def send(key: str, media_id: str) -> dict:
    url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={key}"
    data = json.dumps({"msgtype": "file", "file": {"media_id": media_id}}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))
    if result.get("errcode") != 0:
        raise RuntimeError(f"SEND_FAILED:{result.get('errcode')}:{result.get('errmsg')}")
    return result


def validate(route_map: dict[str, dict]) -> tuple[dict, list[tuple[str, Path, str]]]:
    audit = json.loads(AUDIT_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    if SOURCE["X"] != SOURCE["Y"] or SOURCE["X"] <= 0:
        raise RuntimeError("X_Y_GATE_FAILED")
    if audit.get("status") != "VALIDATED" or manifest.get("status") != "VALIDATED":
        raise RuntimeError("REPORT_GATE_NOT_VALIDATED")
    if not ledger.get("reports") or not all(
        report.get("state") in {"APPROVED_FOR_DELIVERY", "DELIVERED"}
        for report in ledger["reports"].values()
    ):
        raise RuntimeError("DELIVERY_NOT_APPROVED")
    report_by_filename = {
        Path(str(item.get("filename"))).name: report_id
        for report_id, item in ledger["reports"].items()
        if item.get("filename")
    }
    routed = [
        (group, path, report_by_filename.get(path.name, ""))
        for group, route in route_map.items()
        for path in route["files"]
    ]
    if any(not report_id for _, _, report_id in routed):
        raise RuntimeError("ROUTE_REPORT_ID_MAPPING_FAILED")
    group_by_report = {report_id: group for group, _, report_id in routed}
    for report_id, report in ledger["reports"].items():
        if report.get("artifact_kind") != "ATTACHMENT_BUNDLE":
            continue
        paired_report_id = str(report.get("paired_report_id", ""))
        if not paired_report_id or paired_report_id not in group_by_report:
            raise RuntimeError(f"ATTACHMENT_PAIR_MISSING:{report_id}")
        if group_by_report.get(report_id) == "sales":
            raise RuntimeError(f"ATTACHMENT_ROUTED_TO_SALES:{report_id}")
        if group_by_report.get(report_id) != group_by_report[paired_report_id]:
            raise RuntimeError(f"ATTACHMENT_ROUTE_MISMATCH:{report_id}")
    audited = {Path(item["file"]).name: item for item in audit["reports"]}
    if len(routed) != len(audited) or len({path.name for _, path, _ in routed}) != len(routed):
        raise RuntimeError("ROUTE_COUNT_OR_DUPLICATION_FAILED")
    if set(audited) != {path.name for _, path, _ in routed}:
        raise RuntimeError("ROUTE_AUDIT_SET_MISMATCH")
    for _, path, _ in routed:
        if not path.is_file() or path.stat().st_size < 2500:
            raise RuntimeError(f"FILE_INVALID:{path.name}")
        if any(word in path.name for word in ["预览", "测试", "_V4", "邮件短码"]):
            raise RuntimeError(f"FILENAME_INVALID:{path.name}")
        item = audited[path.name]
        if sha256(path) != item["sha256"]:
            raise RuntimeError(f"HASH_MISMATCH:{path.name}")
        bool_checks = [value for value in item.values() if isinstance(value, bool)]
        if bool_checks and not all(bool_checks):
            raise RuntimeError(f"FINAL_QA_FAILED:{path.name}")
        if item.get("contract_errors"):
            raise RuntimeError(f"CONTRACT_FAILED:{path.name}")
    approval = {
        "schema_version": "v4-2-delivery-approval-1",
        "run_id": RUN_ID,
        "approval_status": "APPROVED_FOR_DELIVERY",
        "approved_at_beijing": now_bj(),
        "X": SOURCE["X"],
        "Y": SOURCE["Y"],
        "files": [
            {"group": group, "report_id": report_id, "filename": path.name, "sha256": sha256(path)}
            for group, path, report_id in routed
        ],
    }
    write_json(APPROVAL_PATH, approval)
    manifest.update({"status": "READY_FOR_DELIVERY", "delivery_enabled": True})
    write_json(MANIFEST_PATH, manifest)
    return manifest, routed


def runtime_state_call(command: str, *extra: str) -> dict:
    if not RUNTIME_STATE.is_file():
        raise RuntimeError(f"RUNTIME_STATE_MISSING:{RUNTIME_STATE}")
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(RUNTIME_STATE),
            command,
            "--run-dir",
            str(RUN_DIR),
            *extra,
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown reconciliation error").strip()
        raise RuntimeError(f"RUNTIME_STATE_RECONCILIATION_FAILED:{detail}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {}


def finalize_runtime_state(receipt: dict) -> None:
    delivery_status = runtime_state_call("complete-delivery")
    if delivery_status.get("run_completion_state") == "RUN_COMPLETE":
        return
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    grades: dict[str, int] = {}
    for mail in ledger.get("mails", {}).values():
        grade = str(mail.get("final_grade", "未记录"))
        grades[grade] = grades.get(grade, 0) + 1
    group_success = {
        group: sum(item.get("status") == "SEND_SUCCEEDED" for item in route.get("files", []))
        for group, route in receipt.get("routes", {}).items()
    }
    brief = {
        "schema_version": "v4-3-run-brief-1",
        "run_id": RUN_ID,
        "status": "BRIEF_COMPLETED",
        "delivery_status": "DELIVERY_COMPLETE",
        "window": ledger.get("window"),
        "Y": delivery_status.get("Y"),
        "X": delivery_status.get("X"),
        "grade_counts": grades,
        "gpt_captured": delivery_status.get("gpt_captured", 0),
        "customer_report_count": sum(
            item.get("audience") in {"外销员版", "供应链技术版"}
            for item in ledger.get("reports", {}).values()
        ),
        "delivery_groups": group_success,
        "anomaly_count": 0,
        "created_at_beijing": now_bj(),
    }
    brief_path = RUN_DIR / "audits" / "run_brief.json"
    write_json(brief_path, brief)
    runtime_state_call("complete-run", "--brief-path", str(brief_path))


def main() -> None:
    route_map = routes()
    manifest, routed = validate(route_map)
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    previous = {}
    if RECEIPT_PATH.exists():
        try:
            previous = json.loads(RECEIPT_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            previous = {}
    previous_items = {
        (group, item.get("report_id"), item.get("filename"), item.get("sha256")): item
        for group, route in previous.get("routes", {}).items()
        for item in route.get("files", [])
    }
    expected_receipts = {
        (group, report_id, path.name, sha256(path)) for group, path, report_id in routed
    }
    successful_previous = {
        key for key, item in previous_items.items() if item.get("status") == "SEND_SUCCEEDED"
    }
    if previous.get("status") == "complete" and successful_previous == expected_receipts:
        finalize_runtime_state(previous)
        print(json.dumps({"status": "complete", "sent_files": len(routed), "reused_receipt": True}, ensure_ascii=False))
        return
    receipt = {
        "schema_version": "v4-2-wecom-receipt-1",
        "run_id": RUN_ID,
        "started_at_beijing": now_bj(),
        "status": "in_progress",
        "routes": {group: {"env": route["env"], "files": []} for group, route in route_map.items()},
    }
    failures: list[dict] = []
    for group, route in route_map.items():
        key = webhook_key(route["env"])
        for path in route["files"]:
            report_id = next(value for value_group, value_path, value in routed if value_group == group and value_path == path)
            pdf_sha = sha256(path)
            audience = ledger["reports"][report_id]["audience"]
            delivery_id = hashlib.sha256(
                f"{RUN_ID}|{group}|{audience}|{path.name}|{pdf_sha}".encode("utf-8")
            ).hexdigest()
            item = {
                "report_id": report_id,
                "filename": path.name,
                "sha256": pdf_sha,
                "target_group": group,
                "delivery_id": delivery_id,
                "bytes": path.stat().st_size,
                "status": "UPLOAD_STARTED",
            }
            receipt["routes"][group]["files"].append(item)
            previous_item = previous_items.get((group, report_id, item["filename"], item["sha256"]))
            if previous_item and previous_item.get("status") == "SEND_SUCCEEDED":
                item.update(previous_item)
                write_json(RECEIPT_PATH, receipt)
                continue
            if previous_item and previous_item.get("status") in {
                "UPLOAD_STARTED", "UPLOAD_SUCCEEDED", "DELIVERY_UNKNOWN"
            }:
                item.update(previous_item)
                item["status"] = "DELIVERY_UNKNOWN"
                item["error"] = "PREVIOUS_DELIVERY_RESULT_REQUIRES_MANUAL_RECONCILIATION"
                failures.append({"group": group, "filename": path.name, "error": item["error"]})
                write_json(RECEIPT_PATH, receipt)
                continue
            write_json(RECEIPT_PATH, receipt)
            try:
                uploaded = upload(key, path)
                item.update({"status": "UPLOAD_SUCCEEDED", "upload_errcode": uploaded.get("errcode")})
                write_json(RECEIPT_PATH, receipt)
                sent = send(key, uploaded["media_id"])
                item.update({"status": "SEND_SUCCEEDED", "send_errcode": sent.get("errcode"), "sent_at_beijing": now_bj()})
            except Exception as exc:
                safe = str(exc).replace(key, "***")
                item.update({"status": "DELIVERY_UNKNOWN", "error": safe, "failed_at_beijing": now_bj()})
                failures.append({"group": group, "filename": path.name, "error": safe})
            write_json(RECEIPT_PATH, receipt)
            time.sleep(0.4)
    groups = {
        group: sum(item.get("status") == "SEND_SUCCEEDED" for item in receipt["routes"][group]["files"])
        for group in route_map
    }
    sent_files = sum(groups.values())
    receipt.update({
        "status": "complete" if sent_files == len(routed) and not failures else "partial",
        "sent_files": sent_files,
        "groups": groups,
        "failures": failures,
        "completed_at_beijing": now_bj(),
    })
    write_json(RECEIPT_PATH, receipt)
    if receipt["status"] == "complete":
        finalize_runtime_state(receipt)
    print(json.dumps({"status": receipt["status"], "sent_files": sent_files, "groups": groups, "failures": failures}, ensure_ascii=False))
    if receipt["status"] != "complete":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
