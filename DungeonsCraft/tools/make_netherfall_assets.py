"""
make_netherfall_assets.py
-------------------------
Generates every recoloured Netherfall asset from the overworld art, so the
dimension stays in sync with the sheets you already have -- and so you can
tweak the palettes below and simply re-run this script:

    python tools/make_netherfall_assets.py

Output (all plain PNGs you can also repaint by hand afterwards):
  assets/tiles/netherfall/DungeonsCraft_Tiles_Nether.png   ONLY the Nether's own cells
                                                            (see "Tiles Nether pos.txt")
  assets/monster/magma_slime/{move,death}/*.png             fiery recolour of the green slime

Recolouring = "luminance ramps": inside one 16x16 cell, the distinct colours are
sorted dark->light and re-mapped onto a new ramp, so every texture keeps its
shading/outline structure and only the palette changes.
"""
from __future__ import annotations
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
OUT_TILES = ASSETS / "tiles" / "netherfall"

# --------------------------------------------------------------------------
# Palettes (dark -> light)
# --------------------------------------------------------------------------
NETHERRACK  = [(46, 14, 18), (72, 22, 26), (104, 36, 38), (132, 50, 48)]
NYLIUM      = [(10, 64, 72), (18, 104, 112), (24, 138, 142), (30, 180, 138)]   # WARPED nylium: Minecraft's blue-green Nether grass
SOUL_SAND   = [(50, 40, 38), (76, 62, 52), (100, 84, 68), (126, 106, 88)]
BASALT      = [(26, 26, 32), (42, 42, 50), (60, 60, 72), (84, 84, 98)]
BRICK       = [(34, 12, 18), (58, 20, 28), (84, 32, 40), (112, 46, 54)]         # nether brick
BRICK_LIGHT = [(44, 16, 24), (76, 28, 38), (108, 42, 54), (140, 62, 72)]
ROCKWALL    = [(24, 12, 16), (42, 20, 24), (62, 30, 34), (86, 44, 48)]
CRIMSON_WD  = [(52, 14, 34), (88, 24, 52), (122, 36, 70), (156, 54, 90)]        # crimson planks / wall
STEM_DARK   = [(24, 8, 22), (52, 16, 40), (84, 26, 58), (116, 40, 76)]          # crimson stem (log)
CANOPY      = [(120, 22, 66), (178, 40, 92), (228, 74, 122), (255, 128, 160)]   # crimson fungus cap
BONE        = [(70, 52, 78), (150, 140, 150), (205, 200, 205), (245, 240, 245)]


def _lerp(c1, c2, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def _ramp_color(ramp, t):
    t = max(0.0, min(1.0, t)) * (len(ramp) - 1)
    i = int(t)
    if i >= len(ramp) - 1:
        return ramp[-1]
    return _lerp(ramp[i], ramp[i + 1], t - i)


def _lum(p):
    return 0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2]


def recolor_cell(img: Image.Image, box, ramp, select=None) -> None:
    """Re-map the opaque pixels of `box` (that pass `select`) onto `ramp`, in place."""
    px = img.load()
    x0, y0, x1, y1 = box
    pts = [(x, y) for y in range(y0, y1) for x in range(x0, x1)
           if px[x, y][3] > 0 and (select is None or select(px[x, y]))]
    cols = sorted({px[x, y][:3] for x, y in pts}, key=_lum)
    if not cols:
        return
    n = len(cols)
    mapping = {c: _ramp_color(ramp, (i / (n - 1)) if n > 1 else 0.5) for i, c in enumerate(cols)}
    for x, y in pts:
        px[x, y] = mapping[px[x, y][:3]] + (px[x, y][3],)


def cellbox(c, r):
    return (c * 16, r * 16, c * 16 + 16, r * 16 + 16)


def is_green(p):
    return p[1] > p[0] + 8 and p[1] >= p[2] - 10


# (overworld cell it is drawn from, reserved cell on the sheet, palette) -- order = floors.ART_CELL
FLOOR_ART = [
    ((14, 7), (6, 14), NETHERRACK),     # dirt        -> netherrack
    ((13, 7), (7, 14), NYLIUM),         # grass       -> nylium (warped, teal)
    ((16, 7), (8, 14), SOUL_SAND),      # sand        -> soul sand
    ((15, 7), (9, 14), BASALT),         # road        -> basalt
    ((12, 6), (10, 14), BRICK),         # stone floor -> nether brick floor
    ((11, 6), (11, 14), CRIMSON_WD),    # wood floor  -> crimson planks floor
]


# --------------------------------------------------------------------------
def make_sheet() -> Image.Image:
    sheet = Image.open(ASSETS / "tiles" / "DungeonsCraft_Tiles1.png").convert("RGBA")
    S = sheet.copy()
    rc = lambda cr, ramp, sel=None: recolor_cell(S, cellbox(*cr), ramp, sel)
    # The Nether's ground is NOT the overworld's ground recoloured in place: its blocks are their own map
    # characters (see dungeonscraft/netherfall/floors.py) whose art sits in reserved cells at the bottom of
    # this sheet, so the overworld cells below stay untouched -- an oak floor or a dirt block that a player
    # places in Netherfall keeps its overworld look, like in Minecraft.
    for (src, dst, ramp) in FLOOR_ART:
        S.paste(sheet.crop(cellbox(*src)), cellbox(*dst)[:2])
        recolor_cell(S, cellbox(*dst), ramp)
    rc((7, 6), ROCKWALL)       # rock wall      -> dark nether rock
    rc((8, 6), BRICK_LIGHT)    # stone wall     -> nether brick wall
    rc((8, 7), CRIMSON_WD)     # wood wall      -> crimson wall
    rc((15, 11), BASALT)       # hole
    # Tree: green canopy -> crimson fungus cap, trunk/bark -> dark stem.
    rc((13, 6), CANOPY, lambda p: p[1] >= p[0] or p[2] > p[0])
    rc((13, 6), STEM_DARK, lambda p: not (p[1] >= p[0] or p[2] > p[0]) and _lum(p) > 40)
    # Items that live on the sheet itself (log / planks) so the icons match.
    rc((11, 8), STEM_DARK, lambda p: _lum(p) > 20)
    rc((12, 8), CRIMSON_WD, lambda p: _lum(p) > 20)
    return S


def make_extra(S: Image.Image) -> None:
    """Cursed skull, smooth nether rock and the three Nether fences (row 15)."""
    base = Image.open(ASSETS / "tiles" / "DungeonsCraft_Tiles1.png").convert("RGBA")

    def tint(src_cell, wall_cell):
        # your overworld shape, in the colours of the matching Nether wall
        pairs = dict(zip(base.crop(cellbox(*wall_cell)).getdata(), S.crop(cellbox(*wall_cell)).getdata()))
        cmap = {a[:3]: b[:3] for a, b in pairs.items()}
        lum = lambda c: 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]
        out = base.crop(cellbox(*src_cell))
        out.putdata([cmap[min(cmap, key=lambda q: abs(lum(q) - lum(p)))] + (p[3],) if p[3] else p
                     for p in out.getdata()])
        return out

    def brighten(img, src_cell):
        src = base.crop(cellbox(*src_cell)).getdata()
        img.putdata([tuple(min(255, int(v * (1.75 if 0.3 * a[0] + 0.59 * a[1] + 0.11 * a[2] > 130 else 1.3)))
                           for v in p[:3]) + (p[3],) if p[3] else p
                     for p, a in zip(img.getdata(), src)])
        return img

    S.paste(brighten(tint((8, 5), (7, 6)), (8, 5)), cellbox(7, 15)[:2])        # smooth nether rock
    S.paste(tint((9, 11), (8, 7)), cellbox(8, 15)[:2])                          # crimson fence
    S.paste(tint((13, 13), (8, 6)), cellbox(9, 15)[:2])                         # fortress fence
    S.paste(brighten(tint((12, 13), (7, 6)), (12, 13)), cellbox(10, 15)[:2])    # smooth nether fence

    base = Image.open(ASSETS / "tiles" / "DungeonsCraft_Tiles1.png").convert("RGBA")
    sk = base.crop(cellbox(14, 13))
    px = sk.load()
    for y in range(16):
        for x in range(16):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            if _lum((r, g, b)) < 60:                 # the eye sockets glow red
                px[x, y] = (255, 48, 36, 255)
            else:                                    # bone, with a violet cast in the shadows
                t = (_lum((r, g, b)) - 120) / 135
                px[x, y] = _ramp_color(BONE, t) + (255,)
    # dark violet outline around the skull so it reads as cursed
    out = sk.copy()
    o = out.load()
    for y in range(16):
        for x in range(16):
            if px[x, y][3] == 0:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < 16 and 0 <= ny < 16 and px[nx, ny][3] > 0:
                        o[x, y] = (60, 10, 90, 255)
                        break
    # a skull already painted on the sheet is kept; this one is only for a missing cell
    old = OUT_TILES / "DungeonsCraft_Tiles_Nether.png"
    if old.exists():
        kept = Image.open(old).convert("RGBA").crop(cellbox(6, 15))
        if kept.getbbox():
            out = kept
    S.paste(out, cellbox(6, 15)[:2])


def make_doors(S: Image.Image) -> None:
    """Fortress door (closed c11,r15 / open c12,r15), from the castle door: only the wood changes, the iron stays."""
    base = Image.open(ASSETS / "tiles" / "DungeonsCraft_Tiles1.png").convert("RGBA")
    wood = lambda p: p[0] > p[1] + 8 and _lum(p) > 24
    for src, dst in (((10, 13), (11, 15)), ((11, 13), (12, 15)), ((11, 10), (13, 15)), ((12, 10), (14, 15))):
        door = base.crop(cellbox(*src))
        recolor_cell(door, (0, 0, 16, 16), STEM_DARK, wood)
        S.paste(door, cellbox(*dst)[:2])


def make_slime() -> None:
    src = ASSETS / "monster" / "slime"
    dst = ASSETS / "monster" / "magma_slime"
    ramp = [(30, 4, 4), (110, 16, 8), (190, 44, 10), (244, 112, 22), (255, 214, 90)]
    for sub, pre_a, pre_b in (("move", "slime", "magma_slime"), ("death", "slime_death", "magma_slime_death")):
        (dst / sub).mkdir(parents=True, exist_ok=True)
        for f in sorted((src / sub).glob("*.png")):
            im = Image.open(f).convert("RGBA")
            # keep the black outline black; only the green body gets the magma ramp
            recolor_cell(im, (0, 0, im.width, im.height), ramp, lambda p: _lum(p) > 40)
            im.save(dst / sub / f.name.replace(pre_a, pre_b, 1))


def main() -> None:
    OUT_TILES.mkdir(parents=True, exist_ok=True)
    S = make_sheet()
    make_extra(S)
    make_doors(S)
    # keep only the Nether's own cells; the game lays them over Tiles1 (netherfall/sheet.py)
    base = Image.open(ASSETS / "tiles" / "DungeonsCraft_Tiles1.png").convert("RGBA")
    own = Image.new("RGBA", S.size, (0, 0, 0, 0))
    for r in range(S.height // 16):
        for c in range(S.width // 16):
            cell = S.crop(cellbox(c, r))
            if cell.tobytes() != base.crop(cellbox(c, r)).tobytes():
                own.paste(cell, cellbox(c, r)[:2])
    own.save(OUT_TILES / "DungeonsCraft_Tiles_Nether.png")
    make_slime()
    print("Netherfall assets written to", OUT_TILES, "and assets/monster/magma_slime")


if __name__ == "__main__":
    main()