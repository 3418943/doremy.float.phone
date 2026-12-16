#!/usr/bin/env python3
"""Read the v2 Float local export manifest only; never extract or upload a backup."""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile, ZipFile

MODULES = frozenset({
    "chat", "settings", "characters", "desktop", "memory", "social",
    "apps", "resource_hub", "creative", "cache",
})
CORE = frozenset({"chat", "characters", "memory", "creative"})
SOURCE = re.compile(r"modules/([a-z_]+)/[0-9]{3}\.json")
MANIFEST_MAX = 64 * 1024


def findings(path: Path) -> tuple[list[str], list[str]]:
    notices: list[str] = []
    blockers: list[str] = []
    with ZipFile(path) as archive:
        names = Counter(info.filename for info in archive.infolist())
        if names["manifest.json"] != 1 or any(count > 1 for count in names.values()):
            raise ValueError()
        if archive.getinfo("manifest.json").file_size > MANIFEST_MAX:
            raise ValueError()
        with archive.open("manifest.json") as source:
            raw = source.read(MANIFEST_MAX + 1)
        if len(raw) > MANIFEST_MAX:
            raise ValueError()
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get("format") != "ai-phone-backup"
                or type(data.get("version")) is not int or data["version"] != 2
                or not isinstance(data.get("modules"), list)
                or not 1 <= len(data["modules"]) <= len(MODULES)):
            raise ValueError()
        expected = set()
        declared_ids = set()
        for entry in data["modules"]:
            if (not isinstance(entry, dict) or not isinstance(entry.get("id"), str)
                    or entry["id"] not in MODULES or entry["id"] in declared_ids
                    or type(entry.get("records")) is not int or entry["records"] < 0):
                raise ValueError()
            key = entry["id"]
            declared_ids.add(key)
            if key in CORE and entry["records"] == 0:
                notices.append(f"{key} 为 0 条：若原设备有这类内容，暂停切换。")
            expected.add(key)
        actual = {match[1] for name in names if (match := SOURCE.fullmatch(name))}
        if expected != actual:
            blockers.append("清单与 ZIP 内的模块目录不一致。")
        if missing := MODULES - expected:
            blockers.append("没有选择全部导出模块：" + ", ".join(sorted(missing)))
        media = data.get("mediaExcluded", False)
        days = data.get("dynamicImageDays")
        if type(media) is not bool or ("dynamicImageDays" in data and (type(days) is not int or days not in (3, 7))):
            raise ValueError()
        if media or days:
            blockers.append("媒体不完整：请关闭排除媒体，并把动态图片范围改成「全部」后重新导出。")
    return notices, blockers


def main() -> int:
    parser = argparse.ArgumentParser(description="仅在本地核对 Float v2 备份 ZIP 的清单，不读取数据条目。")
    parser.add_argument("zip", type=Path)
    args = parser.parse_args()
    try:
        notices, blockers = findings(args.zip)
    except (BadZipFile, OSError, RuntimeError, TypeError, ValueError, NotImplementedError, RecursionError, OverflowError):
        print("无法核对：需要一个可读的 Float v2 本地导出 ZIP。未读取模块内容。", file=sys.stderr)
        return 2
    for message in blockers + notices:
        print(message)
    if blockers:
        return 1
    print("清单检查无硬性阻塞；不代表备份内容完整或可恢复。仍需在隔离副本导入、重启并抽验。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
