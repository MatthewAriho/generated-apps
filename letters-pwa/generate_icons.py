"""Generate PWA icons with no third-party deps (pure stdlib PNG writer).

Draws an envelope with a heart seal on the love-theme background.
`any` icons center the art; `maskable` icons keep the art inside the inner
80% safe zone so Android's mask never clips it.
"""
import struct
import zlib
import os

BG = (0x17, 0x06, 0x0F)      # app background
CARD = (0xDC, 0x2D, 0x6B)    # envelope body
FLAP = (0xB0, 0x24, 0x56)    # envelope flap (darker)
SEAL = (0xFF, 0xB8, 0xD1)    # heart seal
INK = (0x2A, 0x0A, 0x16)

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def write_png(path, px, size):
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # filter type 0
        for x in range(size):
            raw += bytes(px[y * size + x])
    comp = zlib.compress(bytes(raw), 9)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(chunk(b"IHDR", ihdr))
        fh.write(chunk(b"IDAT", comp))
        fh.write(chunk(b"IEND", b""))


def draw(size, maskable):
    px = [list(BG) for _ in range(size * size)]
    # safe zone: inset art for maskable
    inset = 0.14 if maskable else 0.06
    m = size * inset
    inner = size - 2 * m

    # envelope rectangle
    ew = inner * 0.86
    eh = ew * 0.66
    ex = (size - ew) / 2
    ey = (size - eh) / 2
    radius = ew * 0.08

    def put(x, y, color):
        xi, yi = int(x), int(y)
        if 0 <= xi < size and 0 <= yi < size:
            px[yi * size + xi] = list(color)

    # body with rounded corners
    for yy in range(int(ey), int(ey + eh)):
        for xx in range(int(ex), int(ex + ew)):
            cx = min(xx - ex, ex + ew - xx)
            cy = min(yy - ey, ey + eh - yy)
            if cx < radius and cy < radius:
                if (radius - cx) ** 2 + (radius - cy) ** 2 > radius ** 2:
                    continue
            put(xx, yy, CARD)

    # flap: two lines from top corners to center
    midx = ex + ew / 2
    for xx in range(int(ex), int(ex + ew)):
        t = abs(xx - midx) / (ew / 2)          # 0 at center, 1 at edges
        yline = ey + (eh * 0.52) * (1 - t)
        for yy in range(int(ey), int(yline)):
            put(xx, yy, FLAP)

    # heart seal at center
    hr = ew * 0.16
    hcx, hcy = midx, ey + eh * 0.55
    for yy in range(int(hcy - hr * 1.3), int(hcy + hr * 1.4)):
        for xx in range(int(hcx - hr * 1.3), int(hcx + hr * 1.3)):
            nx = (xx - hcx) / hr
            ny = (hcy - yy) / hr  # up-positive so the heart points down
            # heart implicit curve
            v = (nx * nx + ny * ny - 1) ** 3 - nx * nx * ny * ny * ny
            if v < 0:
                put(xx, yy, SEAL)

    return px


for size in (192, 512):
    write_png(os.path.join(OUT, "icon-%d.png" % size), draw(size, False), size)
    write_png(os.path.join(OUT, "icon-%d-maskable.png" % size),
              draw(size, True), size)
    print("wrote icon-%d.png + maskable" % size)
