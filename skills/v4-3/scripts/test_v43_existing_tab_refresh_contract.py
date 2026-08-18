#!/usr/bin/env python3
"""Regression contract for one focused dedicated OKKI/GPT tab per run."""

from __future__ import annotations

from pathlib import Path

from runtime_state import RunStateStore


ROOT = Path(__file__).resolve().parents[1]
SKILL = (ROOT / "SKILL.md").read_text(encoding="utf-8")
STABILITY = (ROOT / "references" / "stability-and-efficiency.md").read_text(encoding="utf-8")
GPT = (ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")
ALL = "\n".join((SKILL, STABILITY, GPT))


def test_one_dedicated_tab_per_role_and_real_foreground_focus_are_explicit() -> None:
    required = (
        "DEDICATED_TAB_ONLY",
        "FOCUS_CHROME_TAB_GATE",
        "focusChromeTab",
        "extensionInstanceId + tabId",
        "claimTab` 只取得自动化控制权",
        "一个 OKKI 专属标签和一个 GPT 专属标签",
        "FOCUS_CAPABILITY_UNAVAILABLE",
        "TAB_FOCUS_FAILED",
    )
    for marker in required:
        assert marker in ALL


def test_focus_then_refresh_gate_is_single_shot_and_identity_checked() -> None:
    for content in (SKILL, STABILITY, GPT):
        assert "DEDICATED_TAB_REFRESH_GATE" in content
        assert "等待 2 秒" in content
        assert "轻量检测" in content
    assert "当前前台标签" in ALL
    assert "URL" in ALL and "标题" in ALL and "关键元素" in ALL
    assert "不得逐动作重复" in ALL


def test_focus_implementation_uses_bundled_export_and_integer_open_tab_id() -> None:
    required = (
        "scripts/browser-client.mjs",
        "导入 `focusChromeTab`",
        "Number(openTab.id)",
        "Number.isInteger(tabId)",
        "不得传 `providerTabId`",
        "重新调用 `openTabs()`",
        "lastOpened",
        "目标标签的 `lastOpened` 必须晚于另一业务标签",
    )
    for marker in required:
        assert marker in ALL


def test_focus_acceptance_sequence_is_reproducible() -> None:
    required = (
        "OKKI_FOCUSED",
        "GPT_FOCUSED",
        "RETURNED_TO_OKKI",
        "等待 5 秒",
        "等待 2 秒后刷新",
        "再等待 5 秒",
        "foregroundConfirmed=true",
    )
    for marker in required:
        assert marker in ALL


def test_cleanup_distinguishes_task_created_and_user_owned_tabs() -> None:
    assert "本任务创建" in ALL
    assert "关闭" in ALL
    assert "用户原有" in ALL
    assert "释放控制权" in ALL
    assert "最多重建一次" in ALL


def test_runtime_declares_dedicated_tab_policy(tmp_path: Path) -> None:
    store = RunStateStore.initialize(tmp_path, run_id="r-dedicated", start="s", end="e")
    ledger = store.read_ledger()
    assert ledger["browser_page_gate"] == {
        "policy": "DEDICATED_TABS_ONE_PER_ROLE",
        "OKKI": "NOT_PREPARED",
        "GPT": "NOT_PREPARED",
    }
    source = (ROOT / "scripts" / "runtime_state.py").read_text(encoding="utf-8")
    assert source.count("EXISTING_TABS_ONLY") == 1  # legacy-ledger migration only


def test_old_existing_tab_only_contract_is_removed() -> None:
    forbidden = (
        "EXISTING_TAB_ONLY",
        "EXISTING_TAB_REFRESH_GATE",
        "复用用户已经打开的唯一 OKKI 页面和唯一 GPT 页面",
        "不得新建 OKKI 或 GPT 页面",
        "不得关闭页面、不得另开页面、不得循环刷新",
    )
    for marker in forbidden:
        assert marker not in ALL
