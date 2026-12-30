"""Real files through the real programs, in the box as it runs on the NAS.

Needs Docker and the image (deploy.sh builds it); skipped without them."""
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
KIND = {**{e: "pictures" for e in "jpg heic png gif".split()}, **{e: "video" for e in "mov mp4 avi".split()}, **{e: "office" for e in "docx txt csv".split()}, "pdf": "pdf"}


def docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kw)


@pytest.fixture(scope="module")
def box(tmp_path_factory):
    image = shutil.which("docker") and docker("images", "-q", "attic-tools").stdout.split()  # whichever version
    if not image:
        pytest.skip("the tools image isn't here")
    work, name = tmp_path_factory.mktemp("work"), f"attic-test-{uuid.uuid4().hex[:8]}"
    (work / "files").mkdir()
    for d in (work, *work.parents[:2]):
        d.chmod(0o755)
    os.chown(work / "files", 1234, 1234)
    (work / "jobs").mkdir()
    os.chown(work / "jobs", 1234, 1234)
    code = ["-v", f"{TOOLS}/do.py:/tools/do.py:ro", "-v", f"{TOOLS}/worker.py:/tools/worker.py:ro"]
    made = docker("run", "--rm", "--user", "1234:1234", "-e", "HOME=/tmp", "-v", f"{work}/files:/f", "-v", f"{Path(__file__).with_name('samples.py')}:/s.py:ro", image[0], "/tools/venv/bin/python", "/s.py", "/f")
    assert made.returncode == 0, made.stderr
    up = subprocess.run([str(TOOLS / "run.sh"), image[0], str(work), *code], env={**os.environ, "BOX_NAME": name, "BOX_USER": "1234:1234"}, capture_output=True, text=True)
    assert up.returncode == 0, up.stderr

    for _ in range(300):
        if (work / "jobs/alive.json").exists():
            break
        time.sleep(.1)

    class Box:
        folder = work

        def begin(self, do, *files, lane="slow", **opt):
            jid = uuid.uuid4().hex[:8]
            new, to = work / "jobs" / f".{jid}", work / "jobs" / lane / jid
            to.parent.mkdir(exist_ok=True)
            os.chown(to.parent, 1234, 1234)
            new.mkdir()
            (new / "job.json").write_text(json.dumps({"do": do, "opt": opt, "files": [{"id": f, "name": f, "end": f.rpartition(".")[2], "kind": KIND[f.rpartition(".")[2]]} for f in files]}))
            os.chown(new, 1234, 1234)
            new.rename(to)
            return to

        def end(self, at, wait=100):
            for _ in range(wait * 10):
                if (at / "end.json").exists():
                    return json.loads((at / "end.json").read_text())
                time.sleep(.1)
            raise AssertionError(docker("logs", name).stdout + docker("logs", name).stderr)

        def __call__(self, do, *files, **opt):
            at = self.begin(do, *files, **opt)
            got = self.end(at)
            assert got["ok"], (got, docker("logs", name).stderr[-3000:])
            return got, [at / "out" / o["file"] for o in got.get("out", [])]

        def no(self, do, *files, **opt):
            got = self.end(self.begin(do, *files, **opt))
            assert not got["ok"] and not got.get("stopped"), got
            return got["problem"]

        def ask(self, *cmd):
            r = docker("exec", "-w", "/jobs", name, *map(str, cmd))
            assert r.returncode == 0, r.stderr
            return r.stdout

        def size(self, f):
            return (work / "files" / f).stat().st_size

        def inside(self, p):
            return "/jobs/" + str(Path(p).relative_to(work / "jobs"))

        def picture(self, p, what):
            return self.ask("/tools/venv/bin/python", "-c", f"import pillow_heif; pillow_heif.register_heif_opener(); from PIL import Image; im = Image.open('{self.inside(p)}'); print({what})").strip()

        def text(self, p):
            return self.ask("pdftotext", self.inside(p), "-")

        def give(self, p, name_):
            """A result, as something to work on."""
            shutil.copy(str(p), str(work / "files" / name_))
    yield Box()
    docker("rm", "-f", name)


def test_the_box_is_shut(box):
    alive = json.loads((box.folder / "jobs/alive.json").read_text())
    assert time.time() - alive["at"] < 30
    assert "1234" in box.ask("id", "-u")
    for bad in ("echo x > /files/new", "echo x > /tools/do.py", "echo x > /etc/new", "getent hosts example.com", "test $(ls /sys/class/net | wc -l) -gt 1"):
        with pytest.raises(AssertionError):
            box.ask("sh", "-c", bad)


def test_looking(box):
    look = lambda f: box("look", f, lane="quick")  # noqa: E731
    assert look("phone.jpg")[0]["info"] == {"w": 1200, "h": 1600}
    v = look("big.mov")[0]["info"]
    assert v["w"] == 1920 and abs(v["seconds"] - 6) < .1 and v["levels"]["little"] > v["levels"]["medium"] > v["levels"]["lot"]
    at = box.begin("look", "scan.pdf", lane="quick")
    assert box.end(at)["info"] == {"pages": 3, "text": False, "limits": False} and (at / "out/p3.jpg").exists()
    assert "no video" in box.no("look", "song.mp4")


def test_pictures_smaller(box):
    sizes = []
    for much in (0, 50, 100):
        got, (small,) = box("smaller", "wide.jpg", much=much)
        sizes.append(small.stat().st_size)
        assert box("try", "wide.jpg", much=much, lane="quick")[0]["info"]["size"] == sizes[-1], "what was shown is what you get"
    assert box.size("wide.jpg") > sizes[0] > sizes[1] > sizes[2]
    got, outs = box("smaller", "phone.jpg", "iphone.heic", "glass.png", much=50)
    assert [o["name"] for o in got["out"]] == ["phone.jpg", "iphone.heic", "glass.png"]
    # Upright, red on top, and the date it was taken still there.
    assert box.picture(outs[0], "im.size[0] < im.size[1], im.convert('RGB').getpixel((20, 20))[0] > 200, im.convert('RGB').getpixel((20, 20))[1] < 60, im.getexif().get(0x0132), im.getexif().get(0x0112)") == "True True True 2021:06:01 10:00:00 None"
    assert box.picture(outs[1], "im.format") == "HEIF"
    assert box.picture(outs[2], "im.convert('RGBA').getchannel('A').getextrema()[0] < 20") == "True"
    box.give(outs[0], "small.jpg")
    assert "already" in box.no("smaller", "small.jpg", much=0)
    assert "moves" in box.no("smaller", "moving.gif", much=50)
    assert "damaged" in box.no("smaller", "broken.jpg", much=50)


def test_pictures_and_pdf_tried_first(box):
    """The size shown before you say yes is the size you get."""
    tried = {lv: box("try", "scan.pdf", lane="quick", level=lv)[0]["info"]["size"] for lv in ("little", "medium", "lot")}
    assert tried["lot"] < tried["little"] and tried["lot"] < box.size("scan.pdf")
    _, (small,) = box("smaller", "scan.pdf", level="lot")
    assert abs(small.stat().st_size - tried["lot"]) < 2000
    # One setting for a mix of kinds: the three choices work on pictures too.
    sizes = [box("smaller", "wide.jpg", level=lv)[1][0].stat().st_size for lv in ("little", "medium", "lot")]
    assert sizes == sorted(sizes, reverse=True) and sizes[2] < sizes[0]


def test_picture_kinds(box):
    for to in ("jpg", "png", "webp", "heic"):
        got, (p,) = box("convert", "iphone.heic" if to != "heic" else "wide.jpg", to=to)
        assert box.picture(p, "im.format") == {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "heic": "HEIF"}[to]
    assert box.picture(box("convert", "glass.png", to="jpg")[1][0], "im.mode, im.getpixel((400, 2))") != ""
    got, (p,) = box("convert", "phone.jpg", to="pdf")
    assert "595.276 x 841.89" in box.ask("pdfinfo", box.inside(p))


def test_video_smaller(box):
    said = box("look", "big.mov", lane="quick")[0]["info"]["levels"]
    for level, short in (("medium", 1080), ("lot", 720)):
        got, (p,) = box("smaller", "big.mov", level=level)
        assert got["out"][0]["name"] == "big.mp4" and abs(p.stat().st_size / said[level] - 1) < .35, (p.stat().st_size, said)
        info = json.loads(box.ask("ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format", box.inside(p)))
        assert info["streams"][0]["height"] == short and {s["codec_type"] for s in info["streams"]} == {"video", "audio"} and abs(float(info["format"]["duration"]) - 6) < .2


def test_upright_bright_and_old_video(box):
    got, (p,) = box("smaller", "upright.mp4", level="lot")
    assert box.ask("ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of", "csv=p=0", box.inside(p)).strip() == "720,1280"
    got, (p,) = box("smaller", "bright.mp4", level="medium")
    assert "bt709" in box.ask("ffprobe", "-v", "error", "-show_streams", box.inside(p))
    got, (p,) = box("convert", "old.avi", to="mp4")
    assert "h264" in box.ask("ffprobe", "-v", "error", "-show_streams", box.inside(p))
    got, (p,) = box("convert", "bright.mp4", to="mp4")
    assert "bt2020" in box.ask("ffprobe", "-v", "error", "-show_streams", box.inside(p)), "only re-wrapped"


def test_documents(box):
    got, (p,) = box("convert", "letter.docx", to="pdf")
    assert got["out"][0]["name"] == "letter.pdf" and "Paragraph 59" in box.text(p) and "café" in box.text(p)
    box.give(p, "letter.pdf")
    assert "Café £5" in box.text(box("convert", "notes.txt", to="pdf")[1][0])
    assert "Tea" in box.text(box("convert", "table.csv", to="pdf")[1][0])
    got, (p,) = box("convert", "letter.pdf", to="docx")
    words = box.ask("/tools/venv/bin/python", "-c", f"import docx; print(' '.join(p.text for p in docx.Document('{box.inside(p)}').paragraphs))")
    assert "Paragraph 59" in words and "café" in words
    got, (p,) = box("convert", "letter.pdf", to="jpg")
    assert got["out"][0]["name"] == "letter pages.zip" and "letter 2.jpg" in box.ask("python3", "-m", "zipfile", "-l", box.inside(p))


def test_pdf_pages(box):
    scan = "scan.pdf"
    got, (a, b) = box("pages", scan, "phone.jpg", new=[{"name": "One.pdf", "pages": [[0, 3, 0], [1, None, 0], [0, 1, 90]]}, {"name": "Two.pdf", "pages": [[0, None, 0]]}])
    info = box.ask("pdfinfo", "-l", 9, box.inside(a))
    assert info.count("rot:") == 3 and [line.split()[-1] for line in info.splitlines() if "rot:" in line] == ["0", "0", "90"]
    assert "Pages:           3" in box.ask("pdfinfo", box.inside(b)) and [o["name"] for o in got["out"]] == ["One.pdf", "Two.pdf"]


def test_locking(box):
    word = "-- pässword; $(x) 'q'"
    got, (p,) = box("lock", "scan.pdf", password=word)
    box.give(p, "locked.pdf")
    assert box("look", "locked.pdf", lane="quick")[0]["info"] == {"locked": True}
    assert "isn’t the password" in box.no("unlock", "locked.pdf", password="wrong")
    got, (p,) = box("unlock", "locked.pdf", password=word)
    assert "Encrypted:       no" in box.ask("pdfinfo", box.inside(p))


def test_scans(box):
    for f, words in (("scan.pdf", "Page number 3"), ("scan.jpg", "garden fence")):
        got, (p,) = box("scan", f)
        assert words in box.text(p)
    box.give(box("scan", "scan.pdf")[1][0], "found.pdf")
    # A scan turned into Word has its words, whether they'd been read before or not.
    for f in ("found.pdf", "scan.pdf"):
        p, = box("convert", f, to="docx")[1]
        assert "garden fence" in box.ask("/tools/venv/bin/python", "-c", f"import docx; print(' '.join(p.text for p in docx.Document('{box.inside(p)}').paragraphs))")
    box("smaller", "scan.pdf", level="lot")


def test_stopping(box):
    at = box.begin("smaller", "big.mov", level="little")
    for _ in range(100):
        if (at / "now.json").exists():
            break
        time.sleep(.05)
    (at / "stop").write_text("")
    t = time.time()
    assert box.end(at) == {"ok": False, "stopped": True} and time.time() - t < 3 and not (at / "out").exists()


def test_built_from_files_only_their_owner_can_read(tmp_path):
    """On the NAS the code is private to its owner, and the copies in the image were too:
    "can't open file '/tools/worker.py': Permission denied", over and over."""
    image = shutil.which("docker") and docker("images", "--format", "{{.Repository}}:{{.Tag}}", "attic-tools").stdout.split()
    if not image:
        pytest.skip("the tools image isn't here")
    steps = (TOOLS / "Dockerfile").read_text()
    # The slow steps are in the image already: only what follows them, from private files.
    (tmp_path / "Dockerfile").write_text(f"FROM {image[0]}\n" + steps[steps.index("COPY worker.py"):])
    for f in ("worker.py", "do.py"):
        shutil.copy(str(TOOLS / f), str(tmp_path / f))
        (tmp_path / f).chmod(0o600)
    name = f"attic-test-{uuid.uuid4().hex[:8]}"
    made = docker("build", "-q", "-t", name, str(tmp_path))
    assert made.returncode == 0, made.stderr
    try:
        r = docker("run", "--rm", "--user", "1234:1234", "--tmpfs", "/tmp", name, "/tools/venv/bin/python", "-c",
                   "import sys; sys.path.insert(0, '/tools'); open('/tools/worker.py').read(); import do")
        assert r.returncode == 0, r.stderr
    finally:
        docker("rmi", name)
