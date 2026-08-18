from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "SKILL.md").read_text(encoding="utf-8")
STABILITY = (ROOT / "references" / "stability-and-efficiency.md").read_text(encoding="utf-8")
GPT = (ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")
ALL = "\n".join((MAIN, STABILITY, GPT))


def test_skill_does_not_claim_scheduler_is_deployed():
    assert "规则写入技能不等于外部调度器已经部署" in ALL
    assert "UNATTENDED_RUNTIME_READY" not in ALL


def test_fast_health_check_is_cached_and_bounded():
    assert "FAST_HEALTH_CHECK" in ALL
    assert "10 秒" in ALL
    assert "同一触发内复用" in ALL


def test_browser_work_has_no_fixed_total_time_cutoff():
    assert "浏览器活动预算默认 12 分钟" not in ALL
    assert "每次浏览器活动预算默认 12 分钟" not in ALL
    assert "不设置固定的浏览器总活动时长上限" in MAIN
    assert "持续运行直至 `RUN_COMPLETE`" in ALL
    assert "运行锁防止并发" in ALL
    assert "每个阶段完成后立即原子落盘" in ALL


def test_browser_recovery_focuses_and_rebuilds_each_dedicated_role_at_most_once():
    assert "专属标签 10 秒有界恢复合同" in ALL
    assert "前台聚焦" in ALL
    assert "最多重建一次" in ALL
    assert "不得循环刷新或无限新建" in ALL
    assert "结束本次触发" in ALL


def test_human_review_blocks_new_windows_until_previous_run_has_auditable_terminal_state():
    assert "HUMAN_REVIEW_QUEUE" in ALL
    assert "PARTIAL_CLOSED" in ALL
    assert "未完成任务不得被后续新任务越过" in ALL


def test_gpt_capture_is_resumable_without_duplicate_submission():
    for marker in ("READY_TO_SUBMIT", "SUBMITTED", "GENERATING", "COPY_READY", "CAPTURED"):
        assert marker in ALL
    assert "前15秒每3秒" in ALL
    assert "15—60秒每5秒" in ALL


def test_unadopted_watchdog_rules_are_removed():
    assert "watchdog_interval_minutes" not in ALL
    assert "看门狗" not in ALL
    assert "morning_summary_time" not in ALL


def test_customer_reports_can_progress_independently_of_window_summary():
    assert "CUSTOMER_READY" in ALL
    assert "窗口汇总仍以 X=Y 为闸门" in ALL
    assert "同一客户全部来源邮件" in ALL


def test_previous_run_must_finish_before_a_new_run_starts():
    for content in (MAIN, STABILITY):
        assert "PREVIOUS_RUN_COMPLETION_GATE" in content
        assert "不得创建或冻结新任务" in content
        assert "最早未完成" in content
        assert "交付回执" in content

    assert "run_ledger.json" in MAIN
    assert "run_manifest.json" in MAIN
    assert "delivery_receipts.json" in MAIN
    assert "run_status.json`、`RUN_OUTPUT_MANIFEST.json` 与 `window_cursor.json` 均为废止" in MAIN
    assert "BRIEF_COMPLETED" in MAIN
    assert "RUN_COMPLETE" in MAIN


def test_legacy_global_blocking_phrases_are_removed():
    forbidden = (
        "PDF 生成与交付仍必须等待 X=Y",
        "正式报告清单、PDF 与交付仍以 `X=Y` 为闸门",
        "最终报告清单仍须等待 `X=Y` 冻结",
        "必须优先恢复最早未闭环的 `run_id`，没有才创建新窗口",
        "发送后每 3 秒检查一次本次提示词之后的最后一条助手回复",
    )
    for phrase in forbidden:
        assert phrase not in ALL
