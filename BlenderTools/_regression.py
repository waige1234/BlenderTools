"""在同一现场只读重跑质量检查。比较业务预期，不把执行异常当成负样例命中。"""

from ._core import QueryError, checked
from ._queries import _invalid


TOOLS = ("asset_check", "rig_check", "animation_check")
VERDICTS = ("PASS", "FAIL", "EMPTY")
MAX_CASES = 32


def _case(case, index):
    from . import _prepare, _QUALITY_RULES

    if type(case) is not dict or set(case) - {"tool", "args", "expect", "violations"}:
        _invalid("cases", f"第 {index} 项需要工具、参数和预期")
    tool = case.get("tool")
    expect = case.get("expect", "PASS")
    if type(tool) is not str or tool not in TOOLS:
        _invalid("cases", f"第 {index} 项仅允许三项质量检查")
    if type(expect) is not str or expect not in VERDICTS:
        _invalid("cases", "expect 须为 PASS、FAIL 或 EMPTY")
    groups = case.get("violations", {})
    if type(groups) is not dict:
        _invalid("cases", "violations 须为规则组与预期违规条数的字典")
    for name, count in groups.items():
        if type(name) is not str or name not in _QUALITY_RULES[tool] or type(count) is not int or count < 0:
            _invalid("cases", f"第 {index} 项规则组或条数无效")
        if count and expect != "FAIL":
            _invalid("cases", "只有 FAIL 可以预期正数违规")
    if expect == "FAIL" and groups.keys() == _QUALITY_RULES[tool].keys() and not any(groups.values()):
        _invalid("cases", "FAIL 与全部规则组零违规矛盾")
    return tool, expect, dict(groups), _prepare(tool, case.get("args", {}))


def quality_regression(*, cases=None):
    """按顺序只读重跑 asset_check、rig_check、animation_check，默认预期三项均 PASS。

    cases 为 1 至 32 个字典，tool 必填，args 为原查询参数，expect 为 PASS、FAIL 或 EMPTY。
    violations 可指定需精确比较的规则组条数。全量比较，原检查的分页只影响明细。
    MATCH 表示全部预期命中。MISMATCH 保留逐项差异并继续。执行错误停止并返回原错误码。
    仅保留小摘要。要在用例之间取消或保留部分结果，每步传一个用例给 start_task。
    """
    if cases is None:
        cases = [dict(tool=tool) for tool in TOOLS]
    if type(cases) is not list or not 1 <= len(cases) <= MAX_CASES:
        _invalid("cases", "需要 1 至 32 个质量检查用例")
    prepared = [_case(case, i) for i, case in enumerate(checked(cases))]

    def read():
        from . import _read
        rows = []
        for i, (tool, expect, groups, operation) in enumerate(checked(prepared)):
            try:
                result = _read(operation)["data"]
            except QueryError as exc:
                raise QueryError(exc.code, str(exc), case_index=i, tool=tool, cause=exc.details) from exc
            actual = result["status"]
            counts = result["violations"]
            differences = [name for name, count in groups.items() if counts[name] != count]
            rows.append(dict(index=i, tool=tool, expected=expect, actual=actual,
                             expected_violations=groups, violations=counts, differing_groups=differences,
                             matched=actual == expect and not differences, total=result["total"],
                             report_digest=result["report_digest"]))
        mismatches = [row["index"] for row in rows if not row["matched"]]
        return dict(status="MISMATCH" if mismatches else "MATCH", matched=not mismatches,
                    total=len(rows), mismatches=mismatches, items=rows)
    return read
