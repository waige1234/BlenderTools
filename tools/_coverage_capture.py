"""固定相机与图集变换，采集两条 D3D11 路径的斜向遮罩和裁切覆盖。"""

from time import perf_counter

if __package__:
    from . import probe_atlas_devices as reference
    from ._d3d_sampler import Sampler
else:
    import probe_atlas_devices as reference
    from _d3d_sampler import Sampler


_ATLAS, _SIDES = reference._ATLAS, reference._SIDES
_DEVICES, _LAYERS = reference._DEVICES, reference._LAYERS
_coords, _masks = reference._coords, reference._masks
_MODES = ("BASE", "NEAREST_MIP", "TRILINEAR", "AF2", "AF4", "AF8")
# 每像素的遮罩长、短轴分别为 224/side 和 64/side 纹素。旋转后仍正交。
_MASK = reference._matrix(1.75, .5, 30, .125, -.25)


def _capture(np, pixels, tags, masks):
    """返回同一组屏幕位置的原始浮点读数与设备信息。首行对应 v=0。

    延用中心采样键，新增 _grid4，保存遮罩 4×4 独立阈值测试后的合成 AO、
    明暗、编码法线 X 和遮挡比例。只改变遮罩取样位置，不对图集重新选层。
    """
    levels = list(reference.atlas._mips(np, pixels, tags))
    planes = {k: [level[k] for level in levels] for k in ("raw", "member1", "member2", "weights")}
    arrays, devices = {}, {}
    for driver in _DEVICES:
        with Sampler(driver) as device:
            start = perf_counter()
            for side in _SIDES:
                prefix = f"{driver}_{side}"
                arrays[prefix] = np.concatenate([device.sample(chain, side, _ATLAS)
                                                  for chain in planes.values()], axis=2)
                for mode in _MODES:
                    key = prefix+"_"+mode
                    arrays[key] = device.sample(masks, side, _MASK, mode)
                    for label, opacity, threshold in _LAYERS:
                        args = (planes["raw"], side, _ATLAS, masks, _MASK, opacity)
                        opts = dict(mask_mode=mode, threshold=threshold, shade=True)
                        arrays[key+"_"+label] = device.blend(*args, **opts)
                        if label == "clip":
                            arrays[key+"_grid4"] = device.blend(*args, **opts, coverage_grid=4)
            elapsed = perf_counter()-start
        reference.atlas._check(device.closed and device.info["software"] == (driver == "WARP"),
                               "设备或释放状态异常")
        devices[driver] = dict(device.info, draw_read_s=elapsed, released=True)
    return arrays, devices
