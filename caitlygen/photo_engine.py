"""Free, local photo tools, run in a short-lived separate process so their memory is freed afterwards.

  remove_background  IS-Net general-use (via ONNX Runtime; the model rembg ships, Apache-2.0)
  upscale            Real-ESRGAN realesr-general-x4v3 (BSD-3), rebuilt as an ONNX graph from its released
                     weights, so no PyTorch is needed; run in tiles so memory stays small

Models are downloaded once from their official GitHub releases and checked against a pinned SHA-256.
Usage (internal): python -m caitlygen.photo_engine '<json spec>'  → prints a JSON result on the last line.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import pickle
import sys
import time
import zipfile
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

Image.MAX_IMAGE_PIXELS = 30_000_000

MODELS = {
    "isnet": ("isnet-general-use.onnx", "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
              "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"),
    "esrgan": ("realesr-general-x4v3.pth", "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
               "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292"),
}
MAX_SIDE = 4096
TILE, PAD = 192, 10


def model_path(models_dir: Path, key: str) -> Path:
    """The model file, downloaded and checked on first use."""
    name, url, sha = MODELS[key]
    p = models_dir / name
    if p.exists():
        return p
    import httpx
    models_dir.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    h = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(120, connect=20)) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                h.update(chunk)
                f.write(chunk)
    if h.hexdigest() != sha:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{name} didn't match its expected checksum; not using it.")
    tmp.replace(p)
    return p


def _session(path: Path):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = False     # these two halve peak memory on a small server
    so.enable_mem_pattern = False
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    return ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])


# ------------------------------------------------------------------ background removal (IS-Net)
def remove_background(img: Image.Image, models_dir: Path) -> Image.Image:
    rgb = img.convert("RGB")
    s = _session(model_path(models_dir, "isnet"))
    small = rgb.resize((1024, 1024), Image.LANCZOS)
    a = np.asarray(small, dtype=np.float32)
    a = a / max(1.0, float(a.max())) - 0.5                       # rembg's IS-Net normalisation (mean .5, std 1)
    x = a.transpose(2, 0, 1)[None].astype(np.float32)
    pred = s.run(None, {s.get_inputs()[0].name: x})[0][0, 0]
    pred = (pred - pred.min()) / max(1e-6, float(pred.max() - pred.min()))
    mask = Image.fromarray((pred * 255).astype(np.uint8)).resize(rgb.size, Image.LANCZOS)
    out = rgb.convert("RGBA")
    out.putalpha(mask)
    return out


# ------------------------------------------------------------------ upscaling (Real-ESRGAN, no PyTorch)
class _Storage:
    def __init__(self, dtype, key):
        self.dtype, self.key = dtype, key


def _load_pth(path: Path) -> dict[str, np.ndarray]:
    """Read a PyTorch checkpoint's tensors as numpy arrays without PyTorch."""
    zf = zipfile.ZipFile(path)
    prefix = zf.namelist()[0].split("/")[0]
    dtypes = {"FloatStorage": np.float32, "HalfStorage": np.float16, "DoubleStorage": np.float64}

    def rebuild(storage, offset, size, stride, *_):
        buf = np.frombuffer(zf.read(f"{prefix}/data/{storage.key}"), dtype=storage.dtype)
        if not size:
            return buf[offset:offset + 1].astype(np.float32).reshape(())
        return np.lib.stride_tricks.as_strided(buf[offset:], shape=tuple(size),
                                               strides=tuple(st * buf.itemsize for st in stride)).astype(np.float32)

    class U(pickle.Unpickler):
        def find_class(self, mod, name):
            if mod == "torch._utils" and name == "_rebuild_tensor_v2":
                return rebuild
            if mod == "torch" and name in dtypes:
                return dtypes[name]
            if mod == "collections" and name == "OrderedDict":
                import collections
                return collections.OrderedDict
            raise pickle.UnpicklingError(f"unexpected {mod}.{name} in the model file")

        def persistent_load(self, pid):
            _, dtype, key, _loc, _n = pid
            return _Storage(dtype, key)

    obj = U(io.BytesIO(zf.read(f"{prefix}/data.pkl"))).load()
    return obj.get("params_ema") or obj.get("params") or obj


def _esrgan_onnx(models_dir: Path) -> Path:
    """SRVGGNetCompact (x4) as an ONNX graph, built once from the released weights."""
    out = models_dir / "realesr-general-x4v3.onnx"
    if out.exists():
        return out
    import onnx
    from onnx import TensorProto, helper, numpy_helper
    w = _load_pth(model_path(models_dir, "esrgan"))
    convs = sorted({int(k.split(".")[1]) for k in w if k.startswith("body.") and w[k].ndim == 4})
    nodes, inits, cur = [], [], "input"
    for i in convs:
        wn, bn = f"body.{i}.weight", f"body.{i}.bias"
        inits += [numpy_helper.from_array(w[wn], wn), numpy_helper.from_array(w[bn], bn)]
        nodes.append(helper.make_node("Conv", [cur, wn, bn], [f"c{i}"], pads=[1, 1, 1, 1], kernel_shape=[3, 3]))
        cur = f"c{i}"
        act = f"body.{i + 1}.weight"
        if act in w and w[act].ndim == 1:  # PReLU after every conv but the last
            slope = w[act].reshape(-1, 1, 1)
            inits.append(numpy_helper.from_array(slope, act))
            nodes.append(helper.make_node("PRelu", [cur, act], [f"a{i}"]))
            cur = f"a{i}"
    nodes.append(helper.make_node("DepthToSpace", [cur], ["up"], blocksize=4, mode="CRD"))  # PixelShuffle(4)
    inits.append(numpy_helper.from_array(np.array([1, 1, 4, 4], dtype=np.float32), "scales"))
    nodes.append(helper.make_node("Resize", ["input", "", "scales"], ["base"], mode="nearest"))
    nodes.append(helper.make_node("Add", ["up", "base"], ["output"]))
    g = helper.make_graph(nodes, "realesr-general-x4v3",
                          [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, None, None])],
                          [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 3, None, None])], inits)
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)], producer_name="caitlygen")
    onnx.checker.check_model(m)
    tmp = out.with_suffix(".part")
    onnx.save(m, str(tmp))
    tmp.replace(out)
    return out


def upscale(img: Image.Image, scale: int, models_dir: Path) -> Image.Image:
    alpha = img.getchannel("A") if img.mode in ("RGBA", "LA") else None
    rgb = img.convert("RGB")
    w, h = rgb.size
    # never more than MAX_SIDE on the long side: shrink the input first instead of wasting work
    target = min(scale, MAX_SIDE / max(w, h))
    if target <= 1:
        return img
    # the model always enlarges 4x; for a smaller target, shrink first (internal size at most 1.5x the result)
    pre = min(1.0, (MAX_SIDE / 4) / max(w, h), target * 1.5 / 4)
    if pre < 1:
        rgb = rgb.resize((max(1, round(w * pre)), max(1, round(h * pre))), Image.LANCZOS)
    s = _session(_esrgan_onnx(models_dir))
    a = np.asarray(rgb, dtype=np.float32).transpose(2, 0, 1) / 255.0
    _, H, W = a.shape
    out = np.zeros((3, H * 4, W * 4), dtype=np.float32)
    for y in range(0, H, TILE):
        for x in range(0, W, TILE):
            y0, x0, y1, x1 = max(0, y - PAD), max(0, x - PAD), min(H, y + TILE + PAD), min(W, x + TILE + PAD)
            r = s.run(None, {"input": a[None, :, y0:y1, x0:x1]})[0][0]
            ty, tx = min(TILE, H - y), min(TILE, W - x)
            out[:, y * 4:(y + ty) * 4, x * 4:(x + tx) * 4] = r[:, (y - y0) * 4:(y - y0 + ty) * 4, (x - x0) * 4:(x - x0 + tx) * 4]
    big = Image.fromarray((np.clip(out, 0, 1).transpose(1, 2, 0) * 255 + 0.5).astype(np.uint8))
    final = (round(w * target), round(h * target))
    if big.size != final:
        big = big.resize(final, Image.LANCZOS)
    if alpha is not None:
        big.putalpha(alpha.resize(final, Image.LANCZOS))
    return big


# ------------------------------------------------------------------ one job
def _flatten(img: Image.Image, colour: str) -> Image.Image:
    bg = Image.new("RGB", img.size, colour)
    bg.paste(img, mask=img.getchannel("A"))
    return bg


def run(spec: dict) -> dict:
    t0 = time.time()
    models_dir = Path(spec["models_dir"])
    img = ImageOps.exif_transpose(Image.open(spec["input"]))
    img.load()
    applied, notes = [], []
    ops = spec["ops"]
    if "restore_faces" in ops:
        notes.append("Face restoration isn't available on this server yet (not enough memory), so it was skipped.")
    if "upscale" in ops:
        if spec.get("mock"):  # test mode: plain resize, no model
            img = img.resize((img.width * int(spec.get("scale", 2)), img.height * int(spec.get("scale", 2))), Image.LANCZOS)
        else:
            img = upscale(img, int(spec.get("scale", 2)), models_dir)
        applied.append("upscale")
    if "remove_background" in ops:
        if spec.get("mock"):  # test mode: near-white pixels become transparent
            rgba = img.convert("RGBA")
            mask = rgba.convert("L").point(lambda v: 0 if v > 235 else 255)
            rgba.putalpha(mask)
            img = rgba
        else:
            img = remove_background(img, models_dir)
        applied.append("remove_background")
        bg = spec.get("background", "transparent")
        if bg != "transparent":
            img = _flatten(img, "#ffffff" if bg == "white" else bg)
    fmt = spec["format"]
    out = Path(spec["output"])
    if fmt == "jpeg":
        if img.mode in ("RGBA", "LA"):
            img = _flatten(img.convert("RGBA"), "#ffffff")
        img.convert("RGB").save(out, "JPEG", quality=92, optimize=True)
    elif fmt == "webp":
        img.save(out, "WEBP", quality=92, method=4)
    else:
        img.save(out, "PNG", optimize=False)
    prev = img.copy()
    prev.thumbnail((480, 480))
    prev.save(Path(spec["preview"]), "PNG")
    return {"ops_applied": applied, "notes": notes, "width": img.width, "height": img.height,
            "bytes": out.stat().st_size, "seconds": round(time.time() - t0, 1)}


if __name__ == "__main__":
    try:
        print(json.dumps({"ok": True, **run(json.loads(sys.argv[1]))}))
    except Exception as e:  # reported back as a plain message
        print(json.dumps({"ok": False, "error": str(e)[:300]}))
        sys.exit(1)
