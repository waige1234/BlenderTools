"""从项目根目录运行 python -m BlenderTools 查看离线帮助。"""

import argparse
import json

from . import catalog, help


def main():
    parser = argparse.ArgumentParser(description="离线查看 BlenderTools 接口和读写属性。")
    commands = parser.add_subparsers(dest="command")
    listing = commands.add_parser("catalog", help="列出签名，可按名称或说明过滤")
    listing.add_argument("query", nargs="?")
    detail = commands.add_parser("help", help="查看单个查询的参数、字段与示例")
    detail.add_argument("tool")
    args = parser.parse_args()
    result = help(args.tool) if args.command == "help" else catalog(getattr(args, "query", None))
    try:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except UnicodeEncodeError:
        print(json.dumps(result, ensure_ascii=True, indent=2))
    return 2 if isinstance(result, dict) and not result.get("ok", True) else 0


if __name__ == "__main__":
    raise SystemExit(main())
