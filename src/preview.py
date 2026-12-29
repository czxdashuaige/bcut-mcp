"""Local offline FFmpeg cover and draft-plan preview. Never opens BCUT."""

import os
import subprocess
import tempfile
import uuid
from pathlib import Path

import imageio_ffmpeg
from plans import FORMATS, NO_WINDOW, STATE, require

FF = next((Path(imageio_ffmpeg.__file__).parent / "binaries").glob("ffmpeg*.exe"))
FLAGS = ["-nostdin", "-hide_banner", "-v", "error", "-n"]


def seconds(n):
    return f"{n / 1000:.6f}"


def source(row):
    m = row["media"]
    args = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS, "-threads", "2"]
    if m["kind"] == "image":
        args += [
            "-f",
            {
                ".jpg": "jpeg_pipe",
                ".jpeg": "jpeg_pipe",
                ".png": "png_pipe",
                ".webp": "webp_pipe",
                ".bmp": "bmp_pipe",
            }[Path(m["path"]).suffix.lower()],
        ]
    elif row["settings"].trim_in_ms:
        args += ["-ss", seconds(row["settings"].trim_in_ms)]
    return args + ["-i", m["path"]]


def ff(args, folder, timeout):
    require(sum(len(str(x)) + 3 for x in args) < 31200, "预览命令超长，请拆为更短的预览。")
    try:
        run = subprocess.run(
            [str(FF), *FLAGS, *args],
            cwd=folder,
            stdout=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("本地渲染超时，可缩短预览时长。") from exc
    if run.returncode:
        message = run.stderr.decode("utf-8", "replace").strip()[-600:]
        raise ValueError("本机 FFmpeg 渲染失败。" + message)


def cover(first, target):
    ff(
        source(first)
        + [
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            "-vf",
            "scale=1006:566:force_original_aspect_ratio=decrease,pad=1006:566:(ow-iw)/2:(oh-ih)/2:black,setsar=1",
            "-q:v",
            "3",
            "-update",
            "1",
            str(target),
        ],
        target.parent,
        30,
    )
    require(target.exists() and target.stat().st_size > 0, "无法生成草稿封面。")


def subtitle_file(path, w, h, caps):
    def clock(ms):
        q = round(ms / 10)
        return f"{q // 360000}:{q // 6000 % 60:02}:{q // 100 % 60:02}.{q % 100:02}"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,Microsoft YaHei,{int(h * 0.056)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,16,16,10,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    with path.open("w", encoding="utf-8-sig") as f:
        f.write(header)
        for c in caps:
            size = max(14, int(h * 0.056 * c.scale / 0.56))
            txt = (
                c.text.replace("\\", "＼")
                .replace("{", "｛")
                .replace("}", "｝")
                .replace("\r", "")
                .replace("\n", r"\N")
            )
            color = c.color[5:7] + c.color[3:5] + c.color[1:3]
            tags = r"{\pos(%d,%d)\fs%d\1c&H%s&}" % (w // 2, round(h * (1 - c.y) / 2), size, color)
            f.write(f"Dialogue: 0,{clock(c.start_ms)},{clock(c.end_ms)},Main,,0,0,0,,{tags}{txt}\n")


def tempo(speed):
    filters = []
    while speed > 2:
        filters.append("atempo=2")
        speed /= 2
    while speed < 0.5:
        filters.append("atempo=0.5")
        speed *= 2
    filters.append(f"atempo={speed:.9f}")
    return ",".join(filters)


def render(plan, b, limit_s):
    target = STATE / "previews"
    target.mkdir(parents=True, exist_ok=True)
    duration = min(limit_s * 1000, b["duration_ms"])
    factor = min(1, 1280 / max(plan.width, plan.height))
    w, h = [round(v * factor / 2) * 2 for v in [plan.width, plan.height]]
    rows = [r for r in b["rows"] if r["start"] < duration]
    inputs = []
    filters = []
    streams = []
    for i, row in enumerate(rows):
        m = row["media"]
        s = row["settings"]
        inputs += source(row)
        span = seconds(min(row["span"], duration - row["start"]))
        video = (
            "loop=loop=-1:size=1:start=0,setpts=N/(25*TB)"
            if m["kind"] == "image"
            else f"setpts=(PTS-STARTPTS)/{s.speed:.9f}"
        )
        filters.append(
            f"[{i}:v:0]{video},fps=30,scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,format=yuv420p,tpad=stop_mode=clone:stop_duration=0.1,trim=duration={span},setpts=PTS-STARTPTS[v{i}]"
        )
        audio = (
            f"[{i}:a:0]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,{tempo(s.speed)},volume={s.gain_db}dB,apad"
            if m["has_audio"]
            else "anullsrc=r=48000:cl=stereo"
        )
        filters.append(f"{audio},atrim=duration={span},asetpts=PTS-STARTPTS[a{i}]")
        streams.append(f"[v{i}][a{i}]")
    filters.append("".join(streams) + f"concat=n={len(rows)}:v=1:a=1[base][orig]")
    audio = ["[orig]"]
    for j, row in enumerate([a for a in b["audio"] if a["start"] < duration]):
        inputs += source(row)
        s = row["settings"]
        mix = f"[{j + len(rows)}:a:0]atrim=duration={seconds(row['span'])},asetpts=PTS-STARTPTS,aresample=48000,volume={s.gain_db}dB"
        if s.fade_in_ms:
            mix += f",afade=t=in:st=0:d={seconds(s.fade_in_ms)}"
        if s.fade_out_ms:
            mix += (
                f",afade=t=out:st={seconds(row['span'] - s.fade_out_ms)}:d={seconds(s.fade_out_ms)}"
            )
        mix += f",adelay={s.start_ms}:all=1[extra{j}]"
        filters.append(mix)
        audio.append(f"[extra{j}]")
    if len(audio) > 1:
        filters.append("".join(audio) + f"amix=inputs={len(audio)}:duration=first:normalize=0[mix]")
    with tempfile.TemporaryDirectory(dir=target) as name:
        tmp = Path(name)
        if b["captions"]:
            subtitle_file(tmp / "local.ass", w, h, b["captions"])
            filters.append("[base]ass=local.ass[title]")
        (tmp / "preview.ffgraph").write_text(";\n".join(filters), encoding="ascii")
        ff(
            inputs
            + [
                "-filter_complex_threads",
                "3",
                "-filter_complex_script",
                "preview.ffgraph",
                "-map",
                "[title]" if b["captions"] else "[base]",
                "-map",
                "[mix]" if len(audio) > 1 else "[orig]",
                "-t",
                seconds(duration),
                "-r",
                "30",
                "-fps_mode",
                "cfr",
                "-c:v",
                "libx264",
                "-threads",
                "3",
                "-crf",
                "21",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                "result.mp4",
            ],
            tmp,
            90,
        )
        output = target / ("BCUT-preview-" + uuid.uuid4().hex[:14] + ".mp4")
        os.rename(tmp / "result.mp4", output)
    return dict(
        file=str(output),
        duration_ms=duration,
        full_length=duration == b["duration_ms"],
        width=w,
        height=h,
        warnings=[
            *b["warnings"],
            "FFmpeg 根据方案生成参考片。样式及留边可能略有差异，不含必剪手工修改或原生转场。",
        ],
    )
