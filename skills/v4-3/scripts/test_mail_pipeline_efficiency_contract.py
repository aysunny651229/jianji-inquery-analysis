#!/usr/bin/env python3
"""Regression checks for the V4-2 high-efficiency mail pipeline contract."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    main_text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    stability_text = (ROOT / "references" / "stability-and-efficiency.md").read_text(
        encoding="utf-8"
    )
    gpt_text = (ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")
    combined = "\n".join((main_text, stability_text, gpt_text))

    required_markers = (
        "冻结 ID → 正文一次读取并缓存 → 全量分析 → 集中删除并核验 D/E/N → 提前启动符合条件的 GPT 作业 → 批量写标签 → 批量恢复未读 → 按稳定 ID 逐封终检 → CUSTOMER_READY 客户报告 / X=Y 窗口汇总",
        "最多同时保留 5 个由本技能打开的邮件详情页",
        "不得读取或遍历整个收件箱 DOM",
        "收起 OKKI AI、往来信件或其他遮挡标签菜单的侧栏",
        "收件箱顶部固定的“标记为”入口",
        "共同标签写入批次最多包含 5 个稳定 mail_id",
        "每个保留邮件批次只执行一次批量恢复未读",
        "最终仍按稳定 mail_id 逐封核验未读状态",
        "批次末尾只重试一次",
        "无需等待 X=Y 即可启动",
        "客户级 PDF 按主文件的 `CUSTOMER_READY` 闸门生成与交付",
        "持久化 `GENERATING` 并主动释放 GPT 页面和浏览器写锁",
        "不得操作 OKKI",
        "只对已通过报告矩阵的有效询盘读取安全附件",
        "阶段耗时",
        "重试次数",
    )
    missing = [marker for marker in required_markers if marker not in combined]

    obsolete_markers = (
        "先闭环保留在收件箱的 `AA/A/B/C/C1`，再按稳定 `mail_id` 分组集中删除 `D/E/N`",
        "非边界邮件的 GPT 原文仍在邮件闭环后独立生成",
        "PDF 生成与交付仍必须等待 X=Y",
        "正式报告清单、PDF 与交付仍以 `X=Y` 为闸门",
    )
    obsolete = [marker for marker in obsolete_markers if marker in combined]

    if missing or obsolete:
        print("MAIL_PIPELINE_EFFICIENCY_CONTRACT=FAIL")
        for marker in missing:
            print(f"- missing: {marker}")
        for marker in obsolete:
            print(f"- obsolete: {marker}")
        return 1

    print("MAIL_PIPELINE_EFFICIENCY_CONTRACT=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
