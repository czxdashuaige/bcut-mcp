"""Native Windows BCUT 3.11.25 drafts. Only creates new projects, never replaces an existing one."""

import datetime as dt
import json
import msvcrt
import os
import secrets
import shutil
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from plans import FONT, HERE, RES, ROOT, STATE, Plan, filepath, require

T = json.loads((HERE / "templates.json").read_text("utf-8"))
INDEX = ROOT / "draftInfo.json"
VERSION = "3.11.25"


def installed_version():
    from plans import BCUT
    from win32api import GetFileVersionInfo

    exe = BCUT / "BCUT.exe"
    if not exe.is_file():
        return None
    info = GetFileVersionInfo(str(exe), "\\")
    ms, ls = info["FileVersionMS"], info["FileVersionLS"]
    return f"{ms >> 16}.{ms & 65535}.{ls >> 16}.{ls & 65535}"


def uid():
    return str(10**18 + secrets.randbelow(8 * 10**18))


def ident():
    return str(time.time_ns() // 1000000 * 1000000 + secrets.randbelow(1000000))


def plain(p):
    require(p.resolve() == p.absolute(), "草稿目录中存在符号链接或重定向，已停止操作。")
    return p


def safe_json(p, limit=64000000):
    require(plain(p).stat().st_size <= limit, "工程文件过大，无法读取。")
    return json.loads(p.read_bytes())


def folder(draft_id):
    try:
        key = str(uuid.UUID(draft_id)).upper()
    except ValueError as exc:
        raise ValueError("草稿 ID 格式无效，请用 list_drafts 获取。") from exc
    return plain(ROOT / key)


def entries():
    return safe_json(INDEX)["draftInfos"]


def find(draft_id):
    p = folder(draft_id)
    for entry in entries():
        if p.name == entry["id"].upper():
            return p, entry
    raise ValueError("找不到已登记的草稿。请先用 list_drafts 获取 ID。")


def newest(p):
    latest = max(p.glob("*.bjson"), key=lambda x: x.stat().st_mtime_ns, default=None)
    require(latest is not None, "草稿快照不可用。")
    return latest


def summary(e):
    return dict(
        id=e["id"],
        name=e.get("name", ""),
        duration_ms=int(e.get("duration", 0) / 1000),
        modified_local=dt.datetime.fromtimestamp(e["modifyTime"] / 1000).isoformat(
            timespec="seconds"
        ),
        managed=(folder(e["id"]) / "mcp-plan.json").is_file(),
    )


def inspect_draft(draft_id, offset, limit):
    p, e = find(draft_id)
    d = safe_json(newest(p))
    tl = d["timelineWidget"]["timeline"]
    rows = []
    for group, key in [
        ("videoTracks", "clips"),
        ("audioTracks", "audioClips"),
        ("captionTracks", "captions"),
    ]:
        for tr in tl.get(group, []):
            for c in tr.get(key, []):
                v = {
                    k: c[k]
                    for k in (
                        "inPoint",
                        "outPoint",
                        "sourcePath",
                        "trimIn",
                        "trimOut",
                        "speed",
                        "captionText",
                    )
                    if k in c
                }
                v.update(track=group, index=tr.get("index"))
                rows.append(v)
    rows.sort(key=lambda v: v.get("inPoint", 0))
    return {
        **summary(e),
        "version": d.get("draftCreatedVersion"),
        "canvas": tl["config"],
        "items": rows[offset : offset + limit],
        "total_items": len(rows),
        "transitions": [
            dict(
                name=x.get("transitionName"),
                duration_ms=x.get("transitionDur"),
                after=x.get("srcIndex"),
            )
            for tr in tl.get("videoTracks", [])
            for x in tr.get("transitions", [])
        ][:100],
    }


def get_plan(draft_id):
    p, _ = find(draft_id)
    data = p / "mcp-plan.json"
    require(data.is_file(), "此工程没有本服务保存的原始方案，可通过 inspect_draft 检查当前时间线。")
    return Plan.model_validate(safe_json(data, 16000000))


def installed():
    """BCUT stores effects in a hashed cache. Only reference verified BCUT package paths."""
    matched = {}
    for entry in entries():
        try:
            d = safe_json(newest(folder(entry["id"])))
            for track in d["timelineWidget"]["timeline"]["videoTracks"]:
                for x in track.get("transitions", []):
                    pkg = Path(x.get("packagePath", ""))
                    if not pkg.is_relative_to(RES) or pkg.name != "aurora.videotransition":
                        continue
                    if not pkg.resolve().is_relative_to(RES.resolve()) or not pkg.is_file():
                        continue
                    mid = str(x.get("materialId", ""))
                    if not mid.isdigit():
                        continue
                    matched[mid] = dict(
                        id=mid,
                        name=x["transitionName"],
                        path=pkg.as_posix(),
                        overlap=bool(x["overlap"]),
                        kind=int(x["transitionType"]),
                        category=int(x["assetInfo"].get("catID", 0)),
                    )
        except (OSError, TypeError, KeyError, ValueError):
            continue
    return list(matched.values())


def new_clip(r, src):
    m = r["media"]
    img = m["kind"] == "image"
    a = m["kind"] == "audio"
    c = deepcopy(T["audio_clip" if a else "image_clip" if img else "video_clip"])
    s = r["settings"]
    c.update(
        idString=ident(),
        uid=uid(),
        sourcePath=src,
        originalFilePath=src,
        inPoint=r["start"],
        outPoint=r["end"],
        trimIn=s.trim_in_ms,
        trimOut=r["out"],
        speed=1 if a else s.speed,
    )
    if a:
        c.update(fadeIn=s.fade_in_ms, fadeOut=s.fade_out_ms, markSet=[], materialId="")
    else:
        c.update(
            bgBlurRadius=0,
            bgColor=dict(a=0, b=0, g=0, r=0),
            bgImageId="0",
            bgImagePath="",
            bgMode=0,
            propertyFxList=[],
        )
        for k in ("in", "out", "group"):
            for suf, val in [("Duration", 0), ("ID", ""), ("PackagePath", "")]:
                c[k + "Animation" + suf] = val
        c["fxs"] = [fx for fx in c["fxs"] if fx["businessType"] in (3, 1, 8)]
    ai = c["assetInfo"]
    ai.update(
        content=Path(src).stem,
        displayName=Path(src).stem,
        itemName=Path(src).name,
        duration=m["duration_ms"],
        width=m["width"],
        height=m["height"],
        srcPath=src,
        frameRateNum=m["fps_num"],
        frameRateDen=m["fps_den"],
        customInfos={},
        catID=0,
        realMaterialId="",
    )
    for fx in c["fxs"] + c.get("audioFxs", []):
        fx["idString"] = ident()
        if fx["fxName"] == "Volume":
            fx["gainValue"] = s.gain_db
        if fx["fxName"] == "Mask Generator":
            fx["regionInfo"] = dict(
                circleDiameterX=0.5,
                circleDiameterY=0.5,
                featherWidth=0,
                inverse=False,
                maskType=0,
                mirrorWidth=0.5,
                rectCornerRadius=0,
                rectHeight=0.5,
                rectWidth=0.5,
                videoRect=dict(bottom=1, left=0, right=1, top=0),
            )
    return c


def assemble(plan, prepared, paths):
    now = dt.datetime.now()
    datestr = f"周{'一二三四五六日'[now.weekday()]} {now.month}月 {now.day} {now:%H:%M:%S %Y}"
    d = deepcopy(T["empty_draft"])
    d["draftCreatedVersion"] = VERSION
    w = d["timelineWidget"]
    w.update(combine={"combinedClips": []}, ruler={"MarkInfoCountIndex": 0})
    w["ttv"].update(aiTag=False, aiTagVoiceID="", is_set_bgm=False)
    tl = w["timeline"]
    tl.update(idString=ident(), exportAreaInPoint=-1, exportAreaOutPoint=-1, markInfoMap={})
    tl["config"].update(
        videoRes=dict(width=plan.width, height=plan.height), videoFps=dict(num=plan.fps, den=1)
    )
    track = tl["videoTracks"][0]
    track.update(idString=ident(), uid=uid(), hide=False, lock=False)
    order = [track]
    for src, m in prepared["media"].items():
        typ = {"video": 4, "image": 6, "audio": 5}[m["kind"]]
        f = deepcopy(T["browser_file_image" if typ == 6 else "browser_file"])
        f.update(
            duration=str(m["duration_ms"]),
            itemType=typ,
            width=m["width"],
            height=m["height"],
            srcPath=paths[src],
            frameRateNum=m["fps_num"],
            frameRateDen=m["fps_den"],
            importTime=datestr,
            recentlyUsedTime=datestr,
            shotIndex=-1,
            shotClipId="",
        )
        d["mainWindow"]["browserPanelFiles"].append(f)
    for i, r in enumerate(prepared["rows"]):
        track["clips"].append(new_clip(r, paths[r["media"]["path"]]))
        tr = r["transition"]
        if tr:
            transition = deepcopy(T["transition"])
            transition.update(
                idString=ident(),
                uid=uid(),
                srcIndex=i - 1,
                materialId=tr["id"],
                transitionName=tr["name"],
                transitionType=tr["kind"],
                overlap=tr["overlap"],
                transitionDur=tr["duration_ms"],
                packagePath=tr["path"],
                cover="",
            )
            transition["assetInfo"].update(
                displayName=tr["name"],
                itemName=tr["name"],
                content=tr["name"],
                catID=tr["category"],
                realMaterialId=tr["id"],
                srcPath=tr["path"],
                coverPath="",
            )
            track["transitions"].append(transition)
    captions = []
    if prepared["captions"]:
        require(FONT.is_file(), "找不到必剪的思源黑体，请核实安装目录。")
        ct = dict(
            captions=captions,
            compacted=False,
            idString=ident(),
            index=1,
            trackType=4,
            uid=uid(),
            lock=False,
            enable=True,
            hide=False,
        )
        tl["captionTracks"] = [ct]
        order.insert(0, ct)
        for v in prepared["captions"]:
            c = deepcopy(T["caption"])
            rgb = {k: int(v.color[n : n + 2], 16) / 255 for k, n in zip("rgb", (1, 3, 5))}
            c.update(
                idString=ident(),
                uid=uid(),
                captionText=v.text,
                inPoint=v.start_ms,
                outPoint=v.end_ms,
                transY=v.y,
                scaleX=v.scale,
                scaleY=v.scale,
                textColor=dict(a=1, **rgb),
                defaultFontPath=FONT.as_posix(),
                fontPackagePath=FONT.as_posix(),
            )
            c["assetInfo"].update(
                content=v.text,
                displayName=v.text,
                duration=v.end_ms - v.start_ms,
                fontSrcPath=FONT.as_posix(),
                catID=0,
            )
            captions.append(c)
    for i, r in enumerate(prepared["audio"]):
        a = new_clip(r, paths[r["media"]["path"]])
        tr = dict(
            audioClips=[a],
            audioTrackType=100,
            compacted=False,
            idString=ident(),
            index=i,
            trackType=2,
            uid=uid(),
            lock=False,
            enable=True,
        )
        tl["audioTracks"].append(tr)
        order.append(tr)
    layout = [
        dict(index=j + 1, trackHeightLevel=0, trackWidgetWaveHeightLevel=0, uid=x["uid"])
        for j, x in enumerate(order)
    ]
    w.update(
        trackList=dict(trackWidgetList=layout),
        trackListWidget=dict(trackWidgetList=deepcopy(layout)),
    )
    w["tracking"]["tracks"].update(
        video_count=len(track["clips"]),
        video_tracks=1,
        audio_tracks=len(tl["audioTracks"]),
        subtitles=";".join(c["uid"] for c in captions),
        pic_count=sum(c["mediaType"] == 1 for c in track["clips"]),
        transitions=";".join(t["materialId"] for t in track["transitions"]),
    )
    return d


def running():
    import ctypes as ct
    from ctypes.wintypes import DWORD, HANDLE

    class Entry(ct.Structure):
        _fields_ = [
            ("size", DWORD),
            ("usage", DWORD),
            ("pid", DWORD),
            ("heap", ct.c_size_t),
            ("module", DWORD),
            ("threads", DWORD),
            ("parent", DWORD),
            ("priority", ct.c_long),
            ("flags", DWORD),
            ("exe", ct.c_wchar * 260),
        ]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = HANDLE
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    if snap == HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    item = Entry()
    item.size = ct.sizeof(item)
    try:
        ok = kernel.Process32FirstW(HANDLE(snap), ct.byref(item))
        while ok:
            if item.exe.casefold() == "bcut.exe":
                return True
            ok = kernel.Process32NextW(HANDLE(snap), ct.byref(item))
        if ct.get_last_error() != 18:
            raise ct.WinError(ct.get_last_error())
        return False
    finally:
        kernel.CloseHandle(HANDLE(snap))


@contextmanager
def writer():
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "publish.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("另一任务正在新建必剪工程，请稍后重试。") from exc
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def write_new(p, raw):
    with p.open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def unique_name(title, entries):
    taken = {v["name"].casefold() for v in entries}
    result = title
    n = 2
    while result.casefold() in taken:
        result = f"{title} ({n})"
        n += 1
    return result


def create(plan, prepared, copy_media, make_cover):
    require(not running(), "请先保存并退出必剪，再新建工程。查询、校验和预览不受影响。")
    plain(ROOT)
    plain(INDEX)
    require(INDEX.is_file(), "找不到必剪本地草稿列表。")
    require(FONT.is_file() or not prepared["captions"], "找不到必剪字幕字体。")
    gid = str(uuid.uuid4()).upper()
    dst = folder(gid)
    staging = plain(ROOT / (".mcp-" + gid + ".partial"))
    pending = plain(ROOT / (".mcp-" + gid + ".tmp"))
    sources = prepared["media"]
    if copy_media:
        require(
            shutil.disk_usage(ROOT).free
            > sum(i["size_bytes"] for i in sources.values()) + 50000000,
            "复制素材的磁盘空间不足。",
        )
    staging.mkdir(exist_ok=False)
    try:
        paths = {}
        if copy_media:
            (staging / "media").mkdir()
        for n, src in enumerate(sources, 1):
            source = filepath(src)
            if copy_media:
                leaf = f"{n:03d}_{source.name}"
                target = staging / "media" / leaf
                shutil.copyfile(source, target)
                require(target.stat().st_size == sources[src]["size_bytes"], "复制素材时大小变化。")
                paths[src] = (dst / "media" / leaf).as_posix()
            else:
                paths[src] = src
        make_cover(prepared["rows"][0], staging / "cover.jpg")
        d = assemble(plan, prepared, paths)
        timepoint = dt.datetime.now()
        fname = (
            f"{timepoint:%H-%M-%S}-{timepoint.microsecond // 1000:03d}--{{{uuid.uuid4()}}}.bjson"
        )
        write_new(
            staging / fname, json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()
        )
        require(safe_json(staging / fname) == d, "草稿回读失败。")
        frozen = plan.model_dump(exclude_none=True)
        frozen.pop("srt_path", None)
        frozen["captions"] = [v.model_dump() for v in prepared["captions"]]
        for key, items in [("clips", prepared["rows"]), ("audio", prepared["audio"])]:
            for item, r in zip(frozen[key], items):
                item["path"] = paths[r["media"]["path"]]
        with writer():
            plain(INDEX)
            before = INDEX.read_bytes()
            catalog = json.loads(before)
            old = catalog["draftInfos"]
            require(
                isinstance(old, list) and not any(x["id"] == gid for x in old),
                "草稿列表异常，未保存。",
            )
            name = unique_name(plan.name, old)
            frozen["name"] = name
            Plan.model_validate(frozen)
            write_new(
                staging / "mcp-plan.json", json.dumps(frozen, ensure_ascii=False, indent=2).encode()
            )
            e = dict(
                id=gid,
                name=name,
                cloud_draft_id="",
                cloud_draft_version="",
                video_slice_id="",
                storyLineId="",
                duration=prepared["duration_ms"] * 1000,
                modifyTime=time.time_ns() // 1000000,
            )
            new = {**catalog, "draftInfos": old + [e]}
            raw = (
                json.dumps(new, ensure_ascii=False, indent=4).replace("\n", "\r\n") + "\r\n"
            ).encode()
            require(json.loads(raw) == new, "索引校验未通过。")
            write_new(pending, raw)
            require(pending.read_bytes() == raw, "索引写入未通过校验。")
            require(not running(), "必剪正在运行，已取消登记。请退出后重试。")
            backups = STATE / "backups"
            backups.mkdir(exist_ok=True)
            backup = backups / (f"{timepoint:%Y%m%d-%H%M%S}-" + gid + ".json")
            write_new(backup, before)
            require(
                backup.read_bytes() == before and INDEX.read_bytes() == before,
                "列表已变动，已取消登记。",
            )
            # Windows os.rename refuses to replace an existing destination.
            os.rename(staging, dst)
            require(
                all(Path(s).is_file() for s in paths.values()), "素材在写入时发生变化，未登记工程。"
            )
            require(
                not running() and INDEX.read_bytes() == before,
                "检测到软件启动或外部写入，保留未登记的独立新目录。",
            )
            os.replace(pending, INDEX)
            require(
                safe_json(INDEX) == new and safe_json(dst / fname) == d,
                "登记后校验异常，保留原始备份，请检查列表，勿重复提交。",
            )
            return dict(
                **summary(e),
                folder=str(dst),
                index_backup=str(backup),
                copied_media=copy_media,
                clips=len(prepared["rows"]),
                captions=len(prepared["captions"]),
                audio_tracks=len(prepared["audio"]),
                warnings=prepared["warnings"],
                next_step="必剪首页 → 草稿箱，双击新草稿。",
            )
    finally:
        if pending.exists() and plain(pending).parent == ROOT:
            pending.unlink()
        if (
            staging.is_dir()
            and plain(staging).parent == ROOT
            and staging.name == ".mcp-" + gid + ".partial"
        ):
            shutil.rmtree(staging)


def extract_plan(draft_id):
    """Recover the editable subset of a locally saved single-track montage."""
    p, entry = find(draft_id)
    d = safe_json(newest(p))
    t = d["timelineWidget"]["timeline"]
    cfg = t["config"]
    fps = cfg["videoFps"]
    resolution = cfg["videoRes"]
    tracks = [v for v in t["videoTracks"] if v.get("clips")]
    require(
        len(tracks) == 1 and not tracks[0].get("hide"),
        "仅支持一条可见主视频轨。多轨合成请用 inspect_draft 检查。",
    )
    require(
        not any(
            t.get(key)
            for key in ["adjustTracks", "filterTracks", "stickerTracks", "timelineVideoFxTracks"]
        ),
        "工程有额外特效或贴纸轨，不能完整还原。请使用 inspect_draft。",
    )
    values = {
        "name": entry["name"][:75] + " · 新版",
        "width": resolution["width"],
        "height": resolution["height"],
        "fps": round(fps["num"] / fps["den"]),
        "clips": [],
        "captions": [],
        "audio": [],
    }
    tr = tracks[0]
    trans = {x["srcIndex"] + 1: x for x in tr.get("transitions", [])}
    require(all(0 < i < len(tr["clips"]) for i in trans), "转场位置不适合转换。")

    def volume(effects):
        return next((a.get("gainValue", 0) for a in effects if a.get("fxName") == "Volume"), 0)

    cursor = 0
    for i, c in enumerate(tr["clips"]):
        require(
            abs(c["inPoint"] - cursor) <= 1
            and not c.get("isReversed")
            and c.get("sourcePath")
            and not c.get("curveString"),
            "主轨存在间隙、倒放、曲线变速或空素材，暂不支持提取。",
        )
        item = dict(path=c["sourcePath"])
        if c.get("mediaType") == 1 or c["assetInfo"]["type"] == 3:
            item.update(image_ms=c["outPoint"] - c["inPoint"])
        else:
            require(c["assetInfo"]["type"] == 1 and c.get("speed", 1) > 0, "包含非常规视频。")
            require(
                abs(
                    (c["trimOut"] - c["trimIn"]) / c.get("speed", 1)
                    - (c["outPoint"] - c["inPoint"])
                )
                <= 2,
                "裁切时间与片段在时间轴上的时长不符。",
            )
            item.update(
                trim_in_ms=c["trimIn"],
                trim_out_ms=c["trimOut"],
                speed=c.get("speed", 1),
                gain_db=-120 if tr.get("mute") or c.get("mute") else volume(c.get("audioFxs", [])),
            )
        if i in trans:
            item.update(transition=trans[i]["materialId"], transition_ms=trans[i]["transitionDur"])
        values["clips"].append(item)
        cursor = c["outPoint"]
    for ct in t.get("captionTracks", []):
        if ct.get("hide") or not ct.get("enable", True):
            continue
        for cap in ct.get("captions", []):
            color = cap.get("textColor", {})
            codes = "".join(f"{max(0, min(255, round(color.get(k, 1) * 255))):02X}" for k in "rgb")
            values["captions"].append(
                dict(
                    text=cap["captionText"],
                    start_ms=cap["inPoint"],
                    end_ms=cap["outPoint"],
                    y=cap.get("transY", -0.73),
                    scale=cap.get("scaleX", 0.56),
                    color="#" + codes,
                )
            )
    for at in t.get("audioTracks", []):
        if not at.get("enable", True):
            continue
        for a in at.get("audioClips", []):
            require(
                a.get("speed", 1) == 1 and a["outPoint"] <= cursor,
                "音频超出画面长度或独立音轨已变速。",
            )
            values["audio"].append(
                dict(
                    path=a["sourcePath"],
                    start_ms=a["inPoint"],
                    trim_in_ms=a["trimIn"],
                    trim_out_ms=a["trimOut"],
                    gain_db=volume(a.get("fxs", [])),
                    fade_in_ms=a.get("fadeIn", 0),
                    fade_out_ms=a.get("fadeOut", 0),
                )
            )
    return Plan.model_validate(values)
