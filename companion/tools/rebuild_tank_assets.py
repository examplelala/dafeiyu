"""Rebuild the tank's transparent animations from the original 720p green screen.

Requires numpy, scipy and FFmpeg with libvpx-vp9. Run with --help for paths.
The output is explicit so a preview can be made without replacing live assets.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
from scipy.ndimage import binary_dilation, binary_erosion, distance_transform_edt, gaussian_filter

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "companion/runtime/dsh-pet-hd"
W, H, FPS = 1280, 720, 24
TARGET_HEIGHT, FEET_Y = 533, 661
ALIASES = {
    "碎碎念-发呆碎碎念": "岁岁念-发呆碎碎念",
    "碎碎念-对屏碎碎念": "岁岁念-对屏碎碎念",
    "碎碎念-擦桌碎碎念": "岁岁念-擦桌碎碎念",
    "期待开饭": "期待开饭 ",
}


@dataclass(frozen=True)
class Settings:
    ffmpeg: str
    crf: int = 24
    duration: float | None = None
    edge_width: int = 2
    noise_floor: float = 0.06


def read_exact(stream, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = stream.read(size - len(chunks))
        if not chunk:
            break
        chunks.extend(chunk)
    return bytes(chunks)


def foreground_mask(frame: np.ndarray, saturation_min: float = .15) -> np.ndarray:
    """Coarse trimap seed only; it is not used as the final hard alpha edge."""
    r, g, b = np.moveaxis(frame.astype(np.float32) / 255, -1, 0)
    mx, mn = np.maximum.reduce([r, g, b]), np.minimum.reduce([r, g, b])
    delta = mx - mn
    den = np.maximum(delta, 1e-6)
    hue = np.where(mx == r, ((g - b) / den) % 6,
                   np.where(mx == g, (b - r) / den + 2, (r - g) / den + 4)) * 60
    sat = delta / np.maximum(mx, 1e-6)
    return ~((delta > 0) & (hue >= 64) & (hue <= 176) & (sat >= saturation_min) & (mx >= .15))


def remove_screen_residue(rgba: np.ndarray, feather: float = .5) -> np.ndarray:
    """Remove pale green islands inside hair/foot gaps of this blue-white fish.

    These islands can be wider than the contour band, so edge unmixing alone
    cannot remove them. This character has no green costume parts. Do not apply
    this color-specific cleanup to arbitrary characters with green details.
    """
    visible = rgba[..., 3] > 0
    # A 4x canvas is mostly transparent. Classify only visible pixels and blur
    # only the residue bounds, rather than allocating full-canvas HSV planes.
    candidates = ~foreground_mask(rgba[visible, :3], saturation_min=.08)
    if candidates.any():
        screen = np.zeros(visible.shape, dtype=bool)
        screen[visible] = candidates
        ys, xs = np.where(screen)
        pad = int(feather * 4 + 1)
        box = np.s_[max(0, int(ys.min())-pad):min(rgba.shape[0], int(ys.max())+pad+1),
                    max(0, int(xs.min())-pad):min(rgba.shape[1], int(xs.max())+pad+1)]
        removal = gaussian_filter(screen[box].astype(np.float32), sigma=feather)
        removal[screen[box]] = 1
        crop = rgba[box]
        crop[..., 3] = np.rint(crop[..., 3] * (1 - removal)).astype(np.uint8)
        crop[crop[..., 3] == 0] = 0
    return rgba


def key_frame(frame: np.ndarray, edge_width: int = 2, noise_floor: float = .06) -> np.ndarray:
    """Solve C = alpha*F + (1-alpha)*B in a narrow band around the contour.

    Nearby opaque foreground/background supply F/B. Interior white/blue pixels
    stay untouched; mixed green edges receive continuous alpha and screen-color
    subtraction. The noise floor rejects compressed green-screen residue.
    """
    fg = foreground_mask(frame)
    core = binary_erosion(fg, iterations=edge_width, border_value=0)
    background = ~binary_dilation(fg, iterations=edge_width + 1)
    rgba = np.zeros((*frame.shape[:2], 4), dtype=np.uint8)
    if not core.any():
        return rgba
    if not background.any():
        rgba[..., :3], rgba[..., 3] = frame, 255
        return rgba

    # Work within the character bounds, with background on every side. This
    # avoids full-canvas nearest-neighbor searches for every frame.
    ys, xs = np.where(~background)
    y0, y1 = max(0, int(ys.min()) - 2), min(frame.shape[0], int(ys.max()) + 3)
    x0, x1 = max(0, int(xs.min()) - 2), min(frame.shape[1], int(xs.max()) + 3)
    box = np.s_[y0:y1, x0:x1]
    c = frame[box].astype(np.float32)
    inner, outer = core[box], background[box]
    fi = distance_transform_edt(~inner, return_distances=False, return_indices=True)
    bi = distance_transform_edt(~outer, return_distances=False, return_indices=True)
    f, b = c[tuple(fi)], c[tuple(bi)]
    d = f - b
    raw_alpha = np.clip(np.sum((c - b) * d, axis=2) /
                        np.maximum(np.sum(d * d, axis=2), 1), 0, 1)
    raw_alpha[inner], raw_alpha[outer] = 1, 0
    alpha = np.clip((raw_alpha - noise_floor) / (1 - noise_floor), 0, 1)
    color = (c - (1 - raw_alpha[..., None]) * b) / np.maximum(raw_alpha[..., None], .04)
    # Low-opacity color recovery amplifies codec noise. Blend toward the nearby
    # foreground instead of leaving bright/green speckles at the silhouette.
    trust = np.clip(raw_alpha[..., None] / .25, 0, 1)
    color = np.clip(trust * color + (1 - trust) * f, 0, 255)
    color[inner] = c[inner]
    color[alpha == 0] = 0
    rgba[box] = np.dstack([color.astype(np.uint8), np.rint(alpha * 255).astype(np.uint8)])
    return remove_screen_residue(rgba, feather=max(.5, edge_width / 8))


def fill_watermark(frame: np.ndarray, mask: np.ndarray) -> None:
    wm = binary_dilation(mask == 255, iterations=6)
    if wm.any():
        border = np.concatenate([frame[:24].reshape(-1, 3), frame[-24:].reshape(-1, 3),
                                 frame[:, :24].reshape(-1, 3), frame[:, -24:].reshape(-1, 3)])
        frame[wm] = np.median(border, axis=0).astype(np.uint8)


def source_frames(video: Path, mask: Path, settings: Settings, *, seek=None, count=None):
    """Yield paired RGB/mask frames; a truncated mask is an error, never success."""
    processes = []
    try:
        for path, fmt in [(video, "rgb24"), (mask, "gray")]:
            cmd = [settings.ffmpeg, "-v", "error", "-threads", "1"]
            if seek is not None:
                cmd += ["-sseof", str(seek)]
            cmd += ["-i", str(path)]
            if settings.duration is not None and count is None:
                cmd += ["-t", str(settings.duration)]
            if count is not None:
                cmd += ["-frames:v", str(count)]
            processes.append(subprocess.Popen(cmd + ["-f", "rawvideo", "-pix_fmt", fmt, "-"],
                                               stdout=subprocess.PIPE))
        while True:
            rgb = read_exact(processes[0].stdout, W * H * 3)
            if not rgb:
                break
            gray = read_exact(processes[1].stdout, W * H)
            if len(rgb) != W * H * 3 or len(gray) != W * H:
                raise RuntimeError("truncated source frame or watermark mask")
            frame = np.frombuffer(rgb, np.uint8).reshape(H, W, 3).copy()
            fill_watermark(frame, np.frombuffer(gray, np.uint8).reshape(H, W))
            yield frame
        code = processes[0].wait()
        if code:
            raise RuntimeError(f"source decode failed: {code}")
        # A shared watermark mask can be longer than this animation. Do not
        # wait on its unread stdout: a full pipe would block the decoder.
        if processes[1].poll() is not None and processes[1].returncode:
            raise RuntimeError(f"mask decode failed: {processes[1].returncode}")
    finally:
        for p in processes:
            if p.stdout:
                p.stdout.close()
            if p.poll() is None:
                p.terminate()
            p.wait()


def measure(video: Path, mask: Path, settings: Settings) -> dict:
    # Use the original coarse framing to avoid shifting the character when the
    # edge algorithm changes. Average the first/last five standing frames.
    heights, centers, bottoms = [], [], []
    for seek in [None, -.2]:
        for frame in source_frames(video, mask, settings, seek=seek, count=5):
            ys, xs = np.where(foreground_mask(frame))
            if len(xs):
                heights.append(int(ys.max() - ys.min() + 1))
                centers.append(float(np.median(xs)))
                bottoms.append(int(ys.max()))
    if not heights:
        raise RuntimeError("no foreground detected")
    return dict(height=float(np.mean(heights)), center_x=float(np.mean(centers)),
                max_y=float(np.mean(bottoms)))


def encode(video: Path, mask: Path, dst: Path, standing: dict, settings: Settings) -> int:
    scale = TARGET_HEIGHT / standing["height"]
    sw, sh = int(W * scale) // 2 * 2, int(H * scale) // 2 * 2
    ox, oy = W / 2 - standing["center_x"] * scale, FEET_Y - standing["max_y"] * scale
    # Resize premultiplied RGB/alpha together. Straight-alpha resizing would mix
    # hidden background colors back into the visible edge.
    filters = (f"color=c=black@0:s={W}x{H}:r={FPS},format=rgba[bg];"
               f"[0:v]format=gbrap,premultiply=inplace=1,scale={sw}:{sh}:flags=lanczos,"
               "unpremultiply=inplace=1,format=rgba[sc];"
               f"[bg][sc]overlay={ox:.1f}:{oy:.1f}:shortest=1:format=auto,format=yuva420p[v]")
    cmd = [settings.ffmpeg, "-y", "-v", "error", "-threads", "1",
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-filter_complex_threads", "1", "-filter_complex", filters, "-map", "[v]",
           "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", str(settings.crf), "-b:v", "0",
           "-auto-alt-ref", "0", "-deadline", "good", "-cpu-used", "4", "-row-mt", "1",
           "-threads", "2", "-an", str(dst)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    count = 0
    try:
        for frame in source_frames(video, mask, settings):
            rgba = key_frame(frame, settings.edge_width, settings.noise_floor)
            p.stdin.write(rgba.tobytes())
            count += 1
        p.stdin.close()
        if p.wait() or count == 0:
            raise RuntimeError("encoding failed or input was empty")
        return count
    finally:
        if not p.stdin.closed:
            try:
                p.stdin.close()
            except BrokenPipeError:
                pass
        if p.poll() is None:
            p.terminate()
        p.wait()


def fingerprint(video: Path, mask: Path, settings: Settings) -> dict:
    def file_info(path):
        stat = path.stat()
        return dict(path=str(path.resolve()), size=stat.st_size, mtime_ns=stat.st_mtime_ns)
    return dict(script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                source=file_info(video), mask=file_info(mask), settings=asdict(settings))


def build(job) -> tuple[str, str, bool]:
    video, mask, dst, settings, force = job
    tmp = dst.with_suffix(".part.webm")
    stamp = dst.with_suffix(".build.json")
    stamp_tmp = stamp.with_suffix(".json.tmp")
    try:
        expected = fingerprint(video, mask, settings)
        if not force and dst.exists() and stamp.exists():
            try:
                saved = json.loads(stamp.read_text(encoding="utf-8"))
                if saved["inputs"] == expected and saved["output_size"] == dst.stat().st_size:
                    return video.name, "SKIP (matching build)", True
            except (ValueError, KeyError):
                pass
        standing = measure(video, mask, settings)
        frames = encode(video, mask, tmp, standing, settings)
        report = dict(inputs=expected, framing=standing, frames=frames, output_size=tmp.stat().st_size)
        stamp_tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, dst)
        os.replace(stamp_tmp, stamp)
        return video.name, f"OK {frames} frames, {dst.stat().st_size / 1e6:.2f} MB", True
    except Exception as exc:
        return video.name, f"FAIL {exc}", False
    finally:
        tmp.unlink(missing_ok=True)
        stamp_tmp.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src", type=Path, default=ASSETS / "sources")
    ap.add_argument("--out", type=Path, required=True, help="explicit output folder; use a preview folder first")
    ap.add_argument("--names", nargs="+", help="published animation names without .webm")
    ap.add_argument("--ffmpeg", default=shutil.which("ffmpeg"), help="FFmpeg executable path")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--crf", type=int, default=24)
    ap.add_argument("--duration", type=float, help="encode only the first N seconds for comparison")
    ap.add_argument("--edge-width", type=int, default=2)
    ap.add_argument("--noise-floor", type=float, default=.06)
    ap.add_argument("--force", action="store_true", help="rebuild even when source/settings match")
    args = ap.parse_args()
    if not args.ffmpeg or not shutil.which(args.ffmpeg):
        ap.error("FFmpeg not found; pass --ffmpeg /path/to/ffmpeg")
    if args.workers < 1 or not 0 <= args.crf <= 63 or not 1 <= args.edge_width <= 8:
        ap.error("workers must be positive, CRF 0..63, edge width 1..8")
    if not 0 <= args.noise_floor < .5 or (args.duration is not None and args.duration <= 0):
        ap.error("noise floor must be 0..<0.5 and duration must be positive")
    settings = Settings(str(Path(shutil.which(args.ffmpeg)).resolve()), args.crf, args.duration,
                        args.edge_width, args.noise_floor)
    mask = args.src / "watermark_mask_v5.mkv"
    if not mask.is_file():
        ap.error(f"missing watermark mask: {mask}")
    published = ROOT / "companion/runtime/node_modules/dsh-pet/assets/webm"
    names = args.names or sorted(p.stem for p in published.glob("*.webm"))
    if not names:
        ap.error("no published animations found; supply --names")
    jobs = []
    for name in dict.fromkeys(names):
        if Path(name).name != name or "/" in name or "\\" in name or name in {".", ".."}:
            ap.error(f"invalid animation name: {name}")
        video = args.src / (ALIASES.get(name, name) + ".mp4")
        if not video.is_file():
            ap.error(f"missing source: {video}")
        jobs.append((video, mask, args.out / f"{name}.webm", settings, args.force))
    args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    def report(results):
        failed = 0
        for i, (name, status, ok) in enumerate(results, 1):
            print(f"[{i}/{len(jobs)}] {name}: {status}", flush=True)
            failed += not ok
        return failed

    if args.workers == 1:
        failed = report(map(build, jobs))
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            failed = report(pool.map(build, jobs))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
