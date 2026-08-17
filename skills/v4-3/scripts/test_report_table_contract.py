from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "SKILL.md").read_text(encoding="utf-8")
LAYOUT = (ROOT / "references" / "email-body-layout.md").read_text(encoding="utf-8")


def require(text: str, value: str, failures: list[str]) -> None:
    if value not in text:
        failures.append(f"缺少规则：{value}")


def main() -> None:
    failures: list[str] = []

    for value in (
        "Part 1｜外销员询盘分析报告",
        "Part 1｜供应链/工程师询盘分析报告",
        "固定五个物理行",
        "第一行：左侧 `客户名称`，右侧 `报告编号`，值固定为 `秘-{mail_id}`",
        "第二行：左侧 `产品方向`，右侧 `项目所在地`",
        "第三行：`需求概览`，内容横跨整行",
        "第四行：左侧 `重要性评级说明`，右侧 `询盘成熟度说明`",
        "第五行：`跟进优先级说明`，内容横跨整行",
        "三项评级说明属于五行基本信息表内部",
        "询盘时间：YYYY-MM-DD HH:mm",
        "基本信息表不得出现“报告用途”，不得增加“询盘类型”",
        "不得增加“询盘类型”",
        "Part 1 第八节“签字与复核”",
        "Part 1 固定为八节且连续编号",
        "六、内部推进计划",
        "七、资料与报价边界",
        "角色｜姓名｜签字 / 日期｜复核意见",
    ):
        require(MAIN, value, failures)

    for value in (
        "五行基本信息表",
        "第 1 行｜客户名称｜报告编号",
        "第 2 行｜产品方向｜项目所在地",
        "第 3 行｜需求概览",
        "第 4 行｜重要性评级说明｜询盘成熟度说明",
        "第 5 行｜跟进优先级说明",
        "评级说明不得放在表格下方",
        "基本信息表上方只显示一行右对齐普通文本：`询盘时间：YYYY-MM-DD HH:mm`",
        "一级章节深蓝标题条使用 `181.0 mm`",
        "全部表格统一为 `177.0 mm`",
        "左右坐标为 `16.5–193.5 mm`",
        "相对一级章节条左右各内缩 `2.0 mm`",
        "Part 1 第八节独立签字表",
        "一级标题只使用连续的一至八",
        "时点｜责任人｜动作｜输出",
        "资料｜用途｜当前状态",
        "上一内容区底部到下一条深蓝章节条固定留白 `2.0 mm`",
        "深蓝章节条底部到所属正文或表格顶部固定留白 `1.2 mm`",
        "六、内部推进计划”“七、资料与报价边界”“八、签字与复核”组成动态尾部组",
        "不得使用固定高度条件分页",
    ):
        require(LAYOUT, value, failures)

    obsolete = (
        "第一行：`客户名称`，内容横跨整行",
        "第二行：`报告用途`，内容横跨整行",
        "第一行：左侧 `客户名称`，右侧 `报告用途`",
        "报告编号：秘-{mail_id}　询盘时间：YYYY-MM-DD HH:mm",
        "表格后紧接三行简短说明",
        "五行表下方紧接三行简短评级说明",
    )
    for value in obsolete:
        if value in MAIN or value in LAYOUT:
            failures.append(f"仍存在旧头部表格规则：{value}")

    for value in (
        "紧邻的深蓝表头行都必须横贯完整 `181.0 mm`",
        "两者左边缘、右边缘分别完全对齐",
    ):
        if value in MAIN or value in LAYOUT:
            failures.append(f"仍存在旧表格宽度规则：{value}")

    if "询盘类型" in LAYOUT and "不得增加“询盘类型”" not in LAYOUT:
        failures.append("排版细则重新引入了询盘类型字段")

    if failures:
        print("REPORT_TABLE_CONTRACT=FAIL")
        for failure in failures:
            print(f"- {failure}")
        raise SystemExit(1)

    print("REPORT_TABLE_CONTRACT=PASS")


if __name__ == "__main__":
    main()
