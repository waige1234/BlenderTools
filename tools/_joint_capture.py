"""同一透视画面中，逐点采集双层遮罩、着色输出以及独立层级标尺。"""

from time import perf_counter

if __package__:
    from . import _coverage_capture as previous
    from ._d3d_sampler import Sampler
else:
    import _coverage_capture as previous
    from _d3d_sampler import Sampler


reference = previous.reference
_SIDES, _DEVICES, _masks = previous._SIDES, previous._DEVICES, previous._masks
_ATLAS, _MASK = previous._ATLAS, previous._MASK
_WARP = .45
_SHIFT = (3/128, 2/128)
_MODES = ("TRILINEAR", "AF4")
_LAYERS = (("aligned", .7, .5, (0., 0.)), ("shifted", .7, .5, _SHIFT), ("blend", .7, None, _SHIFT))
_OFFSETS = ((0., 0.), (-.25, -.25), (.25, -.25), (-.25, .25), (.25, .25))


def _shifted(matrix, shift):
    return tuple((a, b, c+d) for (a, b, c), d in zip(matrix, shift, strict=True))


def _project(matrix, side, x, y):
    """(x,y) 为从零起的像素中心坐标，可附加子像素偏移。导数的步长仍为整像素。"""
    s, t = (x+.5)/side, (y+.5)/side
    q = 1.+_WARP*s
    uv = tuple((a*s+b*t)/q+c for a, b, c in matrix)
    dx = tuple((a-_WARP*b*t)/(side*q*q) for a, b, _ in matrix)
    dy = tuple(b/(side*q) for _, b, _ in matrix)
    return uv, dx, dy


def _capture(np, pixels, tags, masks):
    """首行对应 v=0。第 0 组是中心，其余四组为共同位移的 2×2 子样本。

    每个位移独立绘制整幅画面，使硬件隐式导数在原分辨率求值。图集记录依次含
    原图、两套预乘供体及权重。每种过滤分别记录两层 Alpha 及 LOD 标尺，
    再记录同相裁切、错位裁切及连续混合的 AO、明暗、编码法线 X 和总遮挡率。
    """
    levels = list(reference.atlas._mips(np, pixels, tags))
    planes = {k: [level[k] for level in levels] for k in ("raw", "member1", "member2", "weights")}
    arrays, devices = {}, {}
    for driver in _DEVICES:
        with Sampler(driver) as device:
            start = perf_counter()
            for side in _SIDES:
                for index, offset in enumerate(_OFFSETS):
                    prefix = f"{driver}_{side}_{index}"
                    view = dict(offset=offset, perspective=_WARP)
                    samples = [device.sample(chain, side, _ATLAS, **view) for chain in planes.values()]
                    arrays[prefix] = np.concatenate(samples, axis=2)
                    for mode in _MODES:
                        key = prefix+"_"+mode
                        arrays[key] = device.sample(masks, side, _MASK, mode, **view)
                        arrays[key+"_second"] = device.sample(masks, side, _shifted(_MASK, _SHIFT), mode, **view)
                        for label, opacity, threshold, shift in _LAYERS:
                            arrays[key+"_"+label] = device.blend(
                                planes["raw"], side, _ATLAS, masks, _MASK, opacity, mask_mode=mode,
                                threshold=threshold, shade=True, second_matrix=_shifted(_MASK, shift), **view)
            elapsed = perf_counter()-start
        reference.atlas._check(device.closed and device.info["software"] == (driver == "WARP"),
                               "设备或释放状态异常")
        devices[driver] = dict(device.info, draw_read_s=elapsed, released=True)
    return arrays, devices
