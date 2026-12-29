import asyncio
import json
import os
import subprocess
import tempfile

import sys
import wave
from pathlib import Path

import av
import imageio_ffmpeg
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

work = Path(__file__).resolve().parent
script = (Path(sys.argv[1]) if len(sys.argv) > 1 else work.parent / "src/server.py").resolve()
sandbox = tempfile.TemporaryDirectory(prefix="test-", dir=work)
root = Path(sandbox.name).resolve()
(root / "isolated-test").touch()
cat = root / "drafts" / "draftInfo.json"
cat.parent.mkdir()
cat.write_bytes(b'{"draftInfos":[],"custom":true}')
lab = root / "中文路径 + 空格"
lab.mkdir()

# Only synthetic video, generated locally. Never use a personal draft as a fixture.
ffmpeg = next((Path(imageio_ffmpeg.__file__).parent / "binaries").glob("ffmpeg*.exe"))


def generate(*args):
    subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-n", *args],
                   check=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)


for i, color in enumerate(("skyblue", "coral", "teal")):
    generate("-f", "lavfi", "-i", f"color=c={color}:s=640x360:r=30:d=3",
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=3",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(lab / f"{i}.mp4"))
generate("-i", str(lab / "0.mp4"), "-frames:v", "1", str(lab / "日出.jpg"))
(lab / "字幕.srt").write_text(
    "1\n00:00:00,100 --> 00:00:01,200\n试着剪一刀\n\n2\n00:00:02,200 --> 00:00:03,800\n去看海吧\n",
    encoding="utf-8",
)
with wave.open(str(lab / "silent.wav"), "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(48000)
    w.writeframes(bytes(48000 * 4 * 2))

args = ["-I", "-X", "utf8", "-B", str(script), "--test-root", str(root)]
test_env = {key: os.environ[key] for key in ("BCUT_HOME", "ProgramFiles") if key in os.environ}


async def main():
    async with stdio_client(StdioServerParameters(command=sys.executable, args=args, env=test_env)) as (
        read,
        write,
    ):
        async with ClientSession(read, write) as c:
            await c.initialize()
            names = [t.name for t in (await c.list_tools()).tools]
            print("tools", len(names), names, flush=True)
            assert len(names) == 10

            async def call(name, kwargs=None, fail=False):
                r = await c.call_tool(name, kwargs or {})
                if r.isError != fail:
                    raise RuntimeError(name + " " + str(r.content)[:900])
                if fail:
                    print("correctly rejected:", name, str(r.content[0].text)[:140])
                    return
                return r.structuredContent or json.loads(r.content[0].text)

            st = await call("status")
            assert Path(st["root"]) == cat.parent and st["drafts"] == 0
            assert (await call("list_transitions"))["transitions"] == []
            samples = sorted(lab.glob("*.mp4"))
            assert (
                len((await call("probe_media", dict(paths=[str(p) for p in samples])))["media"])
                == 3
            )
            base = dict(
                name="山海一日",
                clips=[dict(path=str(p)) for p in samples],
                captions=[
                    dict(start_ms=3000 * i + 200, end_ms=3000 * i + 2700, text=v)
                    for i, v in enumerate(["日出，帆船启航", "午后，飞越山谷", "入夜，灯塔亮了"])
                ],
            )
            plan = dict(
                name="山海一日",
                width=1080,
                height=1920,
                clips=[
                    dict(path=str(lab / "日出.jpg"), image_ms=1300),
                    dict(
                        path=str(samples[1]),
                        trim_in_ms=100,
                        trim_out_ms=2900,
                        speed=2.0,
                        gain_db=-9,
                    ),
                    dict(path=str(samples[2]), trim_in_ms=400),
                ],
                audio=[
                    dict(
                        path=str(lab / "silent.wav"), fade_in_ms=100, fade_out_ms=200, start_ms=500
                    )
                ],
                srt_path=str(lab / "字幕.srt"),
            )
            for bad in [
                dict(clips=[{"path": "https://example.org/test.mp4"}]),
                dict(clips=[{"path": str(samples[0]), "trim_out_ms": 9000}]),
                dict(captions=[dict(text="x", start_ms=0, end_ms=99999)]),
                dict(clips=[{"path": str(samples[0]), "transition": "missing"}]),
            ]:
                await call("create_draft", dict(plan={**base, **bad}), True)
            assert not json.loads(cat.read_bytes())["draftInfos"]
            await call("inspect_draft", dict(draft_id="../../abc"), True)
            print("validate", await call("validate_plan", dict(plan=plan)))
            original = cat.read_bytes()
            a = await call("create_draft", dict(plan=base))
            print("First draft created", flush=True)
            assert Path(a["index_backup"]).read_bytes() == original
            first = next(Path(a["folder"]).glob("*.bjson"))
            first_bytes = first.read_bytes()
            b = await call("create_draft", dict(plan=plan, copy_media=True))
            assert (
                b["name"] == "山海一日 (2)"
                and b["id"] != a["id"]
                and first.read_bytes() == first_bytes
            )
            assert json.loads(cat.read_bytes())["custom"]
            assert (await call("list_drafts"))["total"] == 2
            for d in (a, b):
                info = await call("inspect_draft", dict(draft_id=d["id"]))
                print("draft", info["name"], info["duration_ms"], info["total_items"])
                assert info["total_items"] == 6
                pp = (await call("get_plan", dict(draft_id=d["id"])))["plan"]
                again = (await call("extract_plan", dict(draft_id=d["id"])))["plan"]
                assert (await call("validate_plan", dict(plan=again)))["duration_ms"] == d[
                    "duration_ms"
                ]
                if d == b:
                    assert (
                        Path(pp["clips"][0]["path"]).parent == Path(b["folder"]) / "media"
                        and len(pp["captions"]) == 2
                    )
                preview = await call("render_preview", dict(draft_id=d["id"]))
                with av.open(preview["file"]) as v:
                    fps = v.streams.video[0].average_rate
                    frames = sum(1 for _ in v.decode(video=0))
                    print("preview decoded", frames, fps, flush=True)
                    assert (
                        abs(frames * 1000 / float(fps) - d["duration_ms"]) < 60
                        and len(v.streams.audio) == 1
                    )
            print("Tests passed.")


try:
    asyncio.run(main())
finally:
    sandbox.cleanup()
