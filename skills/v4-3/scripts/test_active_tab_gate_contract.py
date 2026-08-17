from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]


def test_new_or_claimed_tabs_must_be_active_before_gpt_input() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )
    gpt = (SKILL_ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")

    for content in (skill, stability, gpt):
        assert "ACTIVE_TAB_GATE" in content
        assert "tabs.selected().id" in content

    assert "首次进入 GPT 对话时" in skill
    assert "不得假定新建或接管标签会自动激活" in stability
    assert "再次核验当前活动标签" in gpt


def test_only_the_registered_dedicated_tab_can_be_used() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )
    gpt = (SKILL_ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")

    for content in (skill, stability, gpt):
        assert "DEDICATED_TAB_ONLY" in content
        assert "DEDICATED_TAB_READY" in content

    assert "用户已打开的普通标签不得直接用于自动化操作" in skill
    assert "专属标签登记 ID" in stability
    assert "GPT 专属标签" in gpt


def test_initial_or_recovered_tab_checks_page_health_before_execution() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )

    for content in (skill, stability):
        assert "首次就绪" in content
        assert "URL、标题和关键锚点" in content


def test_browser_control_uses_lightweight_detection_and_four_states() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )

    for content in (skill, stability):
        assert "1 至 2 个关键锚点" in content
        assert "不得读取整页 DOM 或生成全页截图" in content or "不得为首次检测读取整页 DOM 或生成全页截图" in content
        for state in ("PAGE_READY", "PAGE_LOADING", "PAGE_UNRESPONSIVE", "AUTH_BLOCKED"):
            assert state in content


def test_write_recovery_tab_limits_and_failure_evidence_are_explicit() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )

    for content in (skill, stability):
        assert "先核验结果，后决定是否重试" in content
        assert "一个 OKKI 专属标签" in content
        assert "一个 GPT 专属标签" in content
        assert "最后成功时间" in content
        assert "两级恢复结果" in content


def test_page_detection_waits_for_a_short_settle_period() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )
    gpt = (SKILL_ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")

    for content in (skill, stability, gpt):
        assert "等待 1 至 2 秒" in content
        assert "默认 1.5 秒" in content
    for content in (skill, stability):
        assert "不得在激活后立即检测" in content

    assert "稳定等待结束后" in skill


def test_settle_wait_is_only_for_initial_or_recovered_tab_readiness() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability = (SKILL_ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )
    gpt = (SKILL_ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")

    for content in (skill, stability, gpt):
        assert "DEDICATED_TAB_READY" in content
        assert "后续操作不再重复激活、等待或执行首次页面检测" in content
    assert "每次具体操作前均须重新过闸" not in skill
