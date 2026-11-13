"""Apply the fish's pale-screen cleanup to an already encoded experimental clip.

Useful for comparing a matte correction without rerunning GPU enhancement.
Fresh source rebuilds include this cleanup before their first video encoding.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

import numpy as np

from .rebuild_tank_assets import read_exact, remove_screen_residue


def clean(source: Path, destination: Path, ffmpeg: str) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_suffix(".webm.lock")
    # Prevent two experimental workers from writing the same temporary video.
    with lock.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps({"pid": os.getpid(), "source": str(source)}))
    try:
        return _clean(source, destination, ffmpeg)
    finally:
        lock.unlink(missing_ok=True)


def _clean(source: Path, destination: Path, ffmpeg: str) -> dict:
    if source.resolve() == destination.resolve():
        raise ValueError("output must differ from input")
    probe = str(Path(ffmpeg).with_name("ffprobe.exe" if ffmpeg.endswith(".exe") else "ffprobe"))
    info = json.loads(subprocess.run([probe, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:stream_tags=alpha_mode", "-of", "json", str(source)],
        check=True, capture_output=True).stdout)["streams"][0]
    w, h, fps = info["width"], info["height"], info["r_frame_rate"]
    if info.get("tags", {}).get("alpha_mode") != "1":
        raise ValueError("input must be a transparent VP9 clip")
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(".part.webm")
    decoder = subprocess.Popen([ffmpeg, "-v", "error", "-threads", "1", "-c:v", "libvpx-vp9",
        "-i", str(source), "-f", "rawvideo", "-pix_fmt", "rgba", "-"], stdout=subprocess.PIPE)
    encoder = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
        "-s", f"{w}x{h}", "-r", fps, "-i", "-", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
        "-crf", "18", "-b:v", "0", "-auto-alt-ref", "0", "-cpu-used", "5", "-deadline", "good",
        "-row-mt", "1", "-threads", "4", "-an", str(tmp)], stdin=subprocess.PIPE)
    frames, removed = 0, 0
    try:
        while raw := read_exact(decoder.stdout, w*h*4):
            if len(raw) != w*h*4:
                raise RuntimeError("partial decoded frame")
            rgba = np.frombuffer(raw, np.uint8).reshape(h, w, 4).copy()
            before = int(rgba[..., 3].astype(np.uint64).sum())
            remove_screen_residue(rgba, feather=max(.5, w/1280*.25))
            removed += before - int(rgba[..., 3].astype(np.uint64).sum())
            encoder.stdin.write(rgba.tobytes())
            frames += 1
        encoder.stdin.close()
        if decoder.wait() or encoder.wait() or frames == 0:
            raise RuntimeError("decode/encode failed or input was empty")
        tmp.replace(destination)
        report = dict(source=str(source), output=str(destination), frames=frames, width=w, height=h,
            fps=fps, removed_alpha_sum=removed, source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            cleanup_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        destination.with_suffix(".cleanup.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        return report
    finally:
        for process in [decoder, encoder]:
            if process.poll() is None:
                process.terminate()
            process.wait()
        decoder.stdout.close()
        if not encoder.stdin.closed:
            try:
                encoder.stdin.close()
            except BrokenPipeError:
                pass
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ffmpeg", required=True)
    args = parser.parse_args()
    print(json.dumps(clean(args.source, args.out, args.ffmpeg), ensure_ascii=False), flush=True)
