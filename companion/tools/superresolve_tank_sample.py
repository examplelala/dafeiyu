"""Offline GPU experiment for the existing fish, using official Real-ESRGAN weights.

Keeps the original animation timing/framing and emits transparent WebM previews.
No running pet/workbench configuration is modified. Requires torch/numpy/scipy.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
import time
import types
import urllib.request

import numpy as np
import torch
from torch import nn
from PIL import Image

from . import rebuild_tank_assets as matte

SOURCES = {
    "srvgg_arch.py": "https://raw.githubusercontent.com/xinntao/Real-ESRGAN/master/realesrgan/archs/srvgg_arch.py",
    "rrdbnet_arch.py": "https://raw.githubusercontent.com/XPixelGroup/BasicSR/master/basicsr/archs/rrdbnet_arch.py",
    "Real-ESRGAN-LICENSE": "https://raw.githubusercontent.com/xinntao/Real-ESRGAN/master/LICENSE",
    "BasicSR-LICENSE": "https://raw.githubusercontent.com/XPixelGroup/BasicSR/master/LICENSE.txt",
}
MODELS = {
    "animevideo": ("realesr-animevideov3.pth", "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth"),
    "anime6b": ("RealESRGAN_x4plus_anime_6B.pth", "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth"),
}


def fetch(url: str, path: Path) -> None:
    if path.is_file() and path.stat().st_size:
        return
    part = path.with_suffix(path.suffix + ".download")
    with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
    part.replace(path)


def load_model(name: str, cache: Path, device):
    cache.mkdir(parents=True, exist_ok=True)
    for filename, url in SOURCES.items():
        fetch(url, cache / filename)
    filename, url = MODELS[name]
    fetch(url, cache / filename)
    arch = "srvgg_arch.py" if name == "animevideo" else "rrdbnet_arch.py"
    # Import only the official network definition. BasicSR's optional dataset /
    # torchvision imports are unnecessary for inference and incompatible with
    # some recent PyTorch environments. Initialization is superseded by strict
    # loading of every pretrained parameter below.
    source = (cache / arch).read_text()
    source = "\n".join(line for line in source.splitlines()
                       if not line.startswith(("from basicsr.", "from .", "@ARCH_REGISTRY")))
    module = types.ModuleType("fish_official_arch")
    module.__dict__.update(nn=nn, torch=torch, F=torch.nn.functional,
        default_init_weights=lambda *args, **kwargs: None,
        make_layer=lambda block, count, **kwargs: nn.Sequential(*(block(**kwargs) for _ in range(count))),
        pixel_unshuffle=torch.nn.functional.pixel_unshuffle)
    exec(compile(source, str(cache / arch), "exec"), module.__dict__)
    if name == "animevideo":
        model = module.SRVGGNetCompact(num_in_ch=3, num_out_ch=3, num_feat=64,
                                      num_conv=16, upscale=4, act_type="prelu")
    else:
        model = module.RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64,
                              num_block=6, num_grow_ch=32, scale=4)
    weights = torch.load(cache / filename, map_location="cpu", weights_only=True)
    model.load_state_dict(weights.get("params_ema", weights.get("params", weights)), strict=True)
    model = model.eval().to(device=device, dtype=torch.float16)
    provenance = {"model": name, "weights_url": url,
                  "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in [cache / arch, cache / filename]}}
    return model, provenance


def enhance(rgb: np.ndarray, model, device, tile: int, pad: int) -> np.ndarray:
    h, w = rgb.shape[:2]
    result = np.empty((h * 4, w * 4, 3), dtype=np.uint8)
    with torch.inference_mode():
        for y in range(0, h, tile):
            for x in range(0, w, tile):
                x1, y1, x2, y2 = max(x-pad, 0), max(y-pad, 0), min(x+tile+pad, w), min(y+tile+pad, h)
                patch = np.ascontiguousarray(rgb[y1:y2, x1:x2].transpose(2, 0, 1))
                tensor = torch.from_numpy(patch).to(device=device, dtype=torch.float16).unsqueeze(0) / 255
                out = model(tensor).clamp_(0, 1)
                tx, ty = (x-x1)*4, (y-y1)*4
                tw, th = min(tile, w-x)*4, min(tile, h-y)*4
                pixels = (out[0, :, ty:ty+th, tx:tx+tw].float() * 255).round().byte()
                result[y*4:y*4+th, x*4:x*4+tw] = pixels.permute(1, 2, 0).cpu().numpy()
    return result


class Encoder:
    def __init__(self, ffmpeg, dst, standing, output_scale, crf, input_scale=4):
        self.dst, self.tmp = dst, dst.with_suffix(".part.webm")
        s = matte.TARGET_HEIGHT / standing["height"] * output_scale
        sw, sh = int(matte.W*s)//2*2, int(matte.H*s)//2*2
        w, h = matte.W*output_scale, matte.H*output_scale
        ox, oy = w/2-standing["center_x"]*s, matte.FEET_Y*output_scale-standing["max_y"]*s
        vf = (f"color=c=black@0:s={w}x{h}:r={matte.FPS},format=rgba[bg];"
              f"[0:v]format=gbrap,premultiply=inplace=1,scale={sw}:{sh}:flags=lanczos,"
              "unpremultiply=inplace=1,format=rgba[sc];"
              f"[bg][sc]overlay={ox:.1f}:{oy:.1f}:shortest=1:format=auto,format=yuva420p[v]")
        self.process = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-threads", "1",
            "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{matte.W*input_scale}x{matte.H*input_scale}",
            "-r", str(matte.FPS), "-i", "-", "-filter_complex_threads", "1", "-filter_complex", vf,
            "-map", "[v]", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", str(crf),
            "-b:v", "0", "-auto-alt-ref", "0", "-deadline", "good", "-cpu-used", "4",
            "-row-mt", "1", "-threads", "4", "-an", str(self.tmp)], stdin=subprocess.PIPE)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        if exc_type and self.process.poll() is None:
            self.process.terminate()
        code = self.process.wait()
        if exc_type or code:
            self.tmp.unlink(missing_ok=True)
            if not exc_type:
                raise RuntimeError(f"encoding failed: {code}")
        else:
            self.tmp.replace(self.dst)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--mask", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ffmpeg", required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--model", choices=MODELS, required=True)
    ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("--memory-gb", type=float, default=1.25)
    ap.add_argument("--tile", type=int, default=192)
    ap.add_argument("--seconds", type=float, default=5)
    ap.add_argument("--full", action="store_true", help="process the complete animation")
    ap.add_argument("--work-scale", type=int, choices=[2, 4], default=4,
                    help="matte at this resolution after model inference; use 2 for a faster 2x build")
    ap.add_argument("--scales", type=int, choices=[2, 4], nargs="+", default=[2, 4])
    ap.add_argument("--crf", type=int, default=22)
    args = ap.parse_args()
    if args.seconds <= 0 or args.tile < 32 or args.memory_gb <= 0:
        ap.error("seconds/memory must be positive and tile must be >=32")
    if max(args.scales) > args.work_scale:
        ap.error("output scales cannot exceed work scale; use --scales 2 with --work-scale 2")
    args.out.mkdir(parents=True, exist_ok=True)
    device = torch.device(f"cuda:{args.gpu}")
    torch.cuda.set_device(device)
    torch.cuda.set_per_process_memory_fraction(args.memory_gb * 1024**3 /
                                              torch.cuda.get_device_properties(device).total_memory, device)
    torch.set_num_threads(4)
    torch.backends.cudnn.benchmark = False
    model, provenance = load_model(args.model, args.cache, device)
    options = matte.Settings(args.ffmpeg, duration=None if args.full else args.seconds)
    standing = matte.measure(args.source, args.mask, options)
    pad = 24 if args.model == "animevideo" else 64
    begin, count = time.monotonic(), 0
    outputs = []
    with ExitStack() as stack:
        encoders = []
        for scale in sorted(set(args.scales)):
            dst = args.out / f"{args.source.stem}-{args.model}-{scale}x.webm"
            encoders.append(stack.enter_context(Encoder(args.ffmpeg, dst, standing, scale, args.crf, args.work_scale)))
            outputs.append(str(dst))
        for frame in matte.source_frames(args.source, args.mask, options):
            enhanced = enhance(frame, model, device, args.tile, pad)
            if args.work_scale == 2:
                enhanced = np.asarray(Image.fromarray(enhanced).resize((matte.W*2, matte.H*2), Image.Resampling.LANCZOS))
            rgba = matte.key_frame(enhanced, edge_width=args.work_scale*2, noise_floor=.06)
            if count == 0:
                Image.fromarray(enhanced).save(args.out / f"{args.source.stem}-{args.model}-source{args.work_scale}x.png")
                Image.fromarray(rgba).save(args.out / f"{args.source.stem}-{args.model}-alpha{args.work_scale}x.png")
            payload = rgba.tobytes()
            for encoder in encoders:
                encoder.process.stdin.write(payload)
            count += 1
            if count == 1 or count % 12 == 0:
                print(json.dumps(dict(frame=count, seconds=round(time.monotonic()-begin, 2),
                    gpu_peak_mb=round(torch.cuda.max_memory_allocated(device)/1024**2))), flush=True)
    if count == 0:
        raise RuntimeError("source produced no frames")
    report = dict(provenance=provenance, source=str(args.source), frames=count, fps=matte.FPS,
                  seconds=round(time.monotonic()-begin, 2), framing=standing,
                  outputs=outputs, args={k:str(v) if isinstance(v, Path) else v for k,v in vars(args).items()},
                  torch=torch.__version__, gpu=torch.cuda.get_device_name(device),
                  gpu_peak_mb=round(torch.cuda.max_memory_allocated(device)/1024**2))
    (args.out / f"{args.source.stem}-{args.model}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
