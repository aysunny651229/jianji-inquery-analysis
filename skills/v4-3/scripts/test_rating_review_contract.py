from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "SKILL.md").read_text(encoding="utf-8")
GPT = (ROOT / "references" / "gpt-part2.md").read_text(encoding="utf-8")
DEEP = (ROOT / "references" / "deep-background-and-delivery.md").read_text(encoding="utf-8")


def require(text: str, value: str, failures: list[str]) -> None:
    if value not in text:
        failures.append(f"缺少规则：{value}")


def main() -> None:
    failures: list[str] = []
    for value in (
        "形成 `provisional_V/C/M/R` 与 `provisional_grade`，只写入私有台账，不写入 OKKI",
        "机会价值 `V`（0–100）",
        "证据可信度 `C`（0–100）",
        "询盘成熟度 `M`（0–100）",
        "风险状态 `R`（`CLEAR/REVIEW/BLOCK`）",
        "阈值上下 5 分",
        "高潜力 C1",
        "Codex 只采信可复核事实，不直接采用 Chat 给出的等级",
        "核心业务匹配 25；潜在合同规模/供货范围 25；决策链影响力 20；战略市场/示范价值 15；复购或组合机会 15",
        "主体/注册/域名一致性 30；联系人/职务/公司关联 20；项目/工厂/招标/需求可验证性 30；跨来源一致性 20",
        "范围 25；参数/数量 25；终端业主/地点/现有装置 20；阶段/预算/时间/实施条件 20；决策角色/商务条件/回复路径 10",
        "`V>=85` 且 `C>=80`",
        "`V>=70`、`C>=65`",
        "`V>=50`、`C>=40`",
        "`C>=60` 且 `V<50`",
        "M1=75–100",
        "AA/A+M1/M2=`P1`",
        "平均评级耗时、GPT 评级复核率、GPT 事实导致的改级率、实体缓存命中率和人工改级率",
        "垃圾询盘判定闸门",
        "四项及以上相互独立的强垃圾特征",
        "同一事实链只计一项",
        "任一强反证成立即禁止自动判 D",
        "不得因免费邮箱、正文简短、拼写错误、官网一次打不开或单一地域差异自动判 D",
        "`spam_gate=D`",
        "不进入 `RATING_REVIEW_QUEUE`、GPT、公开深度研究或报告队列",
        "GENSIS 型目录采集邮件",
        "final_grade_status=FINAL_GRADE_READY",
        "终评后只执行一次评级写回",
        "跨两级及以上，或从 AA/A/B/C/C1 改为 D/E/N",
        "PENDING(reason=GPT_RATING_REVIEW_UNAVAILABLE)",
        "禁止先写初验、再改标签",
        "非评级边界邮件的 `MAIL_CLOSURE`",
        "final_grade_write_intent",
        "WRITE_INTENT_SAVED → WRITE_STARTED",
        "状态进入 `WRITE_UNKNOWN` 并记录 `reason=FINAL_GRADE_WRITE_UNKNOWN`",
        "不得盲目再次点击",
    ):
        require(MAIN, value, failures)

    for value in (
        "客户资料正文 → 末尾另起一行写 `背调`",
        "不得追加评级标准、章节要求、写作要求、禁止事项或其他特殊指令",
        "Codex 只把可独立复核的事实加入评级事实包",
        "provisional_grade",
        "final_grade",
    ):
        require(GPT, value, failures)

    for value in (
        "公开研究在 `FINAL_GRADE_READY` 前可作为四轴评级证据包的一部分",
        "Chat 背调只提供候选事实和来源",
        "跨两级以上或改为 D/E/N 时按主文件转人工复核",
    ):
        require(DEEP, value, failures)

    if "快速评级（唯一的 OKKI 写回依据）" in MAIN:
        failures.append("仍保留旧的快速评级唯一写回标题")
    if "GPT_PART3_QUEUE` 不阻塞邮件闭环" in MAIN:
        failures.append("仍保留无条件 GPT 不阻塞邮件闭环规则")
    if "仍完全遵守本节“快速评级”规则" in MAIN:
        failures.append("仍引用已经废止的快速评级术语")
    if "| `D` | 有硬证据确认虚假、恶意、钓鱼、欺诈或不存在真实业务意图" in MAIN:
        failures.append("D 仍仅限硬证据，未纳入高置信批量垃圾询盘")
    for forbidden in (
        "并明确要求只返回主体、经营、项目、联系人、公开来源、风险和待确认事项，不进行客户评级",
        "提示词必须要求“不进行客户评级”",
        "只做事实背调、不进行客户评级的指令",
    ):
        if forbidden in MAIN or forbidden in GPT or forbidden in DEEP:
            failures.append(f"仍向 1111 追加特殊要求：{forbidden}")

    if failures:
        print("RATING_REVIEW_CONTRACT=FAIL")
        for failure in failures:
            print(f"- {failure}")
        raise SystemExit(1)
    print("RATING_REVIEW_CONTRACT=PASS")


if __name__ == "__main__":
    main()
