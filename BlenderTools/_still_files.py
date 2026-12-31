"""单帧目录的暂存、PNG 完整性核对与无覆盖交付。"""

from hashlib import sha256
import os
from pathlib import Path
from secrets import token_hex
import stat
import struct
import zlib

from . import _compositor_paths as paths
from ._core import QueryError, check_time, checked


def _valid(ok):
    if not ok:
        raise QueryError("INVALID_RENDER", "PNG 结构、尺寸、数据流或校验码不符")


def _regular(path):
    info = path.lstat()
    _valid(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
           not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def inspect_png(path, size, *, scanlines=None):
    """核对常规 RGB(A) 8/16 位非交错 PNG。逐块计算 CRC，限制解压内存。"""
    identity = _regular(path)
    _valid(45 <= identity[2] <= 512*1024*1024)
    digest = sha256()
    stream = zlib.decompressobj()
    count = 0
    stride = None
    with path.open("rb") as file:
        def read(n):
            data = file.read(n)
            _valid(len(data) == n)
            digest.update(data)
            return data

        _valid(read(8) == b"\x89PNG\r\n\x1a\n")
        while True:
            check_time()
            length, kind = struct.unpack(">I4s", read(8))
            _valid(length <= identity[2]-file.tell()-4)
            crc = zlib.crc32(kind)
            if stride is None:
                _valid(kind == b"IHDR" and length == 13)
                header = read(length)
                crc = zlib.crc32(header, crc)
                w, h, bits, mode, compression, method, interlace = struct.unpack(">IIBBBBB", header)
                _valid([w, h] == size and bits in (8, 16) and mode in (2, 6)
                       and not (compression or method or interlace))
                stride = 1+w*(3 if mode == 2 else 4)*(bits//8)
            else:
                _valid(kind != b"IHDR")
                remaining = length
                while remaining:
                    check_time()
                    data = read(min(remaining, 65536))
                    remaining -= len(data)
                    crc = zlib.crc32(data, crc)
                    if kind == b"IDAT":
                        while data:
                            check_time()
                            try:
                                raw = stream.decompress(data, 262144)
                            except zlib.error as error:
                                raise QueryError("INVALID_RENDER", "PNG 压缩流损坏") from error
                            _valid(not stream.unused_data and count+len(raw) <= stride*h
                                   and all(v < 5 for v in raw[(-count) % stride::stride]))
                            if scanlines is not None:
                                scanlines.extend(raw)
                            count += len(raw)
                            data = stream.unconsumed_tail
            _valid(crc == int.from_bytes(read(4), "big"))
            if kind == b"IEND":
                _valid(length == 0 and file.tell() == identity[2] and stream.eof and count == stride*h)
                break
    _valid(_regular(path) == identity)
    return dict(file=path.name, bytes=identity[2], size=size, bits=bits, channels=3 if mode == 2 else 4,
                sha256=digest.hexdigest())


def reserve(output):
    final, parent = paths.destination(output["directory"])
    if parent != output["parent"]:
        raise QueryError("UNSAFE_OUTPUT", "预检后父目录已变")
    folder = final.with_name("bt-"+token_hex(8))
    if any(len(os.fsencode(folder/name)) >= 250 for name in output["filenames"]):
        raise QueryError("UNSAFE_OUTPUT", "暂存文件路径过长")
    layout = dict(output, directory=str(folder), main=str(folder/"main.png"))
    return layout, paths.reserve(layout)


def verify(layout, stamp, names, size):
    folder = paths.verify(layout, stamp)
    if {p.name for p in folder.iterdir()} != set(names):
        raise QueryError("OUTPUT_MISMATCH", "实际输出文件清单与预检不同")
    return [inspect_png(folder/name, size) for name in checked(names)]


def release_empty(layout, stamp):
    # 错误现场只回收空目录。未知或不完整文件都留在原地。
    try:
        paths.release(layout, stamp)
    except (OSError, QueryError):
        pass
    return os.path.lexists(layout["directory"])


def deliver(output, layout, stamp, files):
    folder = paths.verify(layout, stamp)
    final, parent = paths.destination(output["directory"])
    if parent != output["parent"] or {p.name for p in folder.iterdir()} != {v["file"] for v in files}:
        raise QueryError("UNSAFE_OUTPUT", "交付前文件清单或父目录已变化")
    if os.name == "nt":
        # Windows 同卷目录改名在目标已经存在时失败。POSIX 的 rename 会替换空目录。
        folder.rename(final)
        # exFAT 改名后文件编号可能改变。核对卷与创建时间，再逐文件复算摘要。
        moved = paths.identity(final)
        _valid(moved[0] == stamp[0] and moved[2] == stamp[2])
        return moved
    target_stamp = paths.reserve(output)
    for item in files:
        dst = paths.verify(output, target_stamp)/item["file"]
        src = paths.verify(layout, stamp)/item["file"]
        _regular(src)
        os.link(src, dst, follow_symlinks=False)
        src.unlink()
    paths.release(layout, stamp)
    return target_stamp
