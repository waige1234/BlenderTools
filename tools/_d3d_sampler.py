"""Windows D3D11 离屏探针。按需加载系统运行库和 NumPy，不依赖 Blender。

HARDWARE 与 WARP 使用同一份着色器、线性浮点纹理和隐式导数。数组首行对应 v=0。
"""

from contextlib import ExitStack
import ctypes as ct
from hashlib import sha256
from math import isfinite
import sys
from threading import current_thread
from uuid import UUID


_P, _U, _F = ct.c_void_p, ct.c_uint32, ct.c_float
_HR, _N = ct.c_int32, ct.c_size_t
# D3D11_FILTER，最大各向异性，最大层级。BASE 限制到第 0 层。
_FILTERS = {"BASE": (0x15, 1, 0), "NEAREST_MIP": (0x14, 1, 15),
            "TRILINEAR": (0x15, 1, 15), **{f"AF{n}": (0x55, n, 15) for n in (2, 4, 8, 16)}}
_SHADER = b"""
cbuffer Params : register(b0) {
    float4 row0, row1, row2, row3;
    float4 overlay, clipRule, screen, second0, second1;
    float4 back0, back1, front0, front1, layer;
};
Texture2D<float4> atlas : register(t0);
Texture2D<float4> maskTex : register(t1);
SamplerState atlasState : register(s0);
SamplerState maskState : register(s1);

struct Vertex { float4 position : SV_POSITION; float2 coord : TEXCOORD0; };
Vertex vs(uint id : SV_VertexID) {
    Vertex v;
    v.coord = float2((id << 1) & 2, id & 2);
    v.position = float4(v.coord * float2(2, -2) + float2(-1, 1), 0, 1);
    return v;
}
float4 ps(Vertex v) : SV_TARGET {
    float2 pointUV = v.coord + screen.xy;
    float3 p = float3(pointUV / (1 + screen.z * pointUV.x), 1);
    float3 base = p, panel = p;
    if (back1.w > 0) {
        base.xy = float2(dot(p, back0.xyz), dot(p, back1.xyz)) / (1 + back0.w * pointUV.x);
        panel.xy = float2(dot(p, front0.xyz), dot(p, front1.xyz)) / (1 + front0.w * pointUV.x);
    }
    float2 uv = float2(dot(base, row0.xyz), dot(base, row1.xyz));
    float4 value = atlas.Sample(atlasState, uv);
    if (layer.z > 0) {
        float2 patchUV = ((pointUV-.5)*.78 + float2(layer.y*.25-.21, 0))/.25+.5;
        float2 patchAtlas = float2(dot(float3(patchUV,1), row0.xyz), dot(float3(patchUV,1), row1.xyz));
        float4 nearValue = atlas.Sample(atlasState, patchAtlas);
        if (all(patchUV >= 0) && all(patchUV < 1)) {
            value = nearValue;
            base.xy = patchUV;
        }
    }
    if (overlay.w < 0) return value;
    float2 maskUV = float2(dot(panel, row2.xyz), dot(panel, row3.xyz));
    maskUV /= 1 + clipRule.w * pointUV.x;
    float alpha;
    if (clipRule.z == 4) {
        float2 dx = ddx(maskUV), dy = ddy(maskUV);
        alpha = 0;
        [unroll] for (int j = 0; j < 4; ++j) {
            [unroll] for (int i = 0; i < 4; ++i) {
                float2 p = maskUV + ((i - 1.5) * dx + (j - 1.5) * dy) * 0.25;
                float a = maskTex.SampleGrad(maskState, p, dx, dy).a;
                alpha += a * overlay.w > clipRule.x ? 0.0625 : 0;
            }
        }
    } else {
        alpha = saturate(maskTex.Sample(maskState, maskUV).a * overlay.w);
        if (clipRule.x >= 0) alpha = alpha > clipRule.x ? 1 : 0;
        if (screen.w > 0) {
            float2 other = float2(dot(p, second0.xyz), dot(p, second1.xyz));
            float nextAlpha = saturate(maskTex.Sample(maskState, other).a * overlay.w);
            if (clipRule.x >= 0) nextAlpha = nextAlpha > clipRule.x ? 1 : 0;
            alpha = alpha + (1 - alpha) * nextAlpha;
        }
    }
    if (back1.w > 0) {
        if (any(panel.xy < 0) || any(panel.xy >= 1)) alpha = 0;
        if (layer.x > 0) {
            float2 local = pointUV - .5 + float2(layer.y, 0);
            bool hit = abs(local.x) < layer.x && abs(local.y) < .31;
            if (layer.z > 0) {
                // Second mask repeats every 16 texels in R, at base level.
                float2 tex = (local / float2(2*layer.x, .62)+.5)/8;
                float second = maskTex.SampleLevel(maskState, tex, 0).r;
                if (hit && clipRule.x < 0) alpha += (1-alpha)*second*layer.w;
                else if (hit && second > .45) alpha = 1;
            } else {
                if (hit) alpha += (1-alpha)*.375;
                if (base.x >= .625 && base.y >= .5) alpha = 1;
            }
        }
        if (any(base.xy < 0) || any(base.xy >= 1)) alpha = 1;
    }
    if (clipRule.y > 0) {
        float3 n = value.gba * 2 - 1;
        float3 normal = n * rsqrt(max(dot(n, n), 1e-20));
        float3 light = normalize(float3(0.25, 0.6, 1.0));
        value.rgb = float3(value.r, value.r * saturate(dot(normal, light)), value.g);
    }
    return float4(lerp(value.rgb, overlay.rgb, alpha), alpha);
}
"""


# 复用与实际着色相同的 UV 计算，独立回读像素着色器的两列导数。
_GRADIENT = _SHADER.split(b"    float4 value = atlas.Sample", 1)[0]+b"""
    return float4(ddx(uv), ddy(uv));
}
"""


class _AdapterDesc(ct.Structure):
    _fields_ = [("description", ct.c_wchar*128), ("vendor", _U), ("device", _U),
                ("subsystem", _U), ("revision", _U), ("memory", _N*3), ("luid", _U*2), ("flags", _U)]


class _Data(ct.Structure):
    _fields_ = [("data", _P), ("pitch", _U), ("slice", _U)]


class _Mapped(ct.Structure):
    _fields_ = [("data", _P), ("pitch", _U), ("depth", _U)]


class _SamplerDesc(ct.Structure):
    _fields_ = [("filter", _U), ("address", _U*3), ("bias", _F), ("anisotropy", _U),
                ("comparison", _U), ("border", _F*4), ("low", _F), ("high", _F)]


def _check(hr, operation):
    if hr < 0:
        raise RuntimeError(f"{operation} failed (HRESULT 0x{hr & 0xffffffff:08x})")


def _method(obj, index, result, *signature):
    """根据 Windows SDK d3d11.h 和 dxgi.h 的接口顺序调用 COM 方法。"""
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_P)))[0]
    function = ct.WINFUNCTYPE(result, _P, *signature)(table[index])
    return lambda *args: function(obj, *args)


def _release(obj):
    if obj:
        _method(obj, 2, _U)()


def _create(stack, obj, slot, name, signature, *args):
    result = _P()
    _check(_method(obj, slot, _HR, *signature, _P)(*args, ct.byref(result)), name)
    if not result:
        raise RuntimeError(f"{name} returned a null object")
    stack.callback(_release, result)
    return result


def _describe(device, kind, level):
    with ExitStack() as stack:
        def query(obj, iid):
            guid = (_U*4).from_buffer_copy(UUID(iid).bytes_le)
            return _create(stack, obj, 0, "QueryInterface", [_P], guid)

        dxgi = query(device, "54ec77fa-1377-44e6-8c32-88fd5f44c84c")
        adapter = _create(stack, dxgi, 7, "GetAdapter", [])
        desc = _AdapterDesc()
        extended = query(adapter, "29038f61-3839-4626-91fd-086879011a05")
        _check(_method(extended, 10, _HR, _P)(ct.byref(desc)), "GetDesc1")
        software = bool(desc.flags & 2)
        if software != (kind == "WARP"):
            raise RuntimeError("实际适配器与指定的硬件或软件类型不符")
        return dict(name=desc.description, driver=kind, software=software,
                    vendor_id=desc.vendor, device_id=desc.device, adapter_flags=desc.flags,
                    feature_level=f"0x{level:04x}", api="D3D11", shader_sha256=sha256(_SHADER).hexdigest())


def _shader(stack, compiler, device, entry, slot, source=_SHADER):
    blob, log = _P(), _P()
    compile_ = compiler.D3DCompile
    compile_.restype = _HR
    compile_.argtypes = [_P, _N, _P, _P, _P, ct.c_char_p, ct.c_char_p, _U, _U, _P, _P]
    try:
        status = compile_(source, len(source), None, None, None, entry, entry+b"_5_0",
                          0, 0, ct.byref(blob), ct.byref(log))
        if status < 0 and log:
            error = ct.string_at(_method(log, 3, _P)(), _method(log, 4, _N)())
            raise RuntimeError(error.decode("utf8", "replace"))
        _check(status, "D3DCompile")
        return _create(stack, device, slot, "CreateShader", [_P, _N, _P],
                       _method(blob, 3, _P)(), _method(blob, 4, _N)(), None)
    finally:
        _release(log)
        _release(blob)


def _layers(np, levels):
    if not isinstance(levels, (tuple, list)) or not 1 <= len(levels) <= 13:
        raise ValueError("需要一至十三层浮点纹理")
    result = []
    expected = None
    for layer in levels:
        if (not isinstance(layer, np.ndarray) or layer.ndim != 3 or layer.shape[2] != 4
                or layer.dtype != np.float32 or not 1 <= min(layer.shape[:2]) <= max(layer.shape[:2]) <= 4096
                or (expected and expected != layer.shape[:2]) or (result and result[-1].shape[:2] == (1, 1))):
            raise ValueError("需要合法 RGBA32F 链，尺寸各不超过 4096，逐层向下取整减半")
        if not np.isfinite(layer).all():
            raise ValueError("图像含非有限数")
        result.append(np.ascontiguousarray(layer))
        expected = tuple(max(1, v//2) for v in layer.shape[:2])
    return result


def _matrix(rows):
    if len(rows) != 2 or any(len(r) != 3 for r in rows):
        raise ValueError("UV 变换必须为 2×3")
    values = [float(v) for row in rows for v in (*row, 0.)]
    if any(not isfinite(v) or abs(v) > 65536 for v in values):
        raise ValueError("UV 变换系数超限")
    return values


def _projection(offset, perspective):
    if (type(offset) not in (tuple, list) or len(offset) != 2
            or any(type(v) not in (int, float) or not -.5 <= v <= .5 for v in offset)
            or type(perspective) not in (int, float) or not 0 <= perspective <= 1):
        raise ValueError("位移限制在半像素内，透视系数须为 0 至 1")
    return offset[0], offset[1], perspective


def _texture(stack, device, w, h, levels=None, staging=False):
    # 依次为 D3D11_USAGE、BindFlags、CPUAccessFlags。只给暂存副本启用 CPU 读回。
    flags = (1, 8, 0) if levels else ((3, 0, 0x20000) if staging else (0, 0x20, 0))
    desc = (_U*11)(w, h, len(levels) if levels else 1, 1, 2, 1, 0, *flags, 0)
    data = None
    if levels:
        data = (_Data*len(levels))(*(_Data(a.ctypes.data, a.shape[1]*16, 0) for a in levels))
    return _create(stack, device, 5, "CreateTexture2D", [_P, _P], desc, data)


class Sampler:
    """在同一线程构造及使用 D3D11 设备。退出 with 作用域释放本次申请的全部资源。"""

    def __init__(self, kind):
        if kind not in ("HARDWARE", "WARP"):
            raise ValueError("指定 HARDWARE 或 WARP")
        self.kind, self.info, self._stack = kind, {}, None
        self._owner = current_thread()

    @property
    def closed(self):
        return self._stack is None

    def _check_thread(self):
        if current_thread() is not self._owner:
            raise RuntimeError("必须在创建 Sampler 的线程中操作设备")

    def __enter__(self):
        self._check_thread()
        if not self.closed or sys.platform != "win32":
            raise RuntimeError("需要独立的 Windows D3D11 会话")
        import numpy as np
        self._np = np
        # 只从系统目录加载运行库。
        self._d3d = ct.WinDLL("d3d11.dll", winmode=0x800)
        compiler = ct.WinDLL("d3dcompiler_47.dll", winmode=0x800)
        make = self._d3d.D3D11CreateDevice
        make.restype, make.argtypes = _HR, [_P, _U, _P, _U, _P, _U, _U, _P, _P, _P]
        driver = 1 if self.kind == "HARDWARE" else 5
        with ExitStack() as stack:
            dev, ctx, level = _P(), _P(), _U()
            _check(make(None, driver, None, 0, (_U*1)(0xb000), 1, 7,
                        ct.byref(dev), ct.byref(level), ct.byref(ctx)), "D3D11CreateDevice")
            stack.callback(_release, dev)
            stack.callback(_release, ctx)
            self.info = _describe(dev, self.kind, level.value)
            self._vs = _shader(stack, compiler, dev, b"vs", 12)
            self._ps = _shader(stack, compiler, dev, b"ps", 15)
            self._gradient = _shader(stack, compiler, dev, b"ps", 15, _GRADIENT)
            self._samplers = {}
            for name, (mode, aniso, high) in _FILTERS.items():
                desc = _SamplerDesc(mode, (_U*3)(1, 1, 1), 0., aniso, 1, (_F*4)(), 0., high)
                self._samplers[name] = _create(stack, dev, 23, "CreateSamplerState", [_P], ct.byref(desc))
            self._dev, self._ctx, self._stack = dev, ctx, stack.pop_all()
        return self

    def __exit__(self, *exc):
        self._check_thread()
        if self.closed:
            raise RuntimeError("设备未打开")
        with self._stack:
            self._stack = None
            _method(self._ctx, 110, None)()  # ClearState
            _method(self._ctx, 111, None)()  # Flush

    def sample(self, levels, size, matrix, mode="TRILINEAR", *, offset=(0., 0.), perspective=0.):
        """先按像素位移与透视系数投影，再经 UV 仿射变换采样。输出 RGBA32F。"""
        return self._draw(levels, size, matrix, mode, None, projection=_projection(offset, perspective))

    def blend(self, levels, size, matrix, mask_levels, mask_matrix, opacity,
              mode="TRILINEAR", mask_mode="TRILINEAR", color=(0., 0., 0.), threshold=None, shade=False,
              coverage_grid=1, *, offset=(0., 0.), perspective=0., second_matrix=None, mask_warp=0.):
        """返回叠加后的 RGB 和遮挡系数 A。给出 threshold 时按严格大于规则硬裁切。

        shade=True 时输入 R 为 AO，GBA 为编码法线，先计算 AO、明暗和法线编码 X，再混合。
        coverage_grid=4 时保持图集中心采样，固定中心导数，对遮罩的 16 个子像素分别裁切后取平均。
        second_matrix 在同一采样点按另一组 UV 叠加相同遮罩，逐层裁切后再合成遮挡。
        """
        if type(mask_warp) not in (int, float) or not -.8 <= mask_warp <= .8:
            raise ValueError("遮罩透视分母参数越界")
        if mask_levels is None or len(color) != 3 or not 0 <= opacity <= 1 or any(not 0 <= c <= 1 for c in color):
            raise ValueError("需要遮罩图、透明度及 RGB 颜色")
        if threshold is not None and not 0 <= threshold <= 1:
            raise ValueError("阈值范围为 0 至 1")
        if type(shade) is not bool:
            raise ValueError("shade 必须为布尔值")
        if type(coverage_grid) is not int or coverage_grid not in (1, 4) or (coverage_grid == 4 and threshold is None):
            raise ValueError("coverage_grid 仅支持 1 或硬裁切下的 4")
        if coverage_grid != 1 and second_matrix is not None:
            raise ValueError("双层遮罩请逐点采集，不使用单层 coverage_grid")
        return self._draw(levels, size, matrix, mode, mask_levels, mask_matrix, mask_mode,
                          (*color, opacity), -1 if threshold is None else threshold, shade, coverage_grid,
                          _projection(offset, perspective), second_matrix, mask_warp)

    def surface(self, levels, size, matrix, offset, planes, mask=None, mask_matrix=None, threshold=.24,
                layer=(0., 0.), gradient=False, stack_masks=False, opacity=(1., 1.), mode="TRILINEAR"):
        """单独投影目标和遮罩，几何边界在着色器内裁切。mask 为空时读取未裁切图集。"""
        rows = []
        if len(planes) != 2:
            raise ValueError("需要两个投影")
        for transform, warp in planes:
            if not -.8 <= warp <= .8:
                raise ValueError("投影分母参数越界")
            values = _matrix(transform)
            values[3], values[7] = warp, 1.
            rows.extend(values)
        return self._draw(levels, size, matrix, mode, mask, mask_matrix,
                          overlay=(0., 0., 0., opacity[0] if mask is not None else -1.),
                          cutoff=threshold, shade=True, projection=_projection(offset, 0.), planes=rows, layer=layer, gradient=gradient,
                          stack_masks=stack_masks, strength=opacity[1])

    def _draw(self, levels, size, matrix, mode, masks, mask_matrix=None,
              mask_mode="BASE", overlay=(0., 0., 0., -1.), cutoff=-1., shade=False, coverage_grid=1,
              projection=(0., 0., 0.), second_matrix=None, mask_warp=0., planes=None, layer=(0., 0.), gradient=False, stack_masks=False, strength=0.):
        self._check_thread()
        if self.closed:
            raise RuntimeError("需要使用 with Sampler(...) 打开设备")
        if type(size) is not int or not 1 <= size <= 2048 or mode not in _FILTERS or mask_mode not in _FILTERS:
            raise ValueError("画面边长须为 1 至 2048 的整数，过滤方式须受支持")
        np, dev, ctx = self._np, self._dev, self._ctx
        atlas = _layers(np, levels)
        mask = _layers(np, masks) if masks is not None else atlas
        dx, dy, warp = projection
        params = (_F*56)(*_matrix(matrix), *_matrix(mask_matrix if masks is not None else matrix),
                         *overlay, cutoff, float(shade), float(coverage_grid), mask_warp,
                         dx/size, dy/size, warp, float(second_matrix is not None),
                         *_matrix(matrix if second_matrix is None else second_matrix),
                         *(planes or [0.]*16), *layer, float(stack_masks), strength)
        with ExitStack() as stack:
            def view(chain):
                h, w = chain[0].shape[:2]
                texture = _texture(stack, dev, w, h, chain)
                return _create(stack, dev, 7, "CreateShaderResourceView", [_P, _P], texture, None)

            base = view(atlas)
            srvs = (_P*2)(base, view(mask) if masks is not None else base)
            states = (_P*2)(self._samplers[mode], self._samplers[mask_mode])
            target = _texture(stack, dev, size, size)
            staging = _texture(stack, dev, size, size, staging=True)
            rtv = _create(stack, dev, 9, "CreateRenderTargetView", [_P, _P], target, None)
            desc = (_U*6)(ct.sizeof(params), 1, 4, 0, 0, 0)
            initial = _Data(ct.addressof(params), 0, 0)
            buf = _create(stack, dev, 3, "CreateBuffer", [_P, _P], desc, ct.byref(initial))
            viewport = (_F*6)(0, 0, size, size, 0, 1)
            # 绑定全屏三角形和像素着色器。异常时也要先解除所有绑定，再销毁本次对象。
            stack.callback(_method(ctx, 110, None))
            _method(ctx, 24, None, _U)(4)                                   # TRIANGLELIST
            _method(ctx, 44, None, _U, _P)(1, viewport)                     # RSSetViewports
            _method(ctx, 11, None, _P, _P, _U)(self._vs, None, 0)           # VSSetShader
            _method(ctx, 9, None, _P, _P, _U)(self._gradient if gradient else self._ps, None, 0)
            _method(ctx, 16, None, _U, _U, _P)(0, 1, ct.byref(buf))         # PSSetConstantBuffers
            _method(ctx, 8, None, _U, _U, _P)(0, 2, srvs)                   # PSSetShaderResources
            _method(ctx, 10, None, _U, _U, _P)(0, 2, states)                 # PSSetSamplers
            _method(ctx, 33, None, _U, _P, _P)(1, ct.byref(rtv), None)      # OMSetRenderTargets
            _method(ctx, 13, None, _U, _U)(3, 0)                            # Draw
            _method(ctx, 33, None, _U, _P, _P)(0, None, None)
            _method(ctx, 47, None, _P, _P)(staging, target)                 # CopyResource
            mapped = _Mapped()
            _check(_method(ctx, 14, _HR, _P, _U, _U, _U, _P)(
                staging, 0, 1, 0, ct.byref(mapped)), "Map")
            stack.callback(_method(ctx, 15, None, _P, _U), staging, 0)
            if not mapped.data or mapped.pitch < size*16:
                raise RuntimeError("D3D11 回读跨度异常")
            result = np.empty((size, size, 4), np.float32)
            for row in range(size):
                ct.memmove(result[row].ctypes.data, mapped.data+row*mapped.pitch, size*16)
            if not np.isfinite(result).all():
                raise RuntimeError("D3D11 返回非有限数")
            return result
