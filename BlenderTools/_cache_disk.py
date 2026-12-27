"""只读核对命名布料的本地点缓存。未知布局不猜测，不创建文件。"""

import os
from pathlib import Path
import re
import stat

from ._compositor_paths import _plain, identity
from ._core import QueryError, checked
from ._plans import digest
from ._textures import file_hash


MAX_FILES = 4096
MAX_BYTES = 64 * 1024 * 1024


def _layout(blend, row, risks):
    if "LINKED_OWNER" in risks and (row["use_disk_cache"] or row["use_external"]):
        risks.add("UNVERIFIED_LAYOUT")
        return None
    if row["use_external"]:
        risks.add("EXTERNAL_CACHE")
        return None
    if not row["use_disk_cache"]:
        return None
    path = Path(blend)
    if not blend:
        risks.add("UNSAVED_DISK_CACHE")
        return None
    if (not path.is_absolute() or blend.startswith(("//", "\\\\")) or path.suffix.lower() != ".blend"
            or not all(_plain(p) and p != ".." for p in path.parts[1:])
            or row["owner"]["kind"] != "CLOTH" or row["filepath"]
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", row["name"])
            or not 0 <= row["index"] <= 99 or row["frame_step"] != 1
            or not 1 <= row["frame_start"] <= row["frame_end"] <= 999999):
        risks.add("UNVERIFIED_LAYOUT")
        return None
    folder = path.parent/("blendcache_"+path.stem)
    if len(os.fsencode(folder/filename(row, row["frame_end"]))) >= 250:
        risks.add("UNVERIFIED_LAYOUT")
        return None
    return folder


def filename(row, frame):
    return f'{row["name"]}_{frame:06d}_{row["index"]:02d}.bphys'


def _signature(path, budget, inspect_content):
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return None, "UNSAFE_CACHE_FILE"
    stamp = [before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns]
    if not inspect_content:
        return stamp, None
    if before.st_size > budget[0]:
        return stamp, "CACHE_SCAN_LIMIT"
    budget[0] -= before.st_size
    with path.open("rb") as file:
        if before.st_size < 20 or file.read(8) != b"BPHYSICS":
            return stamp, "BAD_CACHE_HEADER"
    stamp.append(file_hash(path))
    after = path.lstat()
    if stamp[:4] != [after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns]:
        return stamp, "CACHE_FILE_CHANGED"
    return stamp, None


def _directory(folder):
    for parent in reversed(folder.parents):
        identity(parent)
    try:
        folder.lstat()
    except FileNotFoundError:
        return {}, None
    stamp = identity(folder)
    found = {}
    for path in checked(folder.iterdir()):
        key = path.name.casefold()
        if key in found or len(found) >= MAX_FILES:
            raise ValueError("ambiguous or oversized cache directory")
        found[key] = path
    if identity(folder) != stamp:
        raise ValueError("directory changed")
    return found, stamp


def inspect(blend, rows, risks, *, inspect_content):
    """共享一个目录清单和扫描预算。对所有槽检查冲突，最后才分页。"""
    manifest = {}
    claimed = {}
    reports = {}
    budget = [MAX_BYTES]
    remaining = MAX_FILES
    for i, row in enumerate(checked(rows)):
        if row["model"] != "POINT_CACHE":
            continue
        folder = _layout(blend, row, risks[i])
        if folder is None:
            continue
        start, end = row["frame_start"], row["frame_end"]
        size = end-start+1
        entry = reports[i] = dict(directory=str(folder), first=filename(row, start), last=filename(row, end),
                                  expected=size, present=None, missing=None, missing_sample=[], conflicts=[],
                                  content_requested=inspect_content, signature=None)
        if size > remaining:
            risks[i].add("CACHE_SCAN_LIMIT")
            continue
        remaining -= size
        for frame in checked(range(start, end+1)):
            key = filename(row, frame).casefold()
            other = claimed.setdefault(key, i)
            if other != i:
                risks[other].add("CACHE_PATH_COLLISION")
                risks[i].add("CACHE_PATH_COLLISION")
                for a, b in ((other, i), (i, other)):
                    peers = reports[a]["conflicts"]
                    if b not in peers and len(peers) < 8:
                        peers.append(b)
        try:
            if folder not in manifest:
                manifest[folder] = _directory(folder)
            found, stamp = manifest[folder]
            present = []
            for frame in checked(range(start, end+1)):
                name = filename(row, frame)
                path = found.get(name.casefold())
                if path is None:
                    if len(entry["missing_sample"]) < 8:
                        entry["missing_sample"].append(frame)
                    continue
                if path.name != name:
                    risks[i].add("CACHE_CASE_ALIAS")
                signature, warning = _signature(path, budget, inspect_content)
                if warning:
                    risks[i].add(warning)
                present.append((path.name, signature))
            if stamp is not None and identity(folder) != stamp:
                raise ValueError("directory changed")
            entry.update(present=len(present), missing=size-len(present), signature=digest([stamp, present]))
            if present:
                risks[i].add("CACHE_FILES_PRESENT")
                if not row["is_baked"]:
                    risks[i].add("UNBAKED_DISK_FILES_AT_RISK")
            if len(present) != size and (present or row["is_baked"]):
                risks[i].add("CACHE_FRAMES_MISSING")
        except (QueryError, OSError, ValueError) as error:
            if isinstance(error, QueryError) and error.code == "TIMEOUT":
                raise
            risks[i].add("UNVERIFIED_CACHE_PATH")
    return reports
