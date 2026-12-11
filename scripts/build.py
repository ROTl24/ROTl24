"""把 glyphs.py 里的走笔数据接成一根线，生成 GitHub 主页用的 SVG。

依赖：numpy scipy shapely。运行：python scripts/build.py
"""
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import gaussian_filter1d
from shapely import MultiPoint, union_all
from shapely.geometry import MultiPolygon

from glyphs import G

OUT = Path(__file__).parent.parent / "assets"
# 墨色、牵丝粗细、主笔粗细倍数、描边。深色底上的亮线显得细，所以写得更重。
# 浅色版的白描边在白底上看不见；夜间模式插件只反转网页、不反转图片时，靠它认字。
THEMES = {
    "light": ("#1F2328", 1.15, .86, "#fff"),
    "dark": ("#fff", 1.35, 1.08, None),
}
HALO = 1.7             # 描边宽度
NIB_ASPECT = .6        # 笔尖扁度，决定起收笔的斜切感
NIB_ANGLE = np.radians(50)
SLANT = .06
STEP = .25             # 采样间距
PIECE = 40             # 动画分段长度
SECONDS = 5.6          # 写完整句的时间
DELAY = .3
GRID = 20              # 输出坐标精度：1/20 单位

# 字、左上角 x、y、大小
LAYOUT = [
    ("我", 70, 16, 1.15), ("想", 197, 30, 1.0), ("做", 311, 24, 1.0), ("点", 439, 38, .88),
    ("有", 232, 182, 1.18), ("意", 364, 196, 1.02), ("思", 479, 204, .96),
    ("的", 596, 210, .84), ("东", 700, 188, 1.1), ("西", 824, 204, 1.0),
]
ENTRY = [(-10, 118, 1.2), (30, 100, 1.2), (66, 62, 1.2), (96, 24, 1.2), (116, 14, 1.2)]
EXIT = [(842, 300, 1.2), (874, 312, 3.2), (934, 301, 3.4), (1000, 272, 1.8), (1070, 262, 1.2)]
LINKS = {  # 写到第几个字之前，先走这段连线
    4: [(538, 132, 1.6), (537, 144, 1.3), (490, 151, 1.4), (352, 153, 1.9),
        (250, 174, 1.6), (206, 203, 1.3), (206, 221, 1.1), (224, 224, 1.2)],
    5: [(352, 236, 1.2), (384, 196, 1.2), (404, 184, 1.2)],
}
BOX = (0, 0, 1060, 326)


def parse(text):
    for token in text.split():
        values = [float(v) for v in token.rstrip("!").split(",")]
        yield values[0], values[1], values[2] if len(values) > 2 else 1.3, token.endswith("!")


def sentence():
    points = [(*p, False) for p in ENTRY]
    for i, (char, x, y, size) in enumerate(LAYOUT):
        points += [(*p, False) for p in LINKS.get(i, [])]
        points += [(x + (px + SLANT * (50 - py)) * size, y + py * size, w * size ** .6, corner)
                   for px, py, w, corner in parse(G[char])]
    return points + [(*p, False) for p in EXIT]


def arc(xy):
    return np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]


def spline(points):
    """向心 Catmull-Rom 曲线；粗细沿弧长单调插值。"""
    P = np.asarray(points, float)
    xy = P[:, :2]
    if len(P) == 2:
        return P[0] + (P[1] - P[0]) * np.linspace(0, 1, max(2, int(arc(xy)[-1] / STEP)))[:, None]
    head = xy[0] - (xy[1] - xy[0]) * .9 + (xy[2] - xy[1]) * .35
    tail = xy[-1] + (xy[-1] - xy[-2]) * .9 - (xy[-2] - xy[-3]) * .35
    Q = np.vstack([head, xy, tail])
    parts = []
    for i in range(1, len(P)):
        p = Q[i - 1:i + 3]
        t = np.r_[0, np.cumsum(np.sqrt(np.hypot(*np.diff(p, axis=0).T)))]
        n = max(3, int(np.hypot(*(p[2] - p[1])) * 1.2 / STEP))
        u = np.linspace(t[1], t[2], n, endpoint=i == len(P) - 1)[:, None]
        lerp = lambda a, b, j, k: ((t[k] - u) * a + (u - t[j]) * b) / (t[k] - t[j])
        a1, a2, a3 = lerp(p[0], p[1], 0, 1), lerp(p[1], p[2], 1, 2), lerp(p[2], p[3], 2, 3)
        parts.append(lerp(lerp(a1, a2, 0, 2), lerp(a2, a3, 1, 3), 1, 2))
    curve = np.vstack(parts)
    knots = np.cumsum([0] + [len(p) for p in parts])
    knots[-1] -= 1
    s = arc(curve)
    return np.c_[curve, PchipInterpolator(s[knots], P[:, 2])(s)]


def relax(run, hair, weight):
    """按弧长重采样并抚平手抖，两端不动。"""
    s = arc(run)
    keep = np.r_[True, np.diff(s) > 1e-9]
    n = max(4, int(s[-1] / STEP))
    u = np.linspace(0, s[-1], n)
    out = []
    for column, sigma in zip(run.T, (2.8, 2.8, 3.8)):
        v = np.interp(u, s[keep], column[keep])
        base = np.linspace(v[0], v[-1], n)
        r = v - base
        mirrored = np.r_[-r[:0:-1], r, -r[-2::-1]]
        out.append(gaussian_filter1d(mirrored, min(sigma / STEP, n / 6))[n - 1:2 * n - 1] + base)
    run = np.c_[tuple(out)]
    run[:, 2] = hair + np.maximum(run[:, 2] - 1.15, 0) * weight
    return run


def strokes(hair, weight):
    """在折角处断开，返回每一笔的 (x, y, 粗细) 采样。"""
    runs, current = [], []
    for x, y, w, corner in sentence():
        current.append((x, y, w))
        if corner and len(current) > 1:
            runs.append(relax(spline(current), hair, weight))
            current = [(x, y, w)]
    return runs + [relax(spline(current), hair, weight)]


def stamps(run):
    """每个采样点上的笔尖轮廓：主笔是斜椭圆，牵丝接近圆。"""
    d = np.gradient(run[:, :2], axis=0)
    d = gaussian_filter1d(d, 6, axis=0, mode="nearest")
    d /= np.maximum(np.hypot(*d.T), 1e-9)[:, None]
    c, s = np.cos(NIB_ANGLE), np.sin(NIB_ANGLE)
    w = run[:, 2]
    a = 1 - (1 - NIB_ASPECT) * np.clip((w - 1.2) / 2.5, 0, 1)
    across = np.hypot(-d[:, 1] * c + d[:, 0] * s, a * (d[:, 1] * s + d[:, 0] * c)) / np.sqrt(a)
    r = w / 2 / across ** .75 / np.sqrt(a)
    t = np.linspace(0, 2 * np.pi, 36, endpoint=False)
    u, v = r[:, None] * np.cos(t), (r * a)[:, None] * np.sin(t)
    return np.stack([run[:, :1] + u * c - v * s, run[:, 1:2] + u * s + v * c], axis=-1)


def outline(nibs):
    hulls = [MultiPoint(np.vstack(nibs[i:i + 3])).convex_hull for i in range(0, max(1, len(nibs) - 2), 2)]
    return union_all(hulls).simplify(.03)


def ring_path(ring):
    q = np.rint(np.asarray(ring.coords)[:-1] * GRID).astype(int)
    steps = [tuple(v) for v in np.diff(q, axis=0) if v.any()]
    return f"M{q[0][0]} {q[0][1]}l" + " ".join(f"{x} {y}" for x, y in steps).replace(" -", "-") + "z"


def shape_path(shape):
    polygons = shape.geoms if isinstance(shape, MultiPolygon) else [shape]
    return "".join(ring_path(r) for p in polygons for r in (p.exterior, *p.interiors))


def line_path(xy):
    q = np.rint(xy * GRID).astype(int)
    return f"M{q[0][0]} {q[0][1]}l" + " ".join(f"{x} {y}" for x, y in np.diff(q, axis=0)).replace(" -", "-")


def pace(run):
    """每个采样点用时：折角处放慢，粗笔比牵丝慢。"""
    s = arc(run)
    edge = np.minimum(s, s[-1] - s)
    speed = (.4 + .6 * np.clip(edge / 16, 0, 1)) * (1.5 - .75 * np.clip(run[:, 2] / 7, 0, 1))
    return np.r_[0, np.cumsum(np.diff(s) / speed[1:])]


def pieces(runs):
    total = sum(pace(r)[-1] for r in runs)
    clock = 0
    for run in runs:
        t, nibs = pace(run) / total * SECONDS, stamps(run)
        cuts = np.linspace(0, len(run) - 1, max(1, round(len(run) * STEP / PIECE)) + 1).astype(int)
        for a, b in zip(cuts, cuts[1:]):
            lo, hi = max(0, a - 3), min(len(run), b + 4)
            line = run[np.unique(np.r_[a:b:6, b]), :2]
            reach = run[a:b + 1, 2].max()
            for end, inner in ((0, 1), (-1, -2)):  # 遮罩两头伸出去，盖住笔尖
                v = line[end] - line[inner]
                line[end] = line[end] + v / np.hypot(*v) * (reach * .75 + 1)
            yield outline(nibs[lo:hi]), line, reach * 1.5 + 2 + 2 * HALO, clock + t[a], t[b] - t[a]
        clock += t[-1]


def svg(body, style=""):
    w, h = BOX[2], BOX[3]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w * GRID} {h * GRID}" '
            f'role="img" aria-labelledby="t"><title id="t">我想做点有意思的东西</title>{style}{body}</svg>\n')


def paint(shape_id, ink, halo):
    """先铺描边，再铺墨，描边不会切断交叉的笔画。"""
    under = f'<use href="#{shape_id}" fill="{halo}" stroke="{halo}" stroke-width="{2 * HALO * GRID:.0f}" stroke-linejoin="round"/>' if halo else ""
    return f'{under}<use href="#{shape_id}" fill="{ink}"/>'


def main():
    style = ("<style>mask path{fill:none;stroke:#fff;stroke-dasharray:1 2;animation:write linear backwards}"
             "@keyframes write{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}"
             "@media(prefers-reduced-motion:reduce){mask path{animation:none}}</style>")
    for theme, (ink, hair, weight, halo) in THEMES.items():
        runs = strokes(hair, weight)
        masks, parts = [], []
        for i, (shape, line, width, start, duration) in enumerate(pieces(runs)):
            x0, y0, x1, y1 = np.rint(np.array(shape.buffer(HALO + 1).bounds) * GRID).astype(int)
            masks.append(f'<mask id="m{i}" maskUnits="userSpaceOnUse" x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}">'
                         f'<path d="{line_path(line)}" pathLength="1" stroke-width="{width * GRID:.0f}" '
                         f'style="animation-delay:{DELAY + start:.3f}s;animation-duration:{duration:.3f}s"/></mask>')
            parts.append(f'<path d="{shape_path(shape)}" mask="url(#m{i})"/>')
        text = svg(f'<defs>{"".join(masks)}<g id="k">{"".join(parts)}</g></defs>{paint("k", ink, halo)}', style)
        (OUT / f"lettering-{theme}.svg").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
