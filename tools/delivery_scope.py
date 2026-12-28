"""从本地 Git 树划分运行代码与开发资料。只生成本地候选包，不发布。"""

import ast
from collections import Counter
from hashlib import sha256
import io
from pathlib import Path
import re
import subprocess
import sys
import symtable
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

if __package__:
    from .delivery_metrics import require
else:
    from delivery_metrics import require


ROOT_FILES = {".gitignore", ".gitattributes", "README.md", "DEVELOPMENT_PLAN.md", "LICENSE"}
DOCUMENTS = {"BlenderTools/README.md", "tests/README.md", "Extensions/README.md"}
PRIVATE = {"agents.md", "blender_memory.md", "blendertools_handoff.md", "tool_library_experience.md"}
HOST = {"bpy", "bmesh"}
# 仅用于筛出需人工核对的明显风险，拒绝时不回显命中的内容。
FLAGS = {
    "machine path": re.compile(r"(?i)\b[A-Z]:[/\\]+(?:users|guowairuanjian|program files)[/\\]"),
    "private key": re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    "embedded credential": re.compile(r"(?i)https?://[^/\s:@]+:[^/\s@]+@"),
    "assigned secret": re.compile(r"""(?i)\b(?:password|api_key|access_token|client_secret)\s*=\s*["'][^"'\s]{12,}["']"""),
}


def classify(name):
    require(isinstance(name, str) and name and "\\" not in name and ":" not in name, "invalid name")
    parts = name.split("/")
    require(len(parts) <= 2 and parts[-1].casefold() not in PRIVATE, "private or nested file")
    if name in ROOT_FILES or name in DOCUMENTS:
        return "metadata" if name.startswith(".") or name == "LICENSE" else "documentation"
    if len(parts) == 2:
        area, filename = parts
        if area == "docs" and re.fullmatch(r"[A-Za-z0-9_-]+\.md", filename):
            return "documentation"
        if (area in {"BlenderTools", "tests", "tools"} and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.py", filename)
                and not re.fullmatch(r"(?i)(?:con|nul|aux|prn|com[1-9]|lpt[1-9]|local_settings|credentials|secrets)\.py",
                                     filename)):
            return "runtime" if area == "BlenderTools" else area
    raise ValueError("outside delivery scope")


def _imports(name, text, runtime_modules, exports):
    tree = ast.parse(text, filename=name)
    compile(tree, name, "exec")
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                roots.add(node.module.split(".")[0])
            elif name.startswith("BlenderTools/"):
                sources = [node.module] if node.module else [a.name for a in node.names]
                available = runtime_modules if node.module else runtime_modules | exports
                require(node.level == 1 and set(sources) <= available, "runtime import "+name)
        elif name.startswith("BlenderTools/") and isinstance(node, ast.Call):
            fn = node.func
            require(not ((isinstance(fn, ast.Name) and fn.id in {"__import__", "import_module"})
                         or (isinstance(fn, ast.Attribute) and fn.attr == "import_module")),
                    "dynamic dependency needs review "+name)
    return roots


def inventory(blobs):
    require(len({n.casefold() for n in blobs}) == len(blobs), "case collision")
    roles = {name: classify(name) for name in blobs}
    runtime = {Path(k).stem for k, v in roles.items() if v == "runtime"}
    local = {Path(k).stem for k, v in roles.items() if v in {"tools", "tests"}}
    require({"__init__", "__main__"} <= runtime, "missing package root")
    table = symtable.symtable(blobs["BlenderTools/__init__.py"].decode("utf-8-sig"), "__init__.py", "exec")
    exports = {x.get_name() for x in table.get_symbols() if x.is_assigned() or x.is_imported()}
    dependencies = {key: set() for key in ("runtime", "tests", "tools")}
    entries = {}
    for name, raw in sorted(blobs.items()):
        role = roles[name]
        text = raw.decode("utf-8-sig")
        require("\x00" not in text, "binary content "+name)
        for label, pattern in FLAGS.items():
            require(not pattern.search(text), label+" in "+name)
        if role in dependencies:
            dependencies[role].update(_imports(name, text, runtime, exports))
        entries[name] = dict(role=role, bytes=len(raw), sha256=sha256(raw).hexdigest())
    libs = dependencies["runtime"]
    other = libs-sys.stdlib_module_names-HOST
    require(not other, "unreviewed runtime imports "+str(sorted(other)))
    extras = {k: sorted(dependencies[k]-sys.stdlib_module_names-local-{"tools", "BlenderTools"})
              for k in ("tests", "tools")}
    return dict(files=entries, counts=dict(Counter(roles.values())), standard=sorted(libs & sys.stdlib_module_names),
                host=sorted(libs & HOST), development_imports=extras)


def git_sources(repo, staged=False):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo)
    tree = (git("write-tree") if staged else git("rev-parse", "HEAD^{tree}")).decode().strip()
    names = set()
    for row in git("ls-tree", "-rz", tree).split(b"\0"):
        if not row:
            continue
        meta, raw = row.split(b"\t", 1)
        require(meta.split()[:2] in ([b"100644", b"blob"], [b"100755", b"blob"]), "link or submodule")
        name = raw.decode()
        classify(name)
        names.add(name)
    archive = git("archive", "--format=zip", tree)
    with ZipFile(io.BytesIO(archive)) as z:
        files = [x for x in z.infolist() if not x.is_dir()]
        require(len(files) == len(names) and {x.filename for x in files} == names, "archive tree mismatch")
        blobs = {x.filename: z.read(x) for x in files}
    return tree, blobs


def write_runtime(root, blobs, manifest):
    target = root/"runtime"
    target.mkdir()
    (target/"BlenderTools").mkdir()
    with ZipFile(root/"runtime.zip", "x") as z:
        for name, data in manifest["files"].items():
            if data["role"] == "runtime":
                require(classify(name) == "runtime", "invalid runtime member")
                raw = blobs[name]
                with (target/name).open("xb") as stream:
                    stream.write(raw)
                item = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                z.writestr(item, raw, compress_type=ZIP_DEFLATED, compresslevel=9)


def verify_runtime(root, manifest):
    root = root.resolve(strict=True)
    expected = {k: v for k, v in manifest["files"].items() if v["role"] == "runtime"}
    require(expected and all(classify(k) == "runtime" for k in expected), "unsafe runtime list")
    runtime = root/"runtime"
    require(not runtime.is_symlink() and runtime.resolve() == root.resolve()/"runtime", "runtime redirected")
    members = list(runtime.rglob("*"))
    require({x.relative_to(runtime).as_posix() for x in members} == set(expected) | {"BlenderTools"}
            and all(not p.is_symlink() and p.resolve() == p.absolute() for p in members), "runtime residue")
    require(not (root/"runtime.zip").is_symlink(), "archive redirected")
    with ZipFile(root/"runtime.zip") as z:
        require(sorted(z.namelist()) == sorted(expected), "runtime zip membership")
        for name, data in expected.items():
            info = z.getinfo(name)
            require(info.external_attr >> 16 == 0o100644 and info.file_size == data["bytes"], "runtime mode or size")
            raw = z.read(name)
            require(len(raw) == data["bytes"] and sha256(raw).hexdigest() == data["sha256"]
                    and raw == (runtime/name).read_bytes(), "runtime content "+name)
    return dict(files=len(expected), bytes=sum(v["bytes"] for v in expected.values()),
                zip_bytes=(root/"runtime.zip").stat().st_size, sha256=sha256((root/"runtime.zip").read_bytes()).hexdigest())
