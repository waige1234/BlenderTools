"""烘焙输出候选的只读检查。既不预留路径，也不创建探测文件。"""

import os
from pathlib import Path
import stat

from ._compositor_paths import _plain, identity
from ._core import QueryError, checked
from ._queries import _invalid
from ._shaders import _text


def options(directory, names):
    if directory is not None:
        _text("output_dir", directory)
    if names is None:
        return None
    if directory is None or type(names) not in (tuple, list) or not 1 <= len(names) <= 32:
        _invalid("filenames", "请提供输出目录及 1 至 32 个 PNG 文件名")
    for name in names:
        _text("filenames", name)
        if not _plain(name) or Path(name).suffix.lower() != ".png":
            _invalid("filenames", "仅接受单层普通 PNG 文件名")
    return list(names)


def _permission(folder):
    if os.name != "nt":
        return "ALLOWED" if os.access(folder, os.W_OK | os.X_OK) else "DENIED"
    # Windows 的 os.access(W_OK) 不核对目录 ACL。只打开已有目录，申请 FILE_ADD_FILE 权限。
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel.CreateFileW
    handle.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    fd = handle(str(folder), 2, 7, None, 3, 0x02000000, None)
    if fd == wintypes.HANDLE(-1).value:
        return "DENIED" if ctypes.get_last_error() in (5, 19) else "UNKNOWN"
    return "ALLOWED" if close(fd) else "UNKNOWN"


def _status(path):
    reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
    if reserved or len(os.fsencode(path)) >= 250:
        return "UNSAFE"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "MISSING"
    except OSError:
        return "UNKNOWN"
    if stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "OCCUPIED"
    return "UNSAFE"


def inspect(directory, names, images, blockers):
    if directory is None:
        return dict(mode="INTERNAL", permission="NOT_REQUESTED", files=[], reserved=False)
    folder = Path(directory)
    result = dict(mode="PNG", directory=directory, permission="UNKNOWN", files=[], reserved=False)
    try:
        if (not folder.is_absolute() or directory.startswith(("//", "\\\\"))
                or not all(_plain(p) and p != ".." for p in folder.parts[1:])):
            raise ValueError()
        for parent in reversed(folder.parents):
            identity(parent)
        result["identity"] = identity(folder)
        result["permission"] = _permission(folder)
    except (OSError, ValueError, QueryError):
        blockers.add("UNSAFE_OUTPUT")
        return result
    if result["permission"] != "ALLOWED":
        blockers.add("OUTPUT_PERMISSION_"+result["permission"])
    if names is None:
        names = [f"bake_{i:03d}.png" for i in range(1, len(images)+1)]
    if len(names) != len(images):
        blockers.add("OUTPUT_COUNT")
    if len(set(n.casefold() for n in names)) != len(names):
        blockers.add("DUPLICATE_OUTPUT")
    for i, name in enumerate(checked(names)):
        status = _status(folder/name)
        if status != "MISSING":
            blockers.add("OUTPUT_"+status)
        result["files"].append(dict(file=name, image_uid=images[i] if i < len(images) else None, status=status))
    return result
