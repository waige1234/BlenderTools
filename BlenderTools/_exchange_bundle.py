"""受控交换目录。每次独占新目录，恢复只接受本进程实际封存且仍未变化的输出。"""

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import secrets
import stat
import struct
from threading import Lock

from ._exchange_formats import _SUFFIX


_pending = {}
_lock = Lock()
_DEVICE = re.compile(r"con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]", re.I)


class BundleError(RuntimeError):
    def __init__(self, code, message, root=None):
        super().__init__(message)
        self.code, self.root = code, str(root) if root is not None else None


def valid_name(name):
    return (type(name) is str and bool(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", name))
            and not _DEVICE.fullmatch(name))


def _require(ok, message):
    if not ok:
        raise BundleError("BUNDLE_CONFLICT", message)


@contextmanager
def _errors(root):
    try:
        yield
    except BundleError as exc:
        exc.root = str(root)
        raise
    except FileExistsError as exc:
        raise BundleError("OUTPUT_EXISTS", "输出已存在，禁止覆盖。", root) from exc
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise BundleError("BUNDLE_CONFLICT", "输出或上级目录缺失。", root) from exc
    except OSError as exc:
        raise BundleError("BUNDLE_IO", "文件操作未完成，请检查保留现场。", root) from exc
    except (ValueError, TypeError, KeyError, struct.error, RecursionError) as exc:
        raise BundleError("BUNDLE_CONFLICT", "无法核实交换文件引用。", root) from exc


def _directory(path):
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and not _reparse(info), "禁止目录链接或重解析点。")
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)


def _reparse(info):
    return getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _ancestors(root):
    return [_directory(p) for p in reversed(root.parents)]


def _image(name):
    _require(type(name) is str and re.fullmatch(r"[\w-][\w.-]*\.(png|jpe?g|webp|exr|tiff?)", name, re.I)
             and not _DEVICE.fullmatch(name.split(".")[0]), "不支持的纹理文件名。")
    return name


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "重复的 glTF 属性。")
    return result


def _gltf(stream, binary):
    if binary:
        magic, version, size, n, kind = struct.unpack("<4sIII4s", stream.read(20))
        _require(magic == b"glTF" and version == 2 and os.fstat(stream.fileno()).st_size == size
                 and kind == b"JSON" and n % 4 == 0 and 28+n < size, "GLB 容器异常。")
        doc = json.loads(stream.read(n), object_pairs_hook=_unique)
        length, kind = struct.unpack("<I4s", stream.read(8))
        _require(kind == b"BIN\0" and length+n+28 == size, "GLB 二进制块异常。")
    else:
        doc = json.load(stream, object_pairs_hook=_unique)
    _require(isinstance(doc, dict) and doc["asset"]["version"] == "2.0" and
             isinstance(doc["buffers"], list) and isinstance(doc.get("images", []), list),
             "仅支持带缓冲区的 glTF 2.0。")
    buffer, = doc["buffers"]
    count = buffer["byteLength"]
    _require(type(count) is int and count > 0, "缓冲区长度错误。")
    if binary:
        _require("uri" not in buffer and (count+3)//4*4 == length, "GLB 必须内嵌缓冲区。")
    else:
        _require(buffer["uri"] == "sample.bin", "不允许其他缓冲区。")
    files = {} if binary else {"sample.bin": count}
    allowed = {id(buffer)}
    for image in doc.get("images", []):
        if binary:
            _require("uri" not in image and type(image["bufferView"]) is int and
                     0 <= image["bufferView"] < len(doc["bufferViews"]), "GLB 必须内嵌贴图。")
        else:
            _require("bufferView" not in image, "分离式 glTF 仅接受同目录图片。")
            files[_image(image["uri"])] = None
            allowed.add(id(image))
    todo = [doc]
    while todo:
        node = todo.pop()
        if isinstance(node, dict):
            _require("uri" not in node or id(node) in allowed, "不支持额外的资源引用。")
            todo.extend(node.values())
        elif isinstance(node, list):
            todo.extend(node)
    return files


def _references(stream, folder, fmt):
    # 仅识别本库预设导出的相对贴图引用，不作为通用格式解析器。
    if fmt in ("GLTF", "GLB"):
        return _gltf(stream, fmt == "GLB")
    files = {}
    with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as raw:
        if fmt == "USD":
            _require(raw[:6] == b"#usda ", "仅接受 ASCII USD。")
            for m in re.finditer(rb"@([^@\r\n]+)@|@", raw):
                _require(m[1], "USD 资源引用不完整。")
                s = m[1].decode().removeprefix("./")
                _require(s.startswith("textures/"), "USD 仅允许 textures 目录中的贴图。")
                files["textures/"+_image(s[9:])] = None
        else:
            _require(raw[:23] == b"Kaydara FBX Binary  \0\x1a\0", "仅接受二进制 FBX。")
            absolute = set()
            for m in re.finditer(rb"(?:\x08File[Nn]ame|\x10RelativeFile[Nn]ame)S", raw):
                start = m.end()+4
                n, = struct.unpack_from("<I", raw, m.end())
                _require(0 < n <= len(raw)-start, "FBX 路径越界。")
                value = raw[start:start+n].decode().replace("\\", "/")
                if m[0][0] == 16:
                    _require(value.startswith("sample.fbm/"), "FBX 仅允许 sample.fbm 中的贴图。")
                    files["sample.fbm/"+_image(value[11:])] = None
                elif value != "Scene.tak":
                    absolute.add(value)
            _require(absolute == {(folder/k).as_posix() for k in files}, "FBX 绝对与相对路径不匹配。")
    return files


def _file(path, fmt=None):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0 and
             not _reparse(info), "输出必须是非空的独立普通文件。")
    _require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY,
             "输出文件标为只读，请检查文件状态。")
    with path.open("rb") as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())), "文件身份改变。")
        refs = _references(stream, path.parent, fmt) if fmt else {}
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.lstat()
    _require(os.path.samestat(info, after) and info.st_mtime_ns == after.st_mtime_ns and
             info.st_size == after.st_size and after.st_nlink == 1 and not _reparse(after), "文件读取期间发生变化。")
    return dict(size=info.st_size, inode=info.st_ino, modified=info.st_mtime_ns, sha256=digest), refs


def _entries(folder, names):
    _require(len({n.casefold() for n in names}) == len(names) and
             {p.name for p in folder.iterdir()} == set(names), "目录清单或名称不符。")


class Bundle:
    """每个片段使用独立子目录。finish 保留正式输出，abort 仅清理本次已核准的文件。"""

    def __init__(self, root):
        if not isinstance(root, (str, Path)):
            raise BundleError("INVALID_ARGUMENT", "须提供绝对输出路径。")
        path = Path(root)
        if (not path.is_absolute() or not path.name or path.drive.startswith("\\") or path.anchor == "//" or
                any(p == ".." or p.endswith((".", " ")) or _DEVICE.fullmatch(p.split(".")[0]) or
                    re.search(r'[<>:"/\\|?*\x00-\x1f]', p) for p in path.parts[1:])):
            raise BundleError("INVALID_ARGUMENT", "须使用无跳转的本地绝对路径。")
        self._root, self._pid, self._closed = path, os.getpid(), False
        self._clips, self._open, self._files = [], set(), {}
        with _errors(path):
            self._parents = _ancestors(path)
            path.mkdir(mode=0o700)
            self._dirs = {path: _directory(path)}

    @property
    def root(self):
        return self._root

    def _current(self):
        _require(not self._closed and self._pid == os.getpid(), "事务已结束或进程已更换。")
        _require(_ancestors(self.root) == self._parents, "父目录发生变化。")
        for path, identity in self._dirs.items():
            _require(_directory(path) == identity, "目录被替换。")
        _entries(self.root, [p.name for p in self._dirs if p.parent == self.root])

    def new_clip(self, name):
        with _errors(self.root):
            if not valid_name(name):
                raise BundleError("INVALID_ARGUMENT", "片段名须为安全英文名。")
            self._current()
            folder = self.root/name
            if any(p.parent == self.root and p.name.casefold() == name.casefold() for p in self._dirs):
                raise BundleError("OUTPUT_EXISTS", "片段重名。")
            folder.mkdir(mode=0o700)
            self._dirs[folder] = _directory(folder)
            self._open.add(name)
            return folder

    def seal_clip(self, name, fmt):
        with _errors(self.root):
            if not valid_name(name) or type(fmt) is not str or fmt not in _SUFFIX:
                raise BundleError("INVALID_ARGUMENT", "片段名或格式无效。")
            self._current()
            _require(name in self._open, "未登记或已封存的片段。")
            folder = self.root/name
            main = folder/("sample"+_SUFFIX[fmt])
            info, refs = _file(main, fmt)
            files = {name+"/"+main.name: info}
            children = {}
            for asset in refs:
                sub = (folder/asset).parent
                if sub != folder and sub not in children:
                    children[sub] = _directory(sub)
            _entries(folder, [main.name]+[n for n in refs if "/" not in n]+[p.name for p in children])
            for sub in children:
                _entries(sub, [Path(n).name for n in refs if (folder/n).parent == sub])
            for asset, size in sorted(refs.items()):
                record, _ = _file(folder/asset)
                _require(size is None or record["size"] == size, "缓冲区长度与声明不符。")
                files[name+"/"+asset] = record
            clip = dict(name=name, format=fmt, file=name+"/"+main.name, files=files)
            self._dirs.update(children)
            self._files.update(files)
            self._open.remove(name)
            self._clips.append(clip)
            return deepcopy(clip)

    def _verify(self):
        self._current()
        entries = {p: [] for p in self._dirs}
        for p in self._dirs:
            if p != self.root:
                entries[p.parent].append(p.name)
        for key in self._files:
            p = self.root/key
            entries[p.parent].append(p.name)
        for folder, names in entries.items():
            if folder.parent == self.root and folder.name in self._open and any(folder.iterdir()):
                raise BundleError("UNSEALED_OUTPUT", "未封存的输出已保留，请核实现场。")
            _entries(folder, names)
        for key, expected in self._files.items():
            _require(_file(self.root/key)[0] == expected, "输出已改动。")

    def finish(self):
        with _errors(self.root):
            self._verify()
            if self._open or not self._clips:
                raise BundleError("UNSEALED_OUTPUT", "交换尚未完整封存。")
            token = secrets.token_hex(24)
            receipt = dict(token=token, root=str(self.root), clips=self._clips, files=self._files)
            with _lock:
                _pending[token] = (deepcopy(self), json.dumps(receipt, sort_keys=True))
            self._closed = True
            return deepcopy(receipt)

    def abort(self):
        """先复查全部文件再逐项删除，不递归清空目录。未登记的输出不自动处理。"""
        def check_folder(folder):
            _require(_ancestors(self.root) == self._parents, "清理前父目录发生变化。")
            for part in (*reversed(folder.parents), folder):
                if part in self._dirs:
                    _require(_directory(part) == self._dirs[part], "清理前目录发生变化。")

        with _errors(self.root):
            self._verify()
            for key, expected in self._files.items():
                path = self.root/key
                check_folder(path.parent)
                _require(_file(path)[0] == expected, "清理前文件发生变化。")
                path.unlink()
            for folder in reversed(self._dirs):
                check_folder(folder)
                folder.rmdir()
            self._closed = True
            return dict(restored=True, removed=sorted(self._files))


def restore_bundle(receipt):
    """仅使用会话内的私有清单。回执可以 JSON 往返，不接受跨进程、修改或已用回执。"""
    token = receipt.get("token") if type(receipt) is dict else None
    with _lock:
        saved = _pending.get(token) if type(token) is str else None
        try:
            valid = saved and saved[0]._pid == os.getpid() and json.dumps(receipt, sort_keys=True) == saved[1]
        except (TypeError, ValueError, RecursionError):
            valid = False
        if not valid:
            raise BundleError("INVALID_RECEIPT", "回执已更改、过期或不属于本进程。")
        result = saved[0].abort()
        del _pending[token]
        return result
