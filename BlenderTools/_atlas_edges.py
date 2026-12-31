"""根据烘焙时的真实核心像素归属，复核 RGB8 图集的边距。无需 Blender。"""

from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
import zlib

from ._atlas_limits import MAX_PIXELS
from ._atlas_margin import donors
from ._core import QueryError, check_time
from ._queries import _invalid
from ._still_files import inspect_png


def _paeth(left, top, corner):
    p = left + top - corner
    a, b, c = abs(p-left), abs(p-top), abs(p-corner)
    return left if a <= b and a <= c else top if b <= c else corner


def _pixels(path, width, height):
    rows = bytearray()
    try:
        info = inspect_png(path, [width, height], scanlines=rows)
    except (OSError, ValueError, OverflowError) as exc:
        raise QueryError("ATLAS_READ_FAILED", "无法读取图集文件") from exc
    if info["bits"] != 8 or info["channels"] != 3:
        raise QueryError("INVALID_RENDER", "边距复核仅支持非交错 RGB8 PNG")
    stride = 3*width
    pixels = bytearray(width*height*3)
    previous = bytearray(stride)
    for y in range(height):
        check_time()
        start = y*(stride+1)
        mode = rows[start]
        row = rows[start+1:start+1+stride]
        if mode:
            for x in range(stride):
                if not x % 32768:
                    check_time()
                left = row[x-3] if x >= 3 else 0
                top = previous[x]
                if mode == 1:
                    delta = left
                elif mode == 2:
                    delta = top
                elif mode == 3:
                    delta = (left+top)//2
                else:
                    delta = _paeth(left, top, previous[x-3] if x >= 3 else 0)
                row[x] = (row[x]+delta) & 255
        # PNG 自上而下存储，归属缓冲与对外坐标均以左下为原点。
        bottom = (height-1-y)*stride
        pixels[bottom:bottom+stride] = row
        previous = row
    return pixels, info["sha256"]


def _scan(path, owners, width, height, margin_px, tolerance, limit, *, buffers=None):
    pixels, file_digest = _pixels(path, width, height)
    sources = donors(owners, width, height, margin_px)
    if buffers is not None:
        buffers["pixels"] = pixels
        buffers["members"] = bytearray(buffers.get("labels", owners))
    core = bytearray()
    evidence = []
    count = failures = maximum = 0
    per_member = [0]*max(owners)
    for i, origin in enumerate(sources):
        if not i % 8192:
            check_time()
        if origin < 0:
            continue
        if owners[i]:
            core.extend(pixels[3*i:3*i+3])
            continue
        if buffers is not None:
            buffers["members"][i] = buffers["members"][origin]
        count += 1
        observed = pixels[3*i:3*i+3]
        expected = pixels[3*origin:3*origin+3]
        if observed == expected:
            continue
        error = max(abs(a-b) for a, b in zip(observed, expected))
        maximum = max(error, maximum)
        if error > tolerance:
            failures += 1
            member = owners[origin]-1
            per_member[member] += 1
            if len(evidence) < limit:
                evidence.append(dict(member=member, pixel=[i % width, i//width],
                                     donor=[origin % width, origin//width], expected=list(expected),
                                     actual=list(observed), max_error=error))
    if not count and margin_px:
        raise QueryError("ATLAS_EMPTY_MARGIN", "实际没有可复核的边距像素")
    return dict(status="FAIL" if failures else "PASS", complete=True, size=[width, height],
                margin_px=margin_px, tolerance=tolerance, checked_pixels=count,
                contaminated_pixels=failures, max_error=maximum, failures_by_member=per_member,
                items=evidence, truncated=failures > len(evidence), png_sha256=file_digest,
                core_sha256=sha256(core).hexdigest())


def inspect_stage(path, owners, width, height, margin_px):
    report = _scan(path, owners, width, height, margin_px, 0, 10)
    if report["contaminated_pixels"]:
        raise QueryError("ATLAS_EDGE_CONTAMINATION", "边距与对应供体颜色不一致，停止交付", report=report)
    report["profile"] = dict(version=1, size=[width, height], margin_px=margin_px,
                             coverage=b64encode(zlib.compress(owners)).decode("ascii"),
                             coverage_sha256=sha256(owners).hexdigest(),
                             core_sha256=report["core_sha256"], png_sha256=report["png_sha256"])
    return report


def _unpack(profile, *, allow_zero=False):
    keys = {"version", "size", "margin_px", "coverage", "coverage_sha256", "core_sha256", "png_sha256"}
    if type(profile) is not dict or set(profile) != keys:
        _invalid("profile", "需传入可信烘焙回执中的完整 edge_check.profile")
    size, margin, mask = profile["size"], profile["margin_px"], profile["coverage"]
    if (type(profile["version"]) is not int or profile["version"] != 1
            or type(size) is not list or len(size) != 2
            or not all(type(v) is int and 1 <= v <= MAX_PIXELS for v in size)
            or size[0]*size[1] > MAX_PIXELS or type(margin) is not int
            or not (0 if allow_zero else 1) <= margin <= 64
            or type(mask) is not str or not 0 < len(mask) <= 6_000_000):
        _invalid("profile", "图集尺寸、边距或覆盖数据超出范围")
    for key in ("coverage_sha256", "core_sha256", "png_sha256"):
        text = profile[key]
        if type(text) is not str or len(text) != 64 or any(c not in "0123456789abcdef" for c in text):
            _invalid("profile", "摘要不完整")
    count = size[0]*size[1]
    stream = zlib.decompressobj()
    try:
        owners = stream.decompress(b64decode(mask, validate=True), count+1)
    except (ValueError, zlib.error):
        _invalid("profile", "覆盖数据不可解码")
    if (not stream.eof or stream.unused_data or len(owners) != count
            or sha256(owners).hexdigest() != profile["coverage_sha256"]):
        _invalid("profile", "覆盖数据与回执不一致")
    return owners, *size, margin


def atlas_edges(*, path, profile, tolerance=0, limit=10):
    """离线复读 RGB8 PNG，检查正边距图集实际写出的扩展像素。只读取指定文件。

    profile 使用可信 bake 回执 data.atlas.edge_check.profile。tolerance 为每个 RGB8 通道允许
    的最大整数差。左下为坐标原点，member 从 0 开始。核心改变或污染返回 ok=True、status=FAIL。
    文件摘要变化单列。未覆盖区、缩小过滤和其他分辨率不在检查范围。
    """
    if type(path) is not str or not path or "\x00" in path or not Path(path).is_absolute():
        _invalid("path", "请指定 RGB8 PNG 的绝对路径")
    if type(tolerance) is not int or not 0 <= tolerance <= 255:
        _invalid("tolerance", "需要 0 至 255 的整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "需要 1 至 100 的整数")
    owners, width, height, margin = _unpack(profile)
    file_id, core_id = profile["png_sha256"], profile["core_sha256"]

    def read():
        result = _scan(Path(path), owners, width, height, margin, tolerance, limit)
        result.update(file_changed=result["png_sha256"] != file_id,
                      core_changed=result["core_sha256"] != core_id)
        if result["core_changed"]:
            result["status"] = "FAIL"
        return result

    return read
