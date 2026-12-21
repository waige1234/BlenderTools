"""离线比较两份 Blender MCP 客户端清单，只检查短名和输入声明。"""

import argparse
import json
from pathlib import Path


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 字段 {key!r}")
        result[key] = value
    return result


def _invalid_number(value):
    raise ValueError(f"非法 JSON 数值 {value}")


def read_catalog(path):
    """读取 UTF-8 清单，返回区分大小写的短名和原始输入声明。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"),
                          object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, list) or not entries:
            raise ValueError("根对象需要非空 entries 数组")
        result = {}
        for i, item in enumerate(entries):
            if not isinstance(item, dict):
                raise ValueError(f"entries[{i}] 必须是对象")
            for key in ("name", "input"):
                value = item.get(key)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"entries[{i}].{key} 必须是非空字符串")
            name = item["name"]
            if name != name.strip():
                raise ValueError(f"entries[{i}].name 含首尾空白")
            if name in result:
                raise ValueError(f"工具短名重复 {name!r}")
            result[name] = item["input"]
        return result
    except ValueError as exc:
        raise ValueError(f"{path} — {exc}") from exc


def compare(before, after):
    """忽略条目顺序和额外元数据，按字符串逐字比较输入声明。"""
    common = before.keys() & after.keys()
    changes = {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "input_changed": sorted(name for name in common if before[name] != after[name]),
    }
    counts = {key: len(names) for key, names in changes.items()}
    counts.update(before=len(before), after=len(after),
                  unchanged=len(common) - counts["input_changed"])
    return {"counts": counts, **changes}


def main():
    parser = argparse.ArgumentParser(
        description="离线核对两份 JSON 工具清单。退出码 0 无变化，1 有变化，2 输入错误。")
    parser.add_argument("before", type=Path, help="旧清单")
    parser.add_argument("after", type=Path, help="新清单")
    args = parser.parse_args()
    try:
        report = compare(read_catalog(args.before), read_catalog(args.after))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, sort_keys=True))
    return int(any(report[key] for key in ("added", "removed", "input_changed")))


if __name__ == "__main__":
    raise SystemExit(main())
