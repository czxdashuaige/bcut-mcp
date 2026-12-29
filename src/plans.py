"""Validated inputs for the local BCUT adapter. No URLs, shell commands or output paths in inputs."""

import ctypes
import os
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Literal

import av
from pydantic import BaseModel, ConfigDict, Field, field_validator

HERE = Path(__file__).resolve().parent
HOME = Path.home()
ROOT = Path(os.environ.get("BCUT_DRAFT_ROOT", HOME / "Documents" / "Bcut Drafts"))


def bcut_home():
    """Resolve the desktop install without relying on the developer's disk layout."""
    import winreg

    if os.environ.get("BCUT_HOME"):
        return Path(os.environ["BCUT_HOME"])
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, path in (
        (winreg.HKEY_CURRENT_USER, key),
        (winreg.HKEY_LOCAL_MACHINE, key),
        (winreg.HKEY_LOCAL_MACHINE, key.replace("SOFTWARE", r"SOFTWARE\WOW6432Node")),
    ):
        try:
            with winreg.OpenKey(hive, path) as apps:
                for i in range(winreg.QueryInfoKey(apps)[0]):
                    try:
                        with winreg.OpenKey(apps, winreg.EnumKey(apps, i)) as item:
                            label = winreg.QueryValueEx(item, "DisplayName")[0]
                            if not str(label).casefold().startswith(("必剪", "bcut")):
                                continue
                            location = winreg.QueryValueEx(item, "InstallLocation")[0]
                            if not isinstance(location, str) or not location:
                                continue
                            candidate = Path(location)
                            if (len(candidate.drive) == 2 and candidate.is_absolute()
                                    and (candidate / "BCUT.exe").is_file()):
                                return candidate
                    except OSError:
                        continue
        except OSError:
            continue
    return Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "BcutBilibili"


BCUT = bcut_home()
STATE = HERE.parent / "state"
FONT = BCUT / "Font" / "Source Han Sans CN Medium.ttf"
RES = Path(os.environ.get("BCUT_RES_DIR", HOME / "AppData/Local/BCUT/local_res"))
if len(sys.argv) == 3 and sys.argv[1] == "--test-root":
    # Only available on direct process startup. Tests never touch the desktop draft list.
    folder = Path(sys.argv[2]).resolve(strict=True)
    if not (folder / "isolated-test").is_file() or folder == ROOT.resolve():
        raise RuntimeError("Not a marked test directory")
    ROOT = folder / "drafts"
    STATE = folder / "state"

IMG = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
SOUND = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus"}
VIDEO = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".ts", ".flv"}
MEDIA = IMG | SOUND | VIDEO
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,flv,wav,mp3,aac,flac,ogg,png_pipe,jpeg_pipe,bmp_pipe,webp_pipe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def filepath(value, suffixes=MEDIA):
    p = Path(value)
    require(
        p.is_absolute()
        and re.fullmatch("[A-Za-z]:", p.drive)
        and ":" not in str(p)[2:]
        and "\0" not in str(p),
        "请使用本机完整路径，例如 D:/素材/镜头.mp4，不接受网址、网络共享或相对路径。",
    )
    require(p.suffix.lower() in suffixes, f"不支持文件扩展名 {p.suffix}")
    require(ctypes.windll.kernel32.GetDriveTypeW(p.anchor) in (2, 3, 5, 6), "仅支持本机磁盘文件。")
    p = p.resolve(strict=True)
    require(
        re.fullmatch("[A-Za-z]:", p.drive)
        and p.suffix.lower() in suffixes
        and p.is_file()
        and ctypes.windll.kernel32.GetDriveTypeW(p.anchor) in (2, 3, 5, 6),
        "仅接受本机素材文件。",
    )
    return p


def probe(value):
    p = filepath(value)
    try:
        fmt = {
            "jpg": "jpeg_pipe",
            "jpeg": "jpeg_pipe",
            "png": "png_pipe",
            "webp": "webp_pipe",
            "bmp": "bmp_pipe",
        }.get(p.suffix[1:].lower())
        with av.open(
            str(p), format=fmt, options={"protocol_whitelist": "file", "format_whitelist": FORMATS}
        ) as src:
            pic = p.suffix.lower() in IMG
            v = next((st for st in src.streams.video if not (int(st.disposition) & 1024)), None)
            a = next(iter(src.streams.audio), None)
            if pic:
                require(v is not None, "图片解码失败。")
            elif p.suffix.lower() in SOUND:
                v = None
            require(v is not None or a is not None, "未识别到媒体流。")
            track = v if v is not None else a
            if track.duration is not None and track.time_base:
                dur = round(float(track.duration * track.time_base) * 1000)
            else:
                dur = round((src.duration or 0) / 1000)
            require(pic or dur > 0, "未能获取时长，请先转为常规 MP4 或 WAV。")
            fps = (
                Fraction(v.average_rate or v.base_rate or 30).limit_denominator(100000)
                if v and not pic
                else Fraction(0)
            )
            if v:
                require(0 < v.cctx.width <= 16384 and 0 < v.cctx.height <= 16384, "无效画面尺寸。")
            return dict(
                path=p.as_posix(),
                kind="image" if pic else "video" if v else "audio",
                duration_ms=0 if pic else dur,
                width=v.cctx.width if v else 0,
                height=v.cctx.height if v else 0,
                fps_num=fps.numerator,
                fps_den=fps.denominator,
                has_audio=bool(a),
                size_bytes=p.stat().st_size,
            )
    except (av.error.FFmpegError, OverflowError) as exc:
        raise ValueError(f"无法解析 {p.name}，请核实格式和文件完整性。") from exc


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Cut(Base):
    path: str = Field(min_length=1, max_length=1024, description="本地视频或静态图片的绝对路径。")
    trim_in_ms: int = Field(default=0, ge=0, description="原视频入点。")
    trim_out_ms: int | None = Field(default=None, gt=0, description="原视频出点，省略即到末尾。")
    image_ms: int | None = Field(
        default=None, ge=100, le=3600000, description="图片时长，默认 3000 毫秒。"
    )
    speed: float = Field(default=1, ge=0.25, le=4)
    gain_db: float = Field(default=0, ge=-120, le=12, description="原声增益，-120 为静音。")
    transition: str | None = Field(
        default=None,
        max_length=60,
        description="从上一段进入本段的已安装转场名或 ID，先用 list_transitions 确认。",
    )
    transition_ms: int | None = Field(default=None, ge=100, le=3000)


class Caption(Base):
    text: str = Field(min_length=1, max_length=500)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    y: float = Field(default=-0.73, ge=-0.94, le=0.94, description="垂直位置，负数在下。")
    color: str = Field(default="#FFFFFF", pattern="^#[a-fA-F0-9]{6}$")
    scale: float = Field(default=0.56, ge=0.15, le=1.5)


class Audio(Base):
    path: str = Field(
        min_length=1, max_length=1024, description="本机已有的音频文件，建议 WAV 或 MP3。"
    )
    start_ms: int = Field(default=0, ge=0)
    trim_in_ms: int = Field(default=0, ge=0)
    trim_out_ms: int | None = Field(default=None, gt=0)
    gain_db: float = Field(default=0, ge=-120, le=12)
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)


class Plan(Base):
    name: str = Field(min_length=1, max_length=80, description="草稿显示名，每次创建新版本。")
    width: int = Field(default=1920, ge=160, le=4096, multiple_of=2)
    height: int = Field(default=1080, ge=160, le=4096, multiple_of=2)
    fps: Literal[24, 25, 30, 50, 60] = 30
    clips: list[Cut] = Field(
        min_length=1, max_length=500, description="按顺序拼接。时间单位均为毫秒。"
    )
    captions: list[Caption] = Field(
        default_factory=list, max_length=5000, description="相对成片的独立可编辑字幕，勿重叠。"
    )
    srt_path: str | None = Field(
        default=None,
        max_length=1024,
        description="可选，本机 UTF-8 / GB18030 的 .srt 字幕，按成片时间合并。",
    )
    audio: list[Audio] = Field(
        default_factory=list, max_length=24, description="独立音轨，默认自动截到画面终点。"
    )

    @field_validator("name")
    @classmethod
    def valid_name(cls, v):
        require(not re.search(r"[\x00-\x1f]", v), "工程名不可含控制字符。")
        return v


def srt(text_path):
    path = filepath(text_path, {".srt"})
    require(0 < path.stat().st_size <= 4000000, "SRT 文件为空或超过 4 MB。")
    data = path.read_bytes()
    try:
        txt = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        txt = data.decode("gb18030")
    pat = r"(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{1,3})"

    def ms(v):
        return ((int(v[0]) * 60 + int(v[1])) * 60 + int(v[2])) * 1000 + int(v[3].ljust(3, "0"))

    for i, block in enumerate(re.split(r"\n[ \t]*\n+", txt.replace("\r\n", "\n").strip()), 1):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        m = re.fullmatch(pat + r"\s*-->\s*" + pat, lines[0].strip()) if lines else None
        require(m is not None and len(lines) > 1, f"SRT 第 {i} 段格式错误。")
        yield Caption(
            text="\n".join(lines[1:]), start_ms=ms(m.groups()[:4]), end_ms=ms(m.groups()[4:])
        )


def prepare(plan, transitions):
    cache = {}

    def meta(p):
        if p not in cache:
            cache[p] = probe(p)
        return cache[p]

    warnings = []
    rows = []
    cursor = 0
    for i, c in enumerate(plan.clips):
        m = meta(c.path)
        require(m["kind"] != "audio", f"第 {i + 1} 个片段是音频，请放在 audio 中。")
        if m["kind"] == "image":
            require(
                c.speed == 1 and not c.trim_in_ms and c.trim_out_ms is None and c.gain_db == 0,
                "图片仅支持 image_ms 和转场。",
            )
            span = out = c.image_ms or 3000
        else:
            require(c.image_ms is None, "视频请用 trim_in_ms 和 trim_out_ms。")
            out = c.trim_out_ms or m["duration_ms"]
            require(
                c.trim_in_ms < out <= m["duration_ms"],
                f"片段 {i + 1} 裁切区间无效，原时长 {m['duration_ms']} ms。",
            )
            span = round((out - c.trim_in_ms) / c.speed)
        require(span >= 1000 / plan.fps - 0.5, "片段实际长度不足一帧。")
        tr = None
        if c.transition is not None:
            require(i > 0, "第一个片段前不能加转场。")
            tr = next((v for v in transitions if c.transition in (v["id"], v["name"])), None)
            require(tr is not None, f"本机没有可用的转场 {c.transition}，先调用 list_transitions。")
            length = c.transition_ms or 400
            require(
                length <= min(rows[-1]["span"], span) // 2, "转场长度不得超过两侧较短片段的一半。"
            )
            tr = dict(tr, duration_ms=length)
        else:
            require(c.transition_ms is None, "填写转场时长还需指定 transition。")
        rows.append(
            dict(
                media=m,
                settings=c,
                start=cursor,
                end=cursor + span,
                span=span,
                out=out,
                transition=tr,
            )
        )
        cursor += span
    require(cursor <= 86400000, "成片时长超过 24 小时。")
    captions = list(plan.captions)
    if plan.srt_path:
        captions.extend(srt(plan.srt_path))
    require(len(captions) <= 5000, "最多 5000 条字幕。")
    captions.sort(key=lambda c: c.start_ms)
    last = 0
    for i, c in enumerate(captions):
        require(
            last <= c.start_ms < c.end_ms <= cursor and "\0" not in c.text,
            f"第 {i + 1} 条字幕重叠、越界或文本无效，成片时长 {cursor} ms。",
        )
        last = c.end_ms
    audio = []
    for i, a in enumerate(plan.audio):
        m = meta(a.path)
        require(m["kind"] == "audio", "独立音轨请使用音频文件。")
        out = a.trim_out_ms or min(m["duration_ms"], a.trim_in_ms + cursor - a.start_ms)
        span = out - a.trim_in_ms
        require(
            span > 0
            and out <= m["duration_ms"]
            and a.start_ms + span <= cursor
            and a.fade_in_ms + a.fade_out_ms <= span,
            f"音轨 {i + 1} 裁剪、放置时间或淡入淡出越界。",
        )
        audio.append(
            dict(media=m, settings=a, start=a.start_ms, end=a.start_ms + span, out=out, span=span)
        )
    if any(r["transition"] for r in rows):
        warnings.append("必剪原生转场效果和重叠时长需在必剪中复核。预览使用硬切。")
    if any(
        abs(m["width"] / m["height"] - plan.width / plan.height) > 0.01
        for m in cache.values()
        if m["height"]
    ):
        warnings.append("部分素材宽高比和画布不同，预览按完整画面居中留边。")
    media = {m["path"]: m for m in cache.values()}
    return dict(
        rows=rows,
        audio=audio,
        captions=captions,
        media=media,
        duration_ms=cursor,
        warnings=warnings,
    )
