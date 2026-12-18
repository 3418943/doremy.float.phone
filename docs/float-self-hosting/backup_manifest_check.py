#!/usr/bin/env python3
"""Check a local Float v2 ZIP. Read payloads only on explicit opt-in, never upload or extract to disk."""
import argparse
import hashlib
import zlib
from datetime import datetime
import json
import re
import sys
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile, ZipFile, ZIP_STORED, ZIP_DEFLATED

MODULES = frozenset({
    "chat", "settings", "characters", "desktop", "memory", "social",
    "apps", "resource_hub", "creative", "cache",
})
CORE = frozenset({"chat", "characters", "memory", "creative"})
SOURCE = re.compile(r"modules/([a-z_]+)/[0-9]{3}\.json")
MANIFEST_MAX = 64 * 1024



# Pinned to DATA_MODULES in d0104ef7. Each normal source is always exported,
# including an unused/empty DB. settings/900 is an optional LOCAL-ONLY KV source.
SOURCES = {
    "chat": ("AiPhoneChatDB", "AiPhoneMediaCacheDB", "AiPhoneQaDB", "kv", "localStorage"),
    "settings": ("AiPhoneSettingsDB", "kv", "localStorage"),
    "characters": ("kv",),
    "desktop": ("AiPhoneMascotDB", "ai_phone_theme_db_v1", "kv"),
    "memory": ("ai_phone_memory_db_v1", "kv", "localStorage"),
    "social": ("AiPhoneMomentsDB", "kv"),
    "apps": ("reading-db", "reading-raw-files", "reading-appearance-assets",
             "ai_phone_music_db_v1", "kv"),
    "resource_hub": ("kv",),
    "creative": ("AiPhoneStoryDB", "AiPhoneVnDB", "AiPhoneMapDB", "AiPhoneDwellingDB",
                 "AiPhoneCheckPhoneDB", "world-builder-scenes", "world-builder-models", "kv"),
    "cache": ("kv", "localStorage"),
}
MEDIA = re.compile(r"media/([a-f0-9]{64})\.bin")
SOURCE_MAX = 64 * 1024 * 1024


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def media_refs(value, refs):
    if isinstance(value, list):
        for item in value:
            media_refs(item, refs)
    elif isinstance(value, dict):
        if value.get("__aiPhoneMediaRef") is True:
            ref = value.get("ref")
            if (not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{64}", ref)
                    or value.get("encoding") not in ("blob", "dataurl")):
                raise ValueError()
            refs.add(ref)
        else:
            for child in value.values():
                media_refs(child, refs)


def source_stats(archive, name, module, kind):
    info = archive.getinfo(name)
    if info.file_size > SOURCE_MAX:
        raise ValueError()
    raw = archive.read(info)
    item = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if (not isinstance(item, dict) or item.get("moduleId") != module
            or not isinstance(item.get("sources"), list) or len(item["sources"]) != 1):
        raise ValueError()
    source = item["sources"][0]
    if not isinstance(source, dict) or "error" in source:
        raise ValueError()
    refs = set()
    count = 0
    if kind in ("kv", "localStorage"):
        if source.get("type") != kind or not isinstance(source.get("records"), list):
            raise ValueError()
        for row in source["records"]:
            if (not isinstance(row, dict) or not isinstance(row.get("key"), str)
                    or not isinstance(row.get("value"), str)):
                raise ValueError()
            value = row["value"]
            if re.search(r'"__aiPhoneMediaRef"\s*:', value):
                media_refs(json.loads(value, object_pairs_hook=unique_object), refs)
            count += 1
    else:
        if (source.get("type") != "indexeddb" or source.get("dbName") != kind
                or not isinstance(source.get("stores"), list)):
            raise ValueError()
        for store in source["stores"]:
            if (not isinstance(store, dict) or not isinstance(store.get("name"), str)
                    or not isinstance(store.get("records"), list)):
                raise ValueError()
            count += len(store["records"])
            media_refs(store["records"], refs)
    return count, len(raw), refs


def deep_check(archive, data):
    """Opt in only. Check the current local exporter layout, not arbitrary ZIPs."""
    names = {item.filename for item in archive.infolist() if not item.is_dir()}
    if any(item.orig_filename != item.filename or item.flag_bits & 1 or
           item.compress_type not in (ZIP_STORED, ZIP_DEFLATED) for item in archive.infolist()):
        raise ValueError()
    entries = {item["id"]: item for item in data["modules"]}
    if set(entries) != set(SOURCES) or not isinstance(data.get("createdAt"), str):
        raise ValueError()
    datetime.strptime(data["createdAt"], "%Y-%m-%dT%H:%M:%S.%fZ")
    sizes = {}
    for name in names:
        match = MEDIA.fullmatch(name)
        if not match:
            continue
        digest = hashlib.sha256()
        with archive.open(name) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != match[1]:
            raise ValueError()
        sizes[match[1]] = archive.getinfo(name).file_size
    remaining = names - {"manifest.json"} - {f"media/{ref}.bin" for ref in sizes}
    seen = set()
    total_count = total_bytes = 0
    for module, kinds in SOURCES.items():
        count = size = 0
        sources = dict(enumerate(kinds))
        if module == "settings" and "modules/settings/900.json" in remaining:
            sources[900] = "kv"
        for index, kind in sources.items():
            name = f"modules/{module}/{index:03}.json"
            if name not in remaining:
                raise ValueError()
            remaining.remove(name)
            rows, length, refs = source_stats(archive, name, module, kind)
            if refs - sizes.keys():
                raise ValueError()
            # Float deduplicates within each source for counting bytes, but
            # across the whole archive for physical media entry storage.
            count += rows
            size += length + sum(sizes[ref] for ref in refs)
            seen.update(refs)
        entry = entries[module]
        if (not isinstance(entry.get("label"), str) or type(entry.get("bytes")) is not int
                or entry["bytes"] != size or entry["records"] != count):
            raise ValueError()
        total_count += count
        total_bytes += size
    if (remaining or seen != sizes.keys() or type(data.get("totalRecords")) is not int
            or type(data.get("totalBytes")) is not int or data["totalRecords"] != total_count
            or data["totalBytes"] != total_bytes):
        raise ValueError()


def findings(path: Path, *, deep=False) -> tuple[list[str], list[str]]:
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
        data = json.loads(raw, object_pairs_hook=unique_object)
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
        if deep and not blockers:
            deep_check(archive, data)
    return notices, blockers


def main() -> int:
    parser = argparse.ArgumentParser(description="本地核对 Float v2 ZIP。默认仅读清单。")
    parser.add_argument("zip", type=Path)
    parser.add_argument("--deep", action="store_true", help="额外在本地读取模块与媒体，核对数据源、记录数和媒体哈希。")
    args = parser.parse_args()
    try:
        notices, blockers = findings(args.zip, deep=args.deep)
    except (BadZipFile, OSError, RuntimeError, TypeError, ValueError, NotImplementedError, RecursionError, OverflowError, zlib.error, EOFError):
        if args.deep:
            print("深检未通过：请核查版本、数据源读取错误、模块和媒体完整性或单源大小限制。保留原件，暂勿切换。", file=sys.stderr)
            return 2
        print("无法核对：需要一个可读的 Float v2 本地导出 ZIP。未读取模块内容。", file=sys.stderr)
        return 2
    for message in blockers + notices:
        print(message)
    if blockers:
        return 1
    if args.deep:
        print("数据源、记录数、字节数和媒体引用核对一致。仍需隔离恢复、重启和抽验，不代表旧设备资料齐全。")
        return 0
    print("清单检查无硬性阻塞；不代表备份内容完整或可恢复。仍需在隔离副本导入、重启并抽验。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
