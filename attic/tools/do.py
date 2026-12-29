"""What each tool does to a file. Everything here runs inside the box (worker.py)."""
import json
import re
import subprocess
import sys
from pathlib import Path

CHIP = None          # the video chip's device, once it has shown that it works
DEVICE = "/dev/dri/renderD128"
PICTURES = "jpg jpeg png webp heic heif bmp tif tiff gif".split()
MAX_PAGES = 200      # with a picture of each


class Stopped(Exception):
    pass


class Sorry(Exception):
    """Something to tell the person."""


class Broke(Exception):
    """A program gave up: its code, and what it said."""


def made(path, name, **more):
    return {"file": Path(path).name, "name": name, **more}


def num(x, d=0.0):
    try:
        a, _, b = str(x).partition("/")
        return float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return d


# ── pictures ──
def _pil():
    from PIL import Image, ImageOps
    import pillow_heif
    pillow_heif.register_heif_opener()
    Image.MAX_IMAGE_PIXELS = 260_000_000  # phones take 200 megapixels
    return Image, ImageOps


def open_picture(path):
    """The right way up, and with what the camera wrote about it (less the turning)."""
    Image, ImageOps = _pil()
    im = Image.open(str(path))
    if getattr(im, "n_frames", 1) > 1 and im.format in ("GIF", "WEBP", "PNG"):
        raise Sorry("That picture moves, and Attic can’t change those.")
    im.load()
    im = ImageOps.exif_transpose(im)
    return im


def clear(im):
    """Whether any of it can be seen through."""
    if im.mode == "P":
        im = im.convert("RGBA")
    return im.mode in ("RGBA", "LA", "PA") and im.getchannel("A").getextrema()[0] < 255


def flat(im):
    Image, _ = _pil()
    if im.mode in ("RGBA", "LA", "PA", "P"):
        im = im.convert("RGBA")
        back = Image.new("RGB", im.size, "white")
        back.paste(im, mask=im.getchannel("A"))
        return back
    if im.mode.startswith("I"):  # 16 bits of grey
        im = im.point(lambda v: v / 256).convert("L") if im.getextrema()[1] > 255 else im.convert("L")
    return im if im.mode in ("RGB", "L") else im.convert("RGB")


def save_picture(im, path, end, quality):
    keep = {k: im.info[k] for k in ("icc_profile",) if im.info.get(k) and im.mode in ("RGB", "RGBA", "P")}
    exif = im.getexif()
    if len(exif):
        keep["exif"] = exif.tobytes()
    if end == "jpg":
        flat(im).save(str(path), "JPEG", quality=quality, optimize=True, progressive=True, **keep)
    elif end == "png":
        im.save(str(path), "PNG", optimize=True, **keep)
    elif end == "webp":
        (im if im.mode in ("RGB", "RGBA") else im.convert("RGBA" if clear(im) else "RGB")).save(str(path), "WEBP", quality=quality, **keep)
    elif end == "heic":
        (im if im.mode in ("RGB", "RGBA") else im.convert("RGB")).save(str(path), "HEIF", quality=quality, **keep)
    else:
        raise Sorry("Attic can’t make that kind of picture.")


def view(im, path, side=1200):
    im = flat(im).copy()
    im.thumbnail((side, side))
    im.save(str(path), "JPEG", quality=88)


def small_picture(at, end, much, to):
    """`much` is 0 (best) to 100 (smallest): lower quality first, then fewer dots too."""
    im = open_picture(at)
    much = max(0, min(100, much))
    quality, share = round(90 - much * .5), 1 - max(0, much - 40) / 60 * .55
    new = {"jpeg": "jpg", "heif": "heic", "jpg": "jpg", "heic": "heic", "webp": "webp"}.get(end) or ("png" if clear(im) else "jpg")
    info, exif = im.info, im.getexif()
    if share < 1 and max(im.size) > 1000:
        side = max(1000, max(im.size) * share)
        small = im.convert("RGBA") if im.mode in ("P", "PA") else im
        small.thumbnail((side, side))
        im = small
        im.info = info
        if len(exif):
            im.getexif().update(exif)
    if new == "png":
        im = im.convert("RGBA").quantize(max(16, 256 - much * 2))
    save_picture(im, to, new, quality)
    return new


# ── looking ──
def do_look(job):
    f = job.files[0]
    k = f["kind"]
    if k == "pdf":
        return {"info": look_pdf(job, f["at"])}
    if k == "pictures":
        im = open_picture(f["at"])
        view(im, job.out / "view.jpg")
        return {"info": {"w": im.width, "h": im.height}}
    if k == "video":
        return {"info": look_video(job, f["at"])}
    return {"info": {}}


def pages(job, at):
    return int(re.findall(r"^\d+$", job.run("qpdf", "--show-npages", at, ok=(0, 3)), re.M)[-1])


def look_pdf(job, at):
    job.run("qpdf", "--requires-password", at, ok=(0, 2, 3))
    if job.code == 0:
        return {"locked": True}
    kept = job.code == 3  # opens without a password, but doesn't allow everything
    n = pages(job, at)
    text = job.run("pdftotext", "-l", 5, at, "-")
    job.run("pdftoppm", "-jpeg", "-scale-to", 400, "-l", MAX_PAGES, at, job.out / "p")
    for p in job.out.glob("p-*.jpg"):
        p.rename(job.out / f"p{int(p.stem[2:])}.jpg")
    return {"pages": n, "text": len(re.sub(r"\W", "", text)) > 20, "limits": kept}


# ── video ──
MUCH = {"little": 20, "medium": 50, "lot": 80}  # the same three, for pictures
LEVELS = {"little": (.65, 8000, None), "medium": (.33, 4000, None), "lot": (.15, 1800, 720)}  # share of now, most kbit/s at 1080p30, height


def probe(job, at):
    got = json.loads(job.run("ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", at) or "{}")
    v = next((s for s in got.get("streams", []) if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in got.get("streams", []) if s["codec_type"] == "audio"), None)
    length = num(got.get("format", {}).get("duration"))
    if not v or not length:
        raise Sorry("There’s no video in that file.")
    sound = min(num(a.get("bit_rate"), 128000) or 128000, 320000) / 1000 if a else 0
    whole = num(got["format"].get("bit_rate")) / 1000 or Path(at).stat().st_size * 8 / length / 1000
    return {"w": v["width"], "h": v["height"], "fps": min(num(v.get("avg_frame_rate"), 30) or 30, 120), "codec": v["codec_name"], "seconds": length,
            "rate": num(v.get("bit_rate")) / 1000 or max(whole - sound, 1), "sound": sound, "acodec": a and a["codec_name"],
            "deep": "10" in v.get("pix_fmt", ""), "hdr": v.get("color_transfer") in ("smpte2084", "arib-std-b67"), "index": v["index"]}


def plan(v, level):
    """(kbit/s for the picture, for the sound, its new short side) or None if it's hardly worth it."""
    share, most, side = LEVELS[level]
    short = min(v["w"], v["h"])
    side = side if side and short > side else None
    dots = v["w"] * v["h"] * ((side / short) ** 2 if side else 1)
    rate = min(v["rate"] * share, most * (dots * v["fps"] / (1920 * 1080 * 30)) ** .75)
    sound = min(v["sound"], 128)
    return None if rate + sound > (v["rate"] + v["sound"]) * .85 else (max(rate, 100), sound, side)


def look_video(job, at):
    v = probe(job, at)
    v["levels"] = {k: round((p[0] + p[1]) * 1000 / 8 * v["seconds"] * 1.01) if p else None for k, p in ((k, plan(v, k)) for k in LEVELS)}
    return v


def chip(tmp):
    """Whether the NAS's video chip can really do it: tried, not assumed."""
    if not Path(DEVICE).exists():
        return None
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-vaapi_device", DEVICE, "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=1", "-vf", "format=nv12,hwupload",
                            "-c:v", "hevc_vaapi", "-b:v", "2M", "-y", str(Path(tmp) / "try.mp4")], capture_output=True, text=True, timeout=60)
        if r.returncode:
            print("Video chip:", r.stderr[-500:], file=sys.stderr)
        return None if r.returncode else DEVICE
    except (OSError, subprocess.TimeoutExpired):
        return None


def ways(v, rate, side):
    """What to try, quickest first: all on the chip, half on it, and none."""
    b = ["-b:v", f"{rate:.0f}k", "-maxrate", f"{rate * 1.6:.0f}k", "-bufsize", f"{rate * 3:.0f}k"]
    wide = v["w"] >= v["h"]
    out = []
    if CHIP:
        fmt = "p010" if v["deep"] else "nv12"
        prof = ["-profile:v", "main10" if v["deep"] else "main", "-tag:v", "hvc1"]
        size = f"w={'-2' if wide else side}:h={side if wide else '-2'}:" if side else ""
        out.append((["-hwaccel", "vaapi", "-hwaccel_device", CHIP, "-hwaccel_output_format", "vaapi"], ["-vf", f"scale_vaapi={size}format={fmt}", "-c:v", "hevc_vaapi", *prof, *b]))
        out.append((["-vaapi_device", CHIP], ["-vf", (f"{scale(side)}," if side else "") + f"format={fmt},hwupload", "-c:v", "hevc_vaapi", *prof, *b]))
    # H.264 is what the processor can manage. It has no room for bright HDR colours, so those are brought down.
    tone = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv," if v["hdr"] else ""
    out.append(([], ["-vf", tone + (f"{scale(side)}," if side else "") + "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", *b]))
    return out


def scale(side):
    return f"scale='if(gte(iw,ih),-2,{side})':'if(gte(iw,ih),{side},-2)'"


def film(job, at, to, v, before, after):
    """Runs ffmpeg, and makes sure the end is there too."""
    def line(x):
        if x.startswith("out_time_us="):
            job.say(min(num(x[12:]) / 1e6 / v["seconds"], .99))
    sound = ["-c:a", "copy"] if v["acodec"] == "aac" and v["sound"] <= 200 else ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    job.run("ffmpeg", "-v", "error", "-nostats", "-progress", "pipe:1", *before, "-i", at, "-map", f"0:{v['index']}", "-map", "0:a:0?", "-map_metadata", "0", *after, *sound,
            "-movflags", "+faststart", "-max_muxing_queue_size", "4000", "-y", to, line=line)
    got = probe(job, to)
    if abs(got["seconds"] - v["seconds"]) > max(1.5, v["seconds"] * .01):
        raise Broke(0, f"{got['seconds']} seconds came out of {v['seconds']}")


def encode(job, f, to, p, v):
    ways_ = ways(v, p[0], p[2])
    for n, (before, after) in enumerate(ways_):
        try:
            return film(job, f["at"], to, v, before, after)
        except Broke as e:
            if n == len(ways_) - 1:
                raise
            print(f"Way {n + 1} didn’t work: {e.args[1][-400:]}", file=sys.stderr)


# ── the tools ──
def do_try(job):
    """One picture or PDF at one size, to see what it comes to."""
    f, to = job.files[0], job.out / "small"
    if f["kind"] == "pdf":
        try:
            small_pdf(job, f, to, job.opt["level"], "timeout", 45)
        except Broke:
            return {"info": {"size": None}}
        return {"info": {"size": to.stat().st_size}}
    small_picture(f["at"], f["end"], int(job.opt["much"]), to)
    view(open_picture(to), job.out / "view.jpg")
    return {"info": {"size": to.stat().st_size}}


GS = {"little": "/printer", "medium": "/ebook", "lot": "/screen"}


def small_pdf(job, f, to, level, *before):
    total = pages(job, f["at"])
    job.run(*before, "gs", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.6", f"-dPDFSETTINGS={GS[level]}", "-dNOPAUSE", "-dBATCH", "-dAutoRotatePages=/None", f"-sOutputFile={to}", f["at"],
            line=lambda x: job.say(min(num(x[5:]) / total, .99) if re.fullmatch(r"Page \d+", x) else None))
    if pages(job, to) != total:
        raise Broke(0, "pages went missing")


def do_smaller(job):
    out, left = [], []
    for n, f in enumerate(job.files):
        to, k = job.out / str(n), f["kind"]
        if k == "pictures":
            end = small_picture(f["at"], f["end"], int(job.opt["much"]) if "much" in job.opt else MUCH[job.opt["level"]], to)
            name = f["name"] if end == f["end"] or (end, f["end"]) in (("jpg", "jpeg"), ("heic", "heif")) else f"{f['stem']}.{end}"
            job.say((n + 1) / len(job.files))
        elif k == "video":
            v = probe(job, f["at"])
            p = plan(v, job.opt["level"])
            if p:
                encode(job, f, to.with_suffix(".mp4"), p, v)
                to = to.with_suffix(".mp4")
            name = f["stem"] + ".mp4"
        elif k == "pdf":
            small_pdf(job, f, to, job.opt["level"])
            name = f["name"]
        else:
            raise Sorry("Attic can make video, pictures and PDFs smaller, not that.")
        if not to.exists() or to.stat().st_size > f["at"].stat().st_size * .97:
            left.append(f["name"])
            if to.exists():
                to.unlink()
        else:
            out.append(made(to, name, of=n))
    if not out:
        raise Sorry("It’s already as small as Attic can make it." if len(job.files) == 1 else "They’re already as small as Attic can make them.")
    return {"out": out, "left": left}


def do_convert(job):
    to, out = job.opt["to"], []
    for n, f in enumerate(job.files):
        k, name, at = f["kind"], f"{f['stem']}.{to}", job.out / f"{n}.{to}"
        if k == "pictures" and to == "pdf":
            picture_pdf(job, f["at"], at)
        elif k == "pictures":
            save_picture(open_picture(f["at"]), at, to, 92)
        elif k == "video" and to == "mp4":
            v = probe(job, f["at"])
            if v["codec"] in ("h264", "hevc"):  # only the wrapping changes
                film(job, f["at"], at, v, [], ["-c:v", "copy", *(["-tag:v", "hvc1"] if v["codec"] == "hevc" else [])])
            else:
                encode(job, f, at, (max(v["rate"], 1500) if v["rate"] < 8000 else 8000, 128, None), v)
        elif k == "pdf" and to == "docx":
            job.say(None)
            # In a program of its own, so it can be stopped.
            job.run(sys.executable, __file__, "word", f["at"], at)
            words_only(job, f["at"], at)
        elif k == "pdf" and to in ("jpg", "png"):
            total, folder = pages(job, f["at"]), job.tmp / f"pages{n}"
            folder.mkdir()
            for p in range(1, total + 1):
                job.run("pdftoppm", "-jpeg" if to == "jpg" else "-png", "-r", 200, "-f", p, "-l", p, "-singlefile", f["at"], folder / f"{f['stem'][:80].replace('/', '_')} {p:0{len(str(total))}}")
                job.say((n + p / total) / len(job.files))
            got = sorted(folder.iterdir())
            if len(got) == 1:
                got[0].rename(at)
            else:
                import zipfile
                at, name = job.out / f"{n}.zip", f"{f['stem']} pages.zip"
                with zipfile.ZipFile(at, "w") as z:
                    for p in got:
                        z.write(p, p.name)
        elif k == "office" and to == "pdf":
            job.say(None)
            office(job, f, at)
        else:
            raise Sorry("Attic can’t turn that file into that.")
        out.append(made(at, name, of=n))
        job.say((n + 1) / len(job.files))
    return {"out": out}


def office(job, f, to):
    at = f["at"]
    plain = f["end"] in ("txt", "md")
    if plain:
        at = job.tmp / "plain.txt"
        at.write_text(f["at"].read_bytes().decode("utf-8", "replace"), encoding="utf-8")
    folder = job.tmp / "made"
    folder.mkdir(exist_ok=True)
    job.run("timeout", 600, "soffice", f"-env:UserInstallation=file://{job.tmp}/office", "--headless", "--norestore", *(["--infilter=Text (encoded):UTF8"] if plain else []),
            "--convert-to", "pdf", "--outdir", folder, at)
    got = list(folder.glob("*.pdf"))
    if not got:  # it says so, but calls it a success
        raise Sorry("That file couldn’t be opened. If it has a password, take that off first.")
    got[0].rename(to)


def word(at, to):
    from pdf2docx import Converter
    c = Converter(at)
    c.convert(to, multi_processing=False)
    c.close()


def words_only(job, pdf, to):
    """A scan becomes a Word file of pictures. If its words are missing, they're read and written out plainly."""
    from docx import Document
    letters = lambda t: len(re.sub(r"\W", "", t))  # noqa: E731
    d = Document(str(to))
    got = letters("".join(d.element.body.itertext()))
    text = job.run("pdftotext", pdf, "-")
    if not letters(text) and not got:
        ocr(job, pdf, job.tmp / "words.pdf")
        text = job.run("pdftotext", job.tmp / "words.pdf", "-")
    if letters(text) > 20 and got < letters(text) * .3:
        d = Document()
        for page in text.strip("\f\n").split("\f"):
            if d.paragraphs:
                d.add_page_break()
            for part in re.split(r"\n\s*\n", page):
                d.add_paragraph(" ".join(part.split()))
        d.save(str(to))


def ocr(job, at, to):
    job.run("ocrmypdf", "--skip-text", "--rotate-pages", "--rotate-pages-threshold", 6, "--output-type", "pdf", "--jobs", 2, "--optimize", 0, "-l", "eng", at, to, also={"OMP_THREAD_LIMIT": "1"}, ok=(0, 10))


def picture_pdf(job, at, to):
    """A4, whichever way round the picture is. A JPG goes in as it is, nothing lost."""
    import img2pdf
    im = open_picture(at)
    src = job.tmp / f"{to.stem}-in.jpg"
    if im.format == "JPEG" and Path(at).suffix in (".jpg", ".jpeg") and im.mode == "RGB":
        src = at
    else:
        flat(im).save(str(src), "JPEG", quality=93)
    a4 = (img2pdf.mm_to_pt(210), img2pdf.mm_to_pt(297))
    to.write_bytes(img2pdf.convert(str(src), layout_fun=img2pdf.get_layout_fun(a4, fit=img2pdf.FitMode.into, auto_orient=True), rotation=img2pdf.Rotation.ifvalid))


def do_pages(job):
    """Each new file is a list of [file, page or None for all, how far to turn it]."""
    at = {}
    for n, f in enumerate(job.files):
        if f["kind"] == "pictures":
            at[n] = job.tmp / f"pic{n}.pdf"
            picture_pdf(job, f["at"], at[n])
        elif f["kind"] == "pdf":
            at[n] = f["at"]
        else:
            raise Sorry("Only PDFs and pictures can be joined. Turn the others into PDFs first.")
        job.say(n / len(job.files) / 2)
    many = {n: pages(job, p) for n, p in at.items()}
    out = []
    for k, new in enumerate(job.opt["new"]):
        args, turns, n = [], {}, 0
        for f, p, turn in new["pages"]:
            args += [str(at[f]), "1-z" if p is None else str(int(p))]
            for _ in range(many[f] if p is None else 1):
                n += 1
                if turn:
                    turns.setdefault(int(turn), []).append(str(n))
        to = job.out / f"{k}.pdf"
        lines = ["--empty", *[f"--rotate=+{t}:{','.join(ps)}" for t, ps in turns.items()], "--pages", *args, "--", str(to)]
        (job.tmp / "args").write_text("\n".join(lines))
        job.run("qpdf", f"@{job.tmp / 'args'}", ok=(0, 3))
        if pages(job, to) != n:
            raise Broke(0, "pages went missing")
        out.append(made(to, new["name"]))
        job.say(.5 + (k + 1) / len(job.opt["new"]) / 2)
    return {"out": out}


def _qpdf(job, f, *args):
    (job.tmp / "args").write_text("\n".join([*args, str(f["at"]), str(job.out / "0.pdf")]))
    try:
        job.run("qpdf", f"@{job.tmp / 'args'}", ok=(0, 3))
    except Broke as e:
        if "invalid password" in e.args[1]:
            raise Sorry("That isn’t the password.")
        raise


def do_lock(job):
    f, word_ = job.files[0], job.opt["password"]
    _qpdf(job, f, "--encrypt", f"--user-password={word_}", f"--owner-password={word_}", "--bits=256", "--")
    return {"out": [made("0.pdf", f"{f['stem']} locked.pdf")]}


def do_unlock(job):
    f = job.files[0]
    _qpdf(job, f, f"--password={job.opt['password']}", "--decrypt")
    return {"out": [made("0.pdf", f"{f['stem']} unlocked.pdf")]}


def do_scan(job):
    """Puts the words behind the picture, so they can be searched for and copied."""
    out = []
    for n, f in enumerate(job.files):
        job.say(None)
        at, to = f["at"], job.out / f"{n}.pdf"
        if f["kind"] == "pictures":
            at = job.tmp / f"pic{n}.pdf"
            picture_pdf(job, f["at"], at)
        ocr(job, at, to)
        out.append(made(to, f["stem"] + ".pdf", of=n))
    return {"out": out}


if __name__ == "__main__" and sys.argv[1] == "word":
    word(*sys.argv[2:])
