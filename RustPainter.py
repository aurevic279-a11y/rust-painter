# -*- coding: utf-8 -*-
"""
Rust Painter - рисует картинки на табличках в Rust.

Как работает: программа только двигает мышку и кликает (как будто это делаешь ты).
В файлы игры и в её память она НЕ лезет.

Почему быстро:
  * фон заливается одним сплошным движением змейкой (мышь не отпускается);
  * каждый цвет рисуется длинными мазками: мазок может проходить по местам,
    которые потом всё равно закрасятся другим цветом, поэтому точек почти нет;
  * для каждого цвета выбирается, чем выгоднее мазать - строками или столбцами;
  * порядок цветов подбирается так, чтобы мазков было меньше всего.

Управление:
  F9  - запомнить точку при настройке / начать рисование
  F8  - пауза / дальше (резко дёрнуть мышку - тоже пауза)
  F10 - стоп
"""
import json
import math
import os
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    from PIL import Image, ImageGrab, ImageOps, ImageTk
except ImportError:
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Rust Painter",
                         "Не установлена библиотека Pillow.\n"
                         "Запусти программу через файл start.bat - он поставит всё сам.")
    sys.exit(1)

def abs_coord(p, size):
    """Пиксель -> координата Windows 0..65535. Округляем вверх: тогда Windows
    переводит её ровно в тот же пиксель, а не в соседний."""
    return min(65535, max(0, -(-p * 65536 // max(1, size))))


IS_WIN = sys.platform == "win32"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(APP_DIR, "rust_painter_settings.json")
PROGRESS_FILE = os.path.join(APP_DIR, "rust_painter_progress.json")

_RES = getattr(Image, "Resampling", Image)
LANCZOS = _RES.LANCZOS
NEAREST = _RES.NEAREST
_DIT = getattr(Image, "Dither", Image)
DITHER_ON = _DIT.FLOYDSTEINBERG
DITHER_OFF = _DIT.NONE

VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79
CHUNK = 8            # на сколько точек за раз двигаем мышь, когда тянем мазок (минимум)
CHUNK_PX = 55        # то же в пикселях экрана: на мелкой сетке за раз проходим больше точек
BIG_BRUSH = 12       # фон заливаем кистью в столько точек картинки
MOVE_TOLERANCE = 40  # если мышь сдвинули дальше этого (в пикселях) - стоп
MAX_COLORS = 250     # больше цветов в одной картинке не бывает нужно

# --------------------------------------------------------------------------
#  Мышь и клавиши (только Windows)
# --------------------------------------------------------------------------
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    # Чтобы координаты были точными при масштабе экрана 125%, 150% и т.д.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    # Без этого Windows округляет паузы вверх (25 мс превращаются в 31)
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass

    user32 = ctypes.windll.user32
    user32.GetAsyncKeyState.restype = ctypes.c_short

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("mi", MOUSEINPUT)]

    _MOVE, _DOWN, _UP = 0x0001, 0x0002, 0x0004
    _VDESK, _ABS = 0x4000, 0x8000

    def _send(flags, dx=0, dy=0):
        inp = INPUT(0, MOUSEINPUT(dx, dy, 0, flags, 0, 0))
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def mouse_move(x, y):
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        nx, ny = abs_coord(int(x) - vx, vw), abs_coord(int(y) - vy, vh)
        _send(_MOVE | _ABS | _VDESK, nx, ny)
        user32.SetCursorPos(int(x), int(y))

    class KEYINPUT(ctypes.Structure):
        # хвост нужен, чтобы размер совпал с INPUT (там место под мышь)
        _fields_ = [("type", wintypes.DWORD), ("wVk", ctypes.c_size_t),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
                    ("pad", ctypes.c_ubyte * 8)]

    def _key(vk, scan, flags):
        inp = KEYINPUT()
        inp.type = 1
        inp.wVk = vk | (scan << 16) | (flags << 32)   # wVk, wScan, dwFlags подряд
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def select_all():
        """Ctrl+A"""
        _key(0x11, 0x1D, 0)
        time.sleep(0.03)
        _key(0x41, 0x1E, 0)
        time.sleep(0.03)
        _key(0x41, 0x1E, 2)
        _key(0x11, 0x1D, 2)

    def type_text(text):
        """Печатает символы напрямую: раскладка клавиатуры не важна."""
        for ch in text:
            _key(0, ord(ch), 4)
            time.sleep(0.02)
            _key(0, ord(ch), 4 | 2)
            time.sleep(0.02)

    def mouse_down():
        _send(_DOWN)

    def mouse_up():
        _send(_UP)

    def cursor_pos():
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def key_pressed(vk):
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def beep(freq=900, ms=100):
        try:
            import winsound
            winsound.Beep(int(freq), int(ms))
        except Exception:
            pass
else:
    def select_all():
        pass

    def type_text(text):
        pass

    def mouse_move(x, y):
        pass

    def mouse_down():
        pass

    def mouse_up():
        pass

    def cursor_pos():
        return 0, 0

    def key_pressed(vk):
        return False

    def beep(freq=900, ms=100):
        pass


# --------------------------------------------------------------------------
#  Обработка картинки
# --------------------------------------------------------------------------
def prepare_image(src, w, h, contain):
    """Подгоняет картинку под сетку w x h точек."""
    if contain:
        k = min(w / src.width, h / src.height)
        nw, nh = max(1, round(src.width * k)), max(1, round(src.height * k))
        im = src.resize((nw, nh), LANCZOS)
        out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        out.paste(im, ((w - nw) // 2, (h - nh) // 2))
        return out
    return ImageOps.fit(src, (w, h), LANCZOS)


def _quantize_to(rgb, colors, dither):
    """Переводит RGB-картинку в индексы списка colors."""
    flat = []
    for c in colors:
        flat += [int(c[0]), int(c[1]), int(c[2])]
    flat += [int(v) for v in colors[0]] * (256 - len(colors))
    pimg = Image.new("P", (1, 1))
    pimg.putpalette(flat)
    return rgb.quantize(palette=pimg, dither=DITHER_ON if dither else DITHER_OFF)


def _yuv(c):
    r, g, b = c[:3]
    return (0.299 * r + 0.587 * g + 0.114 * b,
            -0.169 * r - 0.331 * g + 0.5 * b,
            0.5 * r - 0.419 * g - 0.081 * b)


def _match_colors(rgb, colors):
    """Ближайший цвет палитры для каждой точки. Чужой оттенок штрафуется втрое
    сильнее яркости: в палитре Rust мало серых, и без этого тёмно-серые места
    становятся пёстрыми (зелёными, бордовыми)."""
    pal = [_yuv(c) for c in colors]
    cache = {}
    data = rgb.tobytes()
    out = bytearray()
    for i in range(0, len(data), 3):
        key = (data[i] >> 2, data[i + 1] >> 2, data[i + 2] >> 2)
        v = cache.get(key)
        if v is None:
            y, u, w = _yuv(data[i:i + 3])
            v = cache[key] = min(range(len(pal)), key=lambda k: (
                (y - pal[k][0]) ** 2 + 3 * ((u - pal[k][1]) ** 2 + (w - pal[k][2]) ** 2)))
        out.append(v)
    return bytes(out)


def quantize(img, palette, dither, max_colors=0, clean=False):
    """Переводит картинку в цвета палитры. -1 = прозрачная точка (не рисуем).

    max_colors - оставить только столько самых нужных цветов (0 = все);
    clean      - убрать одиночные точки (меньше мелких мазков, быстрее).
    """
    rgb = Image.new("RGB", img.size, (255, 255, 255))
    rgb.paste(img, mask=img.getchannel("A"))
    alpha = img.getchannel("A").tobytes()
    n = len(palette)

    # палитра больше 256 не влезает в один проход - берём первые 256
    cand = list(range(min(n, 256)))

    def convert():
        colors = [palette[i] for i in cand]
        return _quantize_to(rgb, colors, True).tobytes() if dither else _match_colors(rgb, colors)

    data = convert()
    limit = MAX_COLORS if max_colors <= 0 else min(max_colors, MAX_COLORS)
    hist = [data.count(i) for i in range(len(cand))]
    used = [i for i in range(len(cand)) if hist[i] > 0]
    if len(used) > limit:
        used.sort(key=lambda i: -hist[i])
        cand = [cand[i] for i in sorted(used[:limit])]
        data = convert()

    m = len(cand)
    idx = [(-1 if alpha[i] < 128 else cand[v if v < m else 0]) for i, v in enumerate(data)]
    if clean:
        idx = despeckle(idx, img.width, img.height)
    return idx


def despeckle(idx, w, h):
    """Убирает одинокие точки: если ни один сосед (слева/справа/сверху/снизу)
    не того же цвета, точка берёт самый частый цвет вокруг. Детали сохраняются,
    а мелкой «пыли», которую пришлось бы тыкать по точке, становится меньше."""
    out = list(idx)
    for y in range(h):
        for x in range(w):
            i = y * w + x
            v = idx[i]
            if v < 0:
                continue
            if (x > 0 and idx[i - 1] == v) or (x < w - 1 and idx[i + 1] == v) or \
                    (y > 0 and idx[i - w] == v) or (y < h - 1 and idx[i + w] == v):
                continue
            cnt = {}
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if (dx or dy) and 0 <= x + dx < w and 0 <= y + dy < h:
                        u = idx[i + dy * w + dx]
                        if u >= 0:
                            cnt[u] = cnt.get(u, 0) + 1
            if cnt:
                out[i] = max(cnt, key=cnt.get)
    return out


# --------------------------------------------------------------------------
#  План рисования
# --------------------------------------------------------------------------
#  Сетка хранится как bytes: строка за строкой, после каждой строки - 255
#  (разделитель). Для цвета строим таблицу перевода:
#     'm' - точка этого цвета (её надо закрасить),
#     'a' - точка цвета, который будет нарисован ПОЗЖЕ (по ней можно мазать),
#     '.' - уже готовая точка / прозрачная (по ней мазать нельзя).
#  Мазок = отрезок от первой до последней 'm' внутри сплошного куска [am]+.
_RUN = re.compile(rb"[am]+")
_DOT = re.compile(rb"m")


def set_chunk(cell_px):
    """Подбирает шаг мыши под размер точки на экране."""
    global CHUNK
    CHUNK = max(8, int(CHUNK_PX / max(0.1, cell_px)))


def poly_cost(pts):
    """Сколько шагов (задержек) займёт мазок по точкам pts."""
    c = 3   # подвести мышь, нажать, отпустить
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        c += max(1, math.ceil(max(abs(x1 - x0), abs(y1 - y0)) / CHUNK))
    return c


def op_cost(op):
    if op[0] == "c":
        return 4
    if op[0] == "b":
        return 20
    return poly_cost(op[1])


def estimate_steps(ops):
    return sum(op_cost(op) for op in ops)


def big_fill(idx, w, h, k):
    """Заливка фона крупной кистью (k x k точек) + обводка края мелкой.
    Возвращает (мазки крупной, мазки мелкой) или None, если не подходит."""
    cells = [i for i, v in enumerate(idx) if v >= 0]
    x0, x1 = min(i % w for i in cells), max(i % w for i in cells)
    y0, y1 = cells[0] // w, cells[-1] // w
    if len(cells) != (x1 - x0 + 1) * (y1 - y0 + 1) or min(x1 - x0, y1 - y0) < 2 * k:
        return None
    inset = k / 2 - 0.1      # чуть не доходим до края, край обведёт мелкая кисть
    ax, bx, ay, by = x0 + inset, x1 - inset, y0 + inset, y1 - inset
    swap = (by - ay) > (bx - ax)
    if swap:
        ax, bx, ay, by = ay, by, ax, bx
    rows = int(math.ceil((by - ay) / (k * 0.8)))
    pts = []
    for i in range(rows + 1):
        y = ay + (by - ay) * i / rows
        pts += [(ax, y), (bx, y)] if i % 2 == 0 else [(bx, y), (ax, y)]
    if swap:
        pts = [(b, a) for a, b in pts]
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return [pts], [ring]


def _make_grid(lid, w, h, transpose):
    if not transpose:
        rows = (bytes(lid[y * w:(y + 1) * w]) for y in range(h))
    else:
        rows = (bytes(lid[x::w]) for x in range(w))
    return b"\xff".join(rows) + b"\xff"


def _color_polys(grid, stride, table, use_lines, transpose):
    """Мазки одного цвета. Возвращает список ломаных [(x, y), ...] в координатах сетки."""
    s = grid.translate(table)
    if not use_lines:
        rows = {}
        for m in _DOT.finditer(s):
            y, x = divmod(m.start(), stride)
            rows.setdefault(y, []).append(x)
        polys = []
        flip = False
        for y in sorted(rows):
            xs = rows[y][::-1] if flip else rows[y]
            flip = not flip
            polys += [[(x, y)] for x in xs]
    else:
        rows = {}
        for m in _RUN.finditer(s):
            a, b = m.start(), m.end()
            i = s.find(b"m", a, b)
            if i < 0:
                continue
            j = s.rfind(b"m", a, b)
            y, x0 = divmod(i, stride)
            rows.setdefault(y, []).append((x0, j - y * stride))
        def free_line(x0, y0, x1, y1):
            # можно ли протянуть мышь по прямой, ничего не испортив
            d = max(abs(x1 - x0), abs(y1 - y0))
            for i in range(1, d):
                px = x0 + round((x1 - x0) * i / d)
                py = y0 + round((y1 - y0) * i / d)
                if s[py * stride + px] == 46:   # '.'
                    return False
            return True

        polys = []
        flip = False
        for y in sorted(rows):
            segs = rows[y]
            if flip:   # змейкой: туда - обратно
                segs = [(b, a) for a, b in reversed(segs)]
            flip = not flip
            for xa, xb in segs:
                if polys:
                    p = polys[-1]
                    ex, ey = p[-1]
                    # не отпуская мышь, переезжаем к следующему мазку, если путь
                    # проходит только по точкам, которые можно закрашивать
                    if free_line(ex, ey, xa, y):
                        if ey == y - 1 and ex != xa and \
                                b"." not in s[y * stride + min(ex, xa):y * stride + max(ex, xa) + 1]:
                            p.append((ex, y))   # ровная змейка: вниз, потом вбок
                        for pt in ((xa, y), (xb, y)):
                            if p[-1] != pt:
                                p.append(pt)
                        continue
                polys.append([(xa, y)] if xa == xb else [(xa, y), (xb, y)])
    if transpose:
        polys = [[(b, a) for a, b in p] for p in polys]
    return polys


def build_plan(idx, w, h, palette, use_lines, skip_bg, big=None):
    """Составляет план: какой цвет выбрать и какими мазками его рисовать.

    Возвращает (ops, counts, bg). ops:
      ("c", номер_цвета)      - выбрать цвет в палитре
      ("p", [(x, y), ...])    - мазок: нажать в первой точке, протянуть по всем, отпустить
      ("b", размер)           - поставить размер кисти (только если задан big)
    big = (размер крупной кисти, размер мелкой, крупная в точках): залить фон крупной кистью
    """
    n = len(palette)
    counts = [0] * n
    for v in idx:
        if v >= 0:
            counts[v] += 1
    used = [i for i in range(n) if counts[i] > 0]
    if not used:
        return [], counts, -1
    bg = max(used, key=lambda i: counts[i])
    used = sorted(used, key=lambda i: -counts[i])[:MAX_COLORS]
    loc = {c: k for k, c in enumerate(used)}
    lid = [loc.get(v, 255) if v >= 0 else 255 for v in idx]
    grids = ((_make_grid(lid, w, h, False), w + 1, False),
             (_make_grid(lid, w, h, True), h + 1, True))

    def table(c, later):
        t = bytearray(b"." * 256)
        for k in later:
            t[loc[k]] = 97     # 'a'
        t[loc[c]] = 109        # 'm'
        return bytes(t)

    def best_polys(c, later):
        tb = table(c, later)
        best = None
        for grid, stride, tr in grids:
            polys = _color_polys(grid, stride, tb, use_lines, tr)
            cost = sum(poly_cost(p) for p in polys)
            if best is None or cost < best[0]:
                best = (cost, polys)
        return best

    def plan_for(order):
        later = set(order)
        ops = []
        total = 0
        for c in order:
            later.discard(c)
            cost, polys = best_polys(c, later)
            ops.append(("c", c))
            ops += [("p", p) for p in polys]
            total += 4 + cost
        return total, ops

    rest = [c for c in used if c != bg]
    head = [] if skip_bg else [bg]

    def lum(c):
        r, g, b = palette[c][:3]
        return 0.299 * r + 0.587 * g + 0.114 * b

    orders = [head + rest,                                 # крупные цвета первыми
              head + sorted(rest, key=lum, reverse=True),  # от светлого к тёмному
              head + sorted(rest, key=lum)]                # от тёмного к светлому

    # "жадный" порядок: следующим берём цвет, которому больше всего выгодно
    # быть нарисованным сейчас, а не в самом конце
    if use_lines and len(rest) <= 40:
        alone = {c: best_polys(c, ())[0] for c in rest}
        rem = set(rest)
        g = list(head)
        while rem:
            nxt = max(rem, key=lambda c: (alone[c] - best_polys(c, rem - {c})[0], counts[c]))
            g.append(nxt)
            rem.discard(nxt)
        orders.append(g)

    best = min((plan_for(o) for o in orders), key=lambda r: r[0])
    ops = best[1]
    fill = big_fill(idx, w, h, big[2] if len(big) > 2 else BIG_BRUSH) if big and use_lines and not skip_bg else None
    if fill:
        end = next((i for i in range(1, len(ops)) if ops[i][0] == "c"), len(ops))
        new = [("b", big[0]), ops[0]] + [("p", p) for p in fill[0]] + \
              [("b", big[1])] + [("p", p) for p in fill[1]]
        if estimate_steps(new) < estimate_steps(ops[:end]):
            ops = new + ops[end:]
    return ops, counts, bg


def find_missed(idx, w, h, shot):
    """Сравнивает снимок готовой картины с планом. Возвращает номера точек, на
    которых виден явно чужой цвет. Как цвета выглядят в игре, берём с самой картины."""
    px = shot.load()
    seen = [None] * (w * h)
    groups = {}
    for i, v in enumerate(idx):
        if v >= 0:
            x = min(shot.width - 1, int((i % w + 0.5) * shot.width / w))
            y = min(shot.height - 1, int((i // w + 0.5) * shot.height / h))
            seen[i] = px[x, y]
            groups.setdefault(v, []).append(seen[i])
    ref = {}
    for v, g in groups.items():
        if len(g) >= 12:
            ref[v] = tuple(sorted(c[k] for c in g)[len(g) // 2] for k in range(3))

    def dist(a, b):
        return math.sqrt(sum((m - n) ** 2 for m, n in zip(a, b)))
    cache = {}

    def wrong(v, c):
        own = dist(c, ref[v])
        return own > 45 and any(u != v and dist(c, q) < own * 0.5 for u, q in ref.items())
    bad = []
    for i, v in enumerate(idx):
        if v in ref:
            key = (v, seen[i])
            if key not in cache:
                cache[key] = wrong(*key)
            if cache[key]:
                bad.append(i)
    return bad


def build_repair(idx, w, h, bad):
    """Мазки, которые закрашивают только пропущенные точки (bad). Мазок может
    проходить и по соседним точкам того же цвета."""
    colors = {}
    for i in bad:
        colors.setdefault(idx[i], set()).add(i)
    table = bytearray(range(256))
    table[255] = 46
    ops = []
    for c in sorted(colors, key=lambda c: -len(colors[c])):
        need = colors[c]
        lid = [109 if i in need else 97 if v == c else 46 for i, v in enumerate(idx)]
        best = None
        for tr in (False, True):
            polys = _color_polys(_make_grid(lid, w, h, tr), (h if tr else w) + 1, bytes(table), True, tr)
            cost = sum(poly_cost(p) for p in polys)
            if best is None or cost < best[0]:
                best = (cost, polys)
        ops.append(("c", c))
        ops += [("p", p) for p in best[1]]
    return ops


def simulate(ops, w, h, start=None, big_size=None, big_cells=BIG_BRUSH):
    """Проверка плана без игры: рисует мазки на сетке кистью в 1 точку
    (или BIG_BRUSH точек, когда выбран размер big_size)."""
    big = False
    grid = list(start) if start else [-1] * (w * h)
    color = -1
    for op in ops:
        if op[0] == "c":
            color = op[1]
            continue
        if op[0] == "b":
            big = op[1] == big_size
            continue
        pts = op[1]
        if big:
            r = big_cells / 2
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                for cy in range(math.ceil(min(ya, yb) - r - 0.49), math.floor(max(ya, yb) + r + 0.49) + 1):
                    for cx in range(math.ceil(min(xa, xb) - r - 0.49), math.floor(max(xa, xb) + r + 0.49) + 1):
                        # клетка задета кистью; за край картинки выходить нельзя
                        full = min(xa, xb) - r <= cx - 0.5 and cx + 0.5 <= max(xa, xb) + r and \
                            min(ya, yb) - r <= cy - 0.5 and cy + 0.5 <= max(ya, yb) + r
                        touched = min(xa, xb) - r < cx + 0.5 and cx - 0.5 < max(xa, xb) + r and \
                            min(ya, yb) - r < cy + 0.5 and cy - 0.5 < max(ya, yb) + r
                        if full:
                            grid[cy * w + cx] = color
                        elif touched and not (0 <= cx < w and 0 <= cy < h):
                            raise ValueError("крупная кисть вышла за край")
            continue
        x, y = pts[0]
        grid[y * w + x] = color
        for nx, ny in pts[1:]:
            d = max(abs(nx - x), abs(ny - y))
            for i in range(1, d + 1):
                px = x + round((nx - x) * i / d)
                py = y + round((ny - y) * i / d)
                grid[py * w + px] = color
            x, y = nx, ny
    return grid


def cell_centers(p0, p1, cols, rows):
    out = []
    for r in range(rows):
        for c in range(cols):
            x = p0[0] + (c * (p1[0] - p0[0]) / (cols - 1) if cols > 1 else 0)
            y = p0[1] + (r * (p1[1] - p0[1]) / (rows - 1) if rows > 1 else 0)
            out.append((int(round(x)), int(round(y))))
    return out


def fmt_time(sec):
    sec = int(sec)
    if sec < 60:
        return "%d сек" % sec
    return "%d мин %02d сек" % (sec // 60, sec % 60)


# --------------------------------------------------------------------------
#  Панель кисти в Rust: где ползунки и что на них стоит
# --------------------------------------------------------------------------
BRUSH_SPACING = 0.14
BRUSH_MAX = 100.0     # правый конец ползунка "Размер"


MAX_WIDTH = 512
PROBE_SIZE = 20       # размер пробного квадрата, которым измеряем холст


def auto_brush_size(width, tex, cell_px=None):
    """Размер кисти: одна точка картинки на холсте + небольшой нахлёст.
    Мышка ходит по целым пикселям, поэтому соседние ряды бывают чуть дальше
    друг от друга - на мелкой сетке нахлёст нужен больше, иначе будут щели.
    Запас - ещё 1 пиксель, но не больше 1.75 точки, чтобы не портить соседние."""
    k = 1.15
    if cell_px:
        k = min(1.75, max(k, (math.ceil(cell_px) + 1) / cell_px))
    return round(min(BRUSH_MAX, max(1.0, k * tex / max(1, width))), 2)


def measure_square(before, after):
    """Размер (в пикселях) квадрата, который появился между двумя снимками, или None."""
    w, h = before.size
    a, b = before.load(), after.load()
    cols, rows = [0] * w, [0] * h
    diff = [[sum(abs(i - j) for i, j in zip(a[x, y], b[x, y])) for x in range(w)] for y in range(h)]
    # край квадрата размыт, поэтому границу берём на половине силы изменения
    limit = max(90, diff[h // 2][w // 2] * 0.5)
    for y in range(h):
        for x in range(w):
            if diff[y][x] > limit:
                cols[x] += 1
                rows[y] += 1

    def typical(v):
        v = sorted(n for n in v if n > max(v) * 0.5)
        return v[len(v) // 2] if v else 0
    pw, ph = typical(rows), typical(cols)
    if min(pw, ph) < 6 or max(pw, ph) > 1.4 * min(pw, ph) or max(pw, ph) > 0.9 * min(w, h):
        return None
    return pw, ph


def grab_screen(box):
    try:
        return ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
    except TypeError:
        return ImageGrab.grab(bbox=box).convert("RGB")


def is_backdrop(c):
    """Похоже ли на тёмный фон вокруг таблички в окне рисования."""
    r, g, b = c
    return max(c) < 80 and r >= g - 2 and g >= b - 2 and r - b < 32


def sign_is_bigger(canvas, grab=grab_screen):
    """Видно ли, что табличка на экране заметно больше отмеченной области."""
    x0, y0, x1, y1 = canvas
    dx, dy = (x1 - x0) * 0.08, (y1 - y0) * 0.08
    box = (int(x0 - dx) - 2, int(y0 - dy) - 2, int(x1 + dx) + 3, int(y1 + dy) + 3)
    im = grab(box)

    def outside(pts):
        return all(not is_backdrop(im.getpixel((int(x) - box[0], int(y) - box[1]))) for x, y in pts)
    xs = [x0 + (x1 - x0) * t for t in (0.2, 0.4, 0.6, 0.8)]
    ys = [y0 + (y1 - y0) * t for t in (0.2, 0.4, 0.6, 0.8)]
    sides = [outside([(x, y0 - dy) for x in xs]), outside([(x, y1 + dy) for x in xs]),
             outside([(x0 - dx, y) for y in ys]), outside([(x1 + dx, y) for y in ys])]
    return sum(sides) >= 2


def _flat_rect(im, x, y):
    """Границы одноцветной клетки вокруг точки."""
    c = im.getpixel((x, y))

    def same(px, py):
        return 0 <= px < im.width and 0 <= py < im.height and \
            all(abs(a - b) < 40 for a, b in zip(im.getpixel((px, py)), c))
    l = r = x
    t = b = y
    while same(l - 1, y):
        l -= 1
    while same(r + 1, y):
        r += 1
    while same(x, t - 1):
        t -= 1
    while same(x, b + 1):
        b += 1
    return l, t, r, b


class BrushPanel:
    """Координаты панели считаются от палитры: верхняя правая клетка - белая,
    нижняя правая - светло-красная, остальное стоит на постоянном расстоянии."""
    ROWS = {"size": -165, "spacing": -128, "opacity": -91}

    def __init__(self, p0, p1, grab=grab_screen):
        self.grab = grab
        w, h = p1[0] - p0[0], p1[1] - p0[1]
        box = (int(p1[0] - w * 0.3), int(p0[1] - h * 0.1), int(p1[0] + w * 0.4), int(p1[1] + h * 0.1))
        im = grab(box)
        top = _flat_rect(im, p1[0] - box[0], p0[1] - box[1])
        bot = _flat_rect(im, p1[0] - box[0], p1[1] - box[1])
        k = self.k = (bot[3] - top[1]) / 550.0
        self.right, self.top = box[0] + top[2], box[1] + top[1]
        cell = (top[2] - top[0]) / 82.0
        self.ok = k > 0.3 and abs(cell / k - 1) < 0.12
        if self.ok:
            self.ok = all(self._is_track(n) for n in ("size", "spacing"))

    def at(self, dx, dy):
        return self.right + dx * self.k, self.top + dy * self.k

    def row(self, name):
        x0, y = self.at(-218, self.ROWS[name])
        x1, _ = self.at(-52.5, 0)
        return int(round(x0)), int(round(x1)), int(round(y))

    def field(self, name):
        return self.at(-25, self.ROWS[name])

    def icon(self):
        return self.at(-169, -210)

    def _line(self, name):
        x0, x1, y = self.row(name)
        im = self.grab((x0, y, x1, y + 1))
        return [im.getpixel((i, 0)) for i in range(im.width)]

    def _is_track(self, name):
        # полоса ползунка зеленоватая по всей длине
        px = self._line(name)
        good = sum(1 for r, g, b in px if g > 55 and g > r and g > b + 15)
        return good > len(px) * 0.85

    def fill(self, name):
        """Какая часть ползунка закрашена: 0..1."""
        px = self._line(name)
        n = 0
        for i, (r, g, b) in enumerate(px):
            if g > 108 and g > b + 30:
                n = i + 1
        return n / max(1, len(px))

    def is_square(self):
        x, y = self.at(-182, -210)
        x, y = int(round(x)), int(round(y))
        r, g, b = self.grab((x, y, x + 1, y + 1)).getpixel((0, 0))
        return g > 110 and g > r + 25 and g > b + 40


# --------------------------------------------------------------------------
#  Рисование (в отдельном потоке)
# --------------------------------------------------------------------------
class StopPainting(Exception):
    pass


class PausePainting(Exception):
    pass


class PaintJob(threading.Thread):
    def __init__(self, ops, start, cal, w, h, delay, stop_event, is_test=False, brush=None,
                 measure=False, inspect=False, repair=0):
        super().__init__(daemon=True)
        self.brush = brush      # размер кисти или None - не трогать настройки в игре
        self.inspect = inspect  # в конце снять картину, чтобы найти пропуски
        self.repair = repair    # какой по счёту проход дорисовки (0 - обычное рисование)
        self.shot = None
        self.measure = measure  # не рисовать, а только измерить холст
        self.tex = None
        self.setting_up = False
        self.panel = None
        self.typed = True
        self.pause_event = threading.Event()
        self.paused = False
        self.pause_text = ""
        self.idle = 0.0         # сколько времени ушло на паузы и настройку кисти
        self.chunk = CHUNK
        self.cost = [0]         # сколько шагов сделано к началу каждого мазка
        for op in ops:
            self.cost.append(self.cost[-1] + op_cost(op))
        self.ops, self.pos, self.start_pos = ops, start, start
        self.cal, self.w, self.h = cal, w, h
        self.delay = delay
        self.stop_event = stop_event
        self.is_test = is_test
        self.finished = False
        self.completed = False
        self.reason = ""
        self.reason_ok = ""
        self.expect = None
        self.is_down = False
        self.t0 = time.time()
        x0, y0, x1, y1 = cal["canvas"]
        self.cx0, self.cy0 = x0, y0
        self.sx, self.sy = (x1 - x0) / w, (y1 - y0) / h
        self.cells = cell_centers(cal["p0"], cal["p1"], cal["cols"], cal["rows"])

    def scr(self, x, y):
        return self.cx0 + (x + 0.5) * self.sx, self.cy0 + (y + 0.5) * self.sy

    def wait(self, k=1.0):
        time.sleep(self.delay * k)

    def check(self):
        if self.stop_event.is_set():
            raise StopPainting("Остановлено (F10). Можно нажать «Продолжить».")
        if self.pause_event.is_set():
            raise PausePainting("Пауза.")
        if self.expect is not None:
            cx, cy = cursor_pos()
            if abs(cx - self.expect[0]) > MOVE_TOLERANCE or abs(cy - self.expect[1]) > MOVE_TOLERANCE:
                raise PausePainting("Пауза: ты сдвинул мышку.")

    def move(self, x, y):
        self.check()
        x, y = int(round(x)), int(round(y))
        mouse_move(x, y)
        self.expect = (x, y)
        self.wait()

    def down(self):
        mouse_down()
        self.is_down = True
        self.wait()

    def up(self, k=1.0):
        mouse_up()
        self.is_down = False
        self.wait(k)

    def pick(self, ci):
        x, y = self.cells[ci]
        self.move(x, y)
        self.down()
        self.up(2.0)

    def stroke(self, pts):
        x, y = pts[0]
        self.move(*self.scr(x, y))
        self.down()
        for nx, ny in pts[1:]:
            d = max(abs(nx - x), abs(ny - y))
            steps = max(1, math.ceil(d / self.chunk))
            for i in range(1, steps + 1):
                self.move(*self.scr(x + (nx - x) * i / steps, y + (ny - y) * i / steps))
            x, y = nx, ny
        self.up()

    # ---------- настройка кисти в игре ----------
    def click(self, x, y):
        self.move(x, y)
        time.sleep(0.05)
        self.down()
        time.sleep(0.05)
        self.up()
        time.sleep(0.08)

    def type_value(self, panel, name, value):
        self.click(*panel.field(name))
        self.check()
        select_all()
        time.sleep(0.05)
        type_text("%.2f" % value)
        time.sleep(0.05)
        self.click(*panel.icon())     # клик мимо поля - игра принимает число
        time.sleep(0.12)

    def slide_value(self, panel, name, part):
        x0, x1, y = panel.row(name)
        x = x0 + part * (x1 - x0)
        self.move((x0 + x1) / 2, y)
        self.down()
        self.move(x + 12 * panel.k if part >= 1 else x, y)
        time.sleep(0.05)
        self.up()
        self.move(*panel.icon())
        time.sleep(0.12)

    def setup_brush(self, size):
        hint = " Выставь кисть сам и сними галочку «Сам настраивать кисть»."
        panel = BrushPanel(self.cal["p0"], self.cal["p1"])
        if not panel.ok:
            raise StopPainting("Не нашёл на экране ползунки кисти. Открой табличку в Rust и настрой "
                               "палитру заново (шаг 2)." + hint)
        if not panel.is_square():
            self.click(*panel.icon())
            time.sleep(0.15)
            if not panel.is_square():
                raise StopPainting("Не получилось выбрать квадратную кисть." + hint)
        # проверяем, принимает ли поле числа: вводим 40 и смотрим на полоску
        self.type_value(panel, "size", 40)
        self.panel = panel
        self.typed = abs(panel.fill("size") - 0.394) < 0.04
        self.set_value("spacing", BRUSH_SPACING, 0.133)
        self.set_value("opacity", 1.0, 1.0)
        self.set_size(size)

    def set_size(self, size):
        self.set_value("size", size, (size - 1) / (BRUSH_MAX - 1))

    def set_value(self, name, value, part):
        panel = self.panel
        if self.typed:
            self.type_value(panel, name, value)
        if not self.typed or abs(panel.fill(name) - part) > 0.03:
            self.slide_value(panel, name, part)
        if abs(panel.fill(name) - part) > 0.03:
            names = {"size": "размер", "spacing": "интервал", "opacity": "прозрачность"}
            raise StopPainting("Не получилось поставить %s: нужно %.2f. Выставь кисть сам и сними "
                               "галочку «Сам настраивать кисть»." % (names[name], value))

    def take_shot(self):
        """Убираем мышку с таблички и снимаем готовую картину."""
        try:
            mouse_move(*(int(round(v)) for v in self.panel.icon()))
            time.sleep(0.35)
            self.shot = grab_screen(tuple(int(v) for v in self.cal["canvas"]))
        except Exception:
            self.shot = None

    def measure_canvas(self):
        """Ставим один квадрат известного размера посередине и смотрим, какой он
        на экране. Так узнаём, сколько точек холста в отмеченной области."""
        x0, y0, x1, y1 = self.cal["canvas"]
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        r = int(max(x1 - x0, y1 - y0) * 0.25)
        box = (cx - r, cy - r, cx + r, cy + r)
        before = grab_screen(box)       # мышка сейчас на панели и не мешает
        mid = before.resize((9, 9)).getpixel((4, 4))
        pal = self.cal["palette"]
        self.pick(max(range(len(pal)), key=lambda i: sum((a - b) ** 2 for a, b in zip(pal[i], mid))))
        self.click(cx, cy)
        self.move(*self.panel.icon())
        time.sleep(0.25)
        self.check()
        got = measure_square(before, grab_screen(box))
        if got:
            self.tex = int(round(PROBE_SIZE * (x1 - x0) / min(got)))

    def last(self, kind):
        """Последний выбранный цвет ("c") или размер кисти ("b") до текущего места."""
        for j in range(min(self.pos, len(self.ops)) - 1, -1, -1):
            if self.ops[j][0] == kind:
                return self.ops[j][1]
        return None

    def prepare(self):
        """Перед стартом и после каждой паузы: ставим кисть и текущий цвет."""
        t = time.time()
        if self.brush:
            self.setting_up = True
            self.setup_brush(self.last("b") or self.brush)
            if self.measure:
                self.measure_canvas()
            self.setting_up = False
        ci = self.last("c")
        if ci is not None:
            self.pick(ci)
        self.idle += time.time() - t

    def hold(self, text):
        """Пауза: отпускаем мышь и ждём F8 / F9."""
        if self.is_down:
            mouse_up()
            self.is_down = False
        t = time.time()
        self.setting_up = False
        self.expect = None
        self.pause_event.clear()
        self.pause_text = text
        self.paused = True
        while self.paused:
            if self.stop_event.is_set():
                raise StopPainting("Остановлено (F10). Можно нажать «Продолжить».")
            time.sleep(0.03)
        self.idle += time.time() - t

    def eta(self):
        done = self.cost[self.pos] - self.cost[self.start_pos]
        left = self.cost[-1] - self.cost[self.pos]
        step = self.delay
        if done > 150:
            step = max(step, (time.time() - self.t0 - self.idle) / done)
        return left * step

    def run(self):
        ops = self.ops
        ready = False
        try:
            while not ready or self.pos < len(ops):
                try:
                    if not ready:
                        self.prepare()
                        ready = True
                        continue
                    op = ops[self.pos]
                    if op[0] == "c":
                        self.pick(op[1])
                    elif op[0] == "b":
                        if self.brush:
                            self.set_size(op[1])
                    else:
                        self.stroke(op[1])
                    self.pos += 1
                except PausePainting as e:
                    self.hold(str(e))
                    ready = False
            self.completed = True
            if self.inspect:
                self.take_shot()
            self.reason = self.reason_ok or (
                "Готово! Проба закончена." if self.is_test else "Готово! Картина нарисована.")
        except StopPainting as e:
            self.reason = str(e)
        except Exception as e:
            self.reason = "Ошибка: %s" % e
        finally:
            if self.is_down:
                mouse_up()
            self.finished = True


# --------------------------------------------------------------------------
#  Окно обрезки картинки
# --------------------------------------------------------------------------
class CropDialog:
    """Выделяешь мышкой кусок картинки, который надо нарисовать."""
    MAXW, MAXH = 640, 480

    def __init__(self, app, src, ratio, crop):
        self.app, self.src, self.ratio = app, src, ratio
        top = self.top = tk.Toplevel(app.root)
        top.title("Обрезать картинку")
        top.resizable(False, False)
        top.transient(app.root)
        top.grab_set()

        k = self.k = min(self.MAXW / src.width, self.MAXH / src.height)
        self.dw, self.dh = max(1, int(src.width * k)), max(1, int(src.height * k))
        self._img = ImageTk.PhotoImage(src.convert("RGB").resize((self.dw, self.dh), LANCZOS))
        hint = "Зажми левую кнопку мыши и выдели кусок, который хочешь нарисовать."
        if ratio:
            hint += "\nРамка сама держит форму таблички."
        ttk.Label(top, text=hint, padding=6).grid(row=0, column=0, columnspan=3, sticky="w")
        self.cv = tk.Canvas(top, width=self.dw, height=self.dh, highlightthickness=0, cursor="crosshair")
        self.cv.grid(row=1, column=0, columnspan=3, padx=6)
        self.cv.create_image(0, 0, image=self._img, anchor="nw")
        self.rect = None
        self.sel = None
        if crop:
            l, t, r, b = crop
            self.set_sel(l * k, t * k, r * k, b * k)
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_drag)
        ttk.Button(top, text="Обрезать", command=self.ok).grid(row=2, column=0, pady=6)
        ttk.Button(top, text="Вся картинка", command=self.reset).grid(row=2, column=1, pady=6)
        ttk.Button(top, text="Отмена", command=top.destroy).grid(row=2, column=2, pady=6)

    def set_sel(self, x0, y0, x1, y1):
        self.sel = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if self.rect:
            self.cv.delete(self.rect)
        self.rect = self.cv.create_rectangle(*self.sel, outline="#ff3030", width=2, dash=(5, 3))

    def on_press(self, e):
        self.x0, self.y0 = min(max(e.x, 0), self.dw), min(max(e.y, 0), self.dh)

    def on_drag(self, e):
        x, y = min(max(e.x, 0), self.dw), min(max(e.y, 0), self.dh)
        dx, dy = x - self.x0, y - self.y0
        if self.ratio:
            sx, sy = (1 if dx >= 0 else -1), (1 if dy >= 0 else -1)
            maxw = self.dw - self.x0 if sx > 0 else self.x0
            maxh = self.dh - self.y0 if sy > 0 else self.y0
            ww = max(abs(dx), abs(dy) * self.ratio)
            ww = min(ww, maxw, maxh * self.ratio)
            dx, dy = sx * ww, sy * ww / self.ratio
        self.set_sel(self.x0, self.y0, self.x0 + dx, self.y0 + dy)

    def ok(self):
        if self.sel and self.sel[2] - self.sel[0] > 3 and self.sel[3] - self.sel[1] > 3:
            k = self.k
            l, t, r, b = self.sel
            self.app.set_crop((int(l / k), int(t / k),
                               min(self.src.width, int(math.ceil(r / k))),
                               min(self.src.height, int(math.ceil(b / k)))))
        self.top.destroy()

    def reset(self):
        self.app.set_crop(None)
        self.top.destroy()


# --------------------------------------------------------------------------
#  Окно программы
# --------------------------------------------------------------------------
CAL_STEPS = [
    "ЛЕВЫЙ ВЕРХНИЙ угол области рисования",
    "ПРАВЫЙ НИЖНИЙ угол области рисования",
    "центр ПЕРВОЙ клетки палитры (левый верхний цвет)",
    "центр ПОСЛЕДНЕЙ клетки палитры (правый нижний цвет)",
]
BG_FILL = "залить одним движением"
BG_SKIP = "не рисовать (табличка уже закрашена)"


class App:
    def __init__(self, root):
        self.root = root
        root.title("Rust Painter - рисование на табличках")
        root.resizable(False, False)

        self.cfg = self.load_settings()
        self.src = None
        self.crop = None
        self.ops = []
        self.counts = []
        self.bg = -1
        self.gw = self.gh = 0
        self.job = None
        self.stop_event = threading.Event()
        self.resume_pos = 0
        self.plan_key = None
        self.idx = []
        self.size_ok = None     # табличка, про размер которой уже предупредили
        self.saved_at = 0
        self.armed = None
        self.cal_step = None
        self.cal_pts = []
        self.prev_keys = {VK_F8: False, VK_F9: False, VK_F10: False}
        self._after_id = None
        self._tkimg = None

        g = self.cfg.get
        self.v_cols = tk.IntVar(value=g("cols", 4))
        self.v_rows = tk.IntVar(value=g("rows", 16))
        self.v_width = tk.IntVar(value=g("width", 64))
        self.v_delay = tk.IntVar(value=g("delay", 25))
        self.v_dither = tk.BooleanVar(value=g("dither", False))
        self.v_lines = tk.BooleanVar(value=g("lines", True))
        self.v_bg = tk.StringVar(value=BG_SKIP if g("skip_bg", False) else BG_FILL)
        self.v_contain = tk.BooleanVar(value=g("contain", False))
        self.v_clean = tk.BooleanVar(value=g("clean", False))
        self.v_maxc = tk.IntVar(value=g("max_colors", 0))
        self.v_auto = tk.BooleanVar(value=g("auto_brush", True))
        self.v_brush = tk.StringVar(value=str(g("brush", 0)))
        self.v_tex = tk.IntVar(value=g("tex", 256))

        self.build_ui()
        for v in (self.v_width, self.v_delay, self.v_dither, self.v_lines, self.v_bg,
                  self.v_contain, self.v_clean, self.v_maxc, self.v_auto, self.v_brush, self.v_tex):
            v.trace_add("write", lambda *a: self.schedule_rebuild())

        if self.cfg.get("palette"):
            self.draw_palette()
            self.l_cal.config(text="Настройка загружена с прошлого раза. "
                                   "Если табличка другого размера - настрой заново.")
        if not IS_WIN:
            self.set_status("Эта программа работает только на Windows.", "#c00")
        self.l_brush.config(text=self.brush_hint())
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.load_progress()
        root.after(20, self.tick)

    # ---------- интерфейс ----------
    def build_ui(self):
        top = ttk.Frame(self.root, padding=8)
        top.grid()
        P = dict(padx=4, pady=3)

        f1 = ttk.LabelFrame(top, text="1. Картинка", padding=6)
        f1.grid(row=0, column=0, sticky="we", **P)
        ttk.Button(f1, text="Открыть картинку…", command=self.open_image).grid(row=0, column=0)
        ttk.Button(f1, text="Обрезать…", command=self.open_crop).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(f1, text="Повернуть", command=self.rotate).grid(row=0, column=2, padx=(6, 0))
        self.l_file = ttk.Label(f1, text="не выбрана", width=24)
        self.l_file.grid(row=0, column=3, padx=6)

        f2 = ttk.LabelFrame(top, text="2. Где табличка и палитра", padding=6)
        f2.grid(row=1, column=0, sticky="we", **P)
        ttk.Label(f2, text="Палитра: столбцов").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(f2, from_=1, to=16, width=4, textvariable=self.v_cols).grid(row=0, column=1)
        ttk.Label(f2, text="строк").grid(row=0, column=2, padx=(8, 0))
        ttk.Spinbox(f2, from_=1, to=64, width=4, textvariable=self.v_rows).grid(row=0, column=3)
        ttk.Button(f2, text="Настроить (кнопкой F9)", command=self.start_calibration).grid(
            row=0, column=4, padx=(12, 0))
        self.l_cal = ttk.Label(f2, text="Ещё не настроено.", wraplength=440, justify="left")
        self.l_cal.grid(row=1, column=0, columnspan=5, sticky="w", pady=(4, 2))
        self.c_pal = tk.Canvas(f2, width=440, height=22, highlightthickness=0, bg="#2b2b2b")
        self.c_pal.grid(row=2, column=0, columnspan=5, sticky="w")

        f3 = ttk.LabelFrame(top, text="3. Настройки", padding=6)
        f3.grid(row=2, column=0, sticky="we", **P)
        ttk.Label(f3, text="Ширина (точек):").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(f3, from_=8, to=MAX_WIDTH, width=5, textvariable=self.v_width).grid(row=0, column=1, sticky="w")
        self.l_grid = ttk.Label(f3, text="")
        self.l_grid.grid(row=0, column=2, sticky="w", padx=6)
        ttk.Label(f3, text="Задержка (мс):").grid(row=1, column=0, sticky="w")
        ttk.Spinbox(f3, from_=5, to=300, width=5, textvariable=self.v_delay).grid(row=1, column=1, sticky="w")
        ttk.Label(f3, text="меньше = быстрее; если точки пропадают - увеличь").grid(
            row=1, column=2, sticky="w", padx=6)
        ttk.Label(f3, text="Цветов не больше:").grid(row=2, column=0, sticky="w")
        ttk.Spinbox(f3, from_=0, to=64, width=5, textvariable=self.v_maxc).grid(row=2, column=1, sticky="w")
        ttk.Label(f3, text="0 = все; меньше цветов = быстрее").grid(row=2, column=2, sticky="w", padx=6)
        ttk.Label(f3, text="Фон:").grid(row=3, column=0, sticky="w")
        ttk.Combobox(f3, textvariable=self.v_bg, values=(BG_FILL, BG_SKIP), state="readonly",
                     width=36).grid(row=3, column=1, columnspan=2, sticky="w")
        ttk.Checkbutton(f3, text="Рисовать мазками (намного быстрее)", variable=self.v_lines).grid(
            row=4, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(f3, text="Убрать одиночные точки (быстрее, чуть проще картинка)",
                        variable=self.v_clean).grid(row=5, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(f3, text="Сглаживание цветов (дизеринг) - красивее для фото, но дольше",
                        variable=self.v_dither).grid(row=6, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(f3, text="Не обрезать картинку (вписать целиком)", variable=self.v_contain).grid(
            row=7, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(f3, text="Сам настраивать кисть в Rust (квадрат, размер, интервал, прозрачность)",
                        variable=self.v_auto).grid(row=8, column=0, columnspan=3, sticky="w")
        fb = ttk.Frame(f3)
        fb.grid(row=9, column=0, columnspan=3, sticky="w", padx=(18, 0))
        ttk.Label(fb, text="Размер кисти:").grid(row=0, column=0)
        ttk.Spinbox(fb, from_=0, to=100, increment=0.1, width=5, textvariable=self.v_brush).grid(
            row=0, column=1, padx=4)
        self.l_brush = ttk.Label(fb, text="")
        self.l_brush.grid(row=0, column=2)
        ttk.Label(fb, text="Холст (измерю сам):").grid(row=0, column=3, padx=(10, 0))
        ttk.Combobox(fb, textvariable=self.v_tex, values=(64, 128, 256, 512, 1024), width=5).grid(
            row=0, column=4, padx=4)

        f4 = ttk.LabelFrame(top, text="Как получится", padding=6)
        f4.grid(row=3, column=0, sticky="we", **P)
        self.c_prev = tk.Canvas(f4, width=440, height=250, highlightthickness=0, bg="#2b2b2b")
        self.c_prev.grid(row=0, column=0)
        self.l_info = ttk.Label(f4, text="", wraplength=440, justify="left")
        self.l_info.grid(row=1, column=0, sticky="w", pady=(4, 0))

        f5 = ttk.Frame(top)
        f5.grid(row=4, column=0, sticky="we", **P)
        ttk.Button(f5, text="Проба кисти", command=lambda: self.arm("test")).grid(row=0, column=0)
        ttk.Button(f5, text="▶ Рисовать", command=lambda: self.arm("paint")).grid(row=0, column=1, padx=6)
        ttk.Button(f5, text="Продолжить", command=lambda: self.arm("resume")).grid(row=0, column=2)
        self.pb = ttk.Progressbar(top, length=450, maximum=100)
        self.pb.grid(row=5, column=0, **P)
        self.l_status = tk.Label(top, text="Открой картинку и настрой табличку.", wraplength=450,
                                 justify="left", fg="#1a7f37", font=("Segoe UI", 10, "bold"))
        self.l_status.grid(row=6, column=0, sticky="w", **P)
        ttk.Label(top, text="F9 - старт / запомнить точку      F8 - пауза (или дёрни мышку)      F10 - стоп",
                  foreground="#666").grid(row=7, column=0, sticky="w", **P)

    def set_status(self, text, color="#1a7f37"):
        self.l_status.config(text=text, fg=color)

    # ---------- настройки ----------
    def load_settings(self):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_settings(self):
        try:
            self.cfg.update(width=self.iv(self.v_width, 64), delay=self.iv(self.v_delay, 25),
                            dither=self.v_dither.get(), lines=self.v_lines.get(),
                            skip_bg=self.v_bg.get() == BG_SKIP, contain=self.v_contain.get(),
                            clean=self.v_clean.get(), max_colors=self.iv(self.v_maxc, 0),
                            auto_brush=self.v_auto.get(), brush=self.manual_brush(),
                            tex=self.iv(self.v_tex, 256))
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ---------- недорисованная картина ----------
    def save_progress(self, pos):
        self.saved_at = time.time()
        try:
            tmp = PROGRESS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(ops=self.ops, gw=self.gw, gh=self.gh, pos=pos, chunk=CHUNK, idx=self.idx,
                               name=self.l_file.cget("text")), f, ensure_ascii=False)
            os.replace(tmp, PROGRESS_FILE)
        except Exception:
            pass

    def load_progress(self):
        global CHUNK
        try:
            with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            if not (0 < d["pos"] < len(d["ops"]) and d["gw"] > 0 and d["gh"] > 0):
                return
            self.ops, self.gw, self.gh, self.resume_pos = d["ops"], d["gw"], d["gh"], d["pos"]
            CHUNK = max(8, int(d["chunk"]))
            self.idx = d.get("idx") or []
            self.l_file.config(text=d["name"])
        except Exception:
            return
        total = estimate_steps(self.ops)
        part = 100 * estimate_steps(self.ops[:self.resume_pos]) / total
        self.pb["value"] = part
        self.l_info.config(text="Недорисованная картина: готово %d%%. Открой ту же табличку и нажми "
                                "«Продолжить». Если откроешь другую картинку, начнётся новая." % part)
        self.set_status("Есть недорисованная картина. «Продолжить» → F9 в Rust.", "#b35900")

    @staticmethod
    def iv(var, default):
        try:
            return int(var.get())
        except Exception:
            return default

    def manual_brush(self):
        try:
            return max(0.0, min(100.0, float(self.v_brush.get().replace(",", "."))))
        except ValueError:
            return 0

    def brush_hint(self):
        v, auto = self.manual_brush(), self.brush_size(auto=True)
        if 1 <= v < auto * 0.95:
            return "мало, будут щели! Нужно %.2f (впиши 0)" % auto
        return "0 = сам (сейчас %.2f)" % self.brush_size()

    def brush_size(self, width=None, auto=False):
        """Какой размер поставить в игре: свой или посчитанный."""
        v = self.manual_brush()
        if v >= 1 and not auto:
            return v
        cell = None
        if "canvas" in self.cfg:
            width = width or self.grid_size()[0]
            cell = (self.cfg["canvas"][2] - self.cfg["canvas"][0]) / width
        width = width or max(8, self.iv(self.v_width, 64))
        return auto_brush_size(width, max(16, self.iv(self.v_tex, 256)), cell)

    # ---------- картинка ----------
    def open_image(self):
        path = filedialog.askopenfilename(
            title="Выбери картинку",
            filetypes=[("Картинки", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            im = Image.open(path)
            im = ImageOps.exif_transpose(im)
            self.src = im.convert("RGBA")
        except Exception as e:
            messagebox.showerror("Rust Painter", "Не получилось открыть картинку:\n%s" % e)
            return
        self.crop = None
        self.plan_key = None
        self.l_file.config(text=os.path.basename(path))
        self.rebuild()

    def open_crop(self):
        if self.src is None:
            messagebox.showinfo("Rust Painter", "Сначала открой картинку.")
            return
        if self.job:
            return
        ratio = None
        if "canvas" in self.cfg and not self.v_contain.get():
            x0, y0, x1, y1 = self.cfg["canvas"]
            ratio = (x1 - x0) / max(1, (y1 - y0))
        CropDialog(self, self.src, ratio, self.crop)

    def rotate(self):
        if self.src is None or self.job:
            return
        self.src = self.src.transpose(Image.ROTATE_270)     # на 90 градусов по часовой
        self.crop = None
        self.plan_key = None
        self.rebuild()

    def set_crop(self, box):
        self.crop = box
        self.rebuild()

    def source(self):
        return self.src.crop(self.crop) if self.crop else self.src

    # ---------- настройка таблички и палитры ----------
    def start_calibration(self):
        if not IS_WIN:
            messagebox.showinfo("Rust Painter", "Работает только на Windows.")
            return
        if self.job:
            return
        self.armed = None
        self.cal_step = 0
        self.cal_pts = []
        text = ("Открой табличку в Rust. Наводи мышку и жми F9 по очереди:\n"
                + "\n".join("%d) %s" % (i + 1, s) for i, s in enumerate(CAL_STEPS))
                + "\nПосле каждой точки будет писк. F10 - отмена.")
        self.l_cal.config(text=text)
        self.set_status("Жду F9: " + CAL_STEPS[0], "#b35900")

    def capture_point(self):
        self.cal_pts.append(cursor_pos())
        self.cal_step += 1
        beep(700 + self.cal_step * 150, 90)
        if self.cal_step < 4:
            self.set_status("Запомнил. Теперь: " + CAL_STEPS[self.cal_step] + " → F9", "#b35900")
            return
        (ax, ay), (bx, by), p0, p1 = self.cal_pts
        self.cal_step = None
        canvas = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
        if canvas[2] - canvas[0] < 10 or canvas[3] - canvas[1] < 10:
            self.set_status("Табличка получилась слишком маленькой. Настрой ещё раз.", "#c00")
            return
        self.cfg.update(canvas=list(canvas), p0=list(p0), p1=list(p1),
                        cols=max(1, self.iv(self.v_cols, 4)), rows=max(1, self.iv(self.v_rows, 16)))
        # убираем мышку с палитры, чтобы подсветка клетки не испортила цвет
        mouse_move((canvas[0] + canvas[2]) // 2, (canvas[1] + canvas[3]) // 2)
        self.root.after(400, self.sample_palette)

    def sample_palette(self):
        cfg = self.cfg
        cells = cell_centers(cfg["p0"], cfg["p1"], cfg["cols"], cfg["rows"])
        xs = [c[0] for c in cells]
        ys = [c[1] for c in cells]
        pad = 3
        box = (min(xs) - pad, min(ys) - pad, max(xs) + pad + 1, max(ys) + pad + 1)
        try:
            shot = ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
        except TypeError:
            shot = ImageGrab.grab(bbox=box).convert("RGB")
        except Exception as e:
            self.set_status("Не получилось снять экран: %s" % e, "#c00")
            return
        pal = []
        for x, y in cells:
            lx, ly = x - box[0], y - box[1]
            rs = gs = bs = cnt = 0
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    px, py = lx + dx, ly + dy
                    if 0 <= px < shot.width and 0 <= py < shot.height:
                        r, g, b = shot.getpixel((px, py))
                        rs += r
                        gs += g
                        bs += b
                        cnt += 1
            cnt = max(cnt, 1)
            pal.append([rs // cnt, gs // cnt, bs // cnt])
        cfg["palette"] = pal
        self.save_settings()
        self.draw_palette()
        spread = max(max(c) for c in pal) - min(min(c) for c in pal)
        if spread < 40:
            self.l_cal.config(text="Цвета палитры почти одинаковые - похоже, снимок экрана не удался. "
                                   "Переключи Rust в режим «окно без рамки» и настрой заново.")
            self.set_status("Проверь палитру!", "#c00")
        else:
            self.l_cal.config(text="Готово! Сверху - цвета, которые программа увидела в палитре. "
                                   "Если они похожи на палитру в игре - всё правильно.")
            self.set_status("Табличка и палитра настроены.")
        beep(1200, 80)
        beep(1500, 120)
        if self.resume_pos > 0:     # табличку настроили заново посреди картины - прогресс не теряем
            self.set_status("Настроено. Можно нажать «Продолжить», картина продолжится с того же места.")
        else:
            self.rebuild()

    def draw_palette(self):
        self.c_pal.delete("all")
        pal = self.cfg.get("palette") or []
        per_row = 32
        size = 13
        rows = max(1, math.ceil(len(pal) / per_row))
        self.c_pal.config(height=rows * size + 2)
        for i, c in enumerate(pal):
            x = (i % per_row) * size + 1
            y = (i // per_row) * size + 1
            self.c_pal.create_rectangle(x, y, x + size - 1, y + size - 1,
                                        fill="#%02x%02x%02x" % tuple(c), outline="")

    # ---------- пересчёт плана ----------
    def schedule_rebuild(self):
        if self._after_id:
            self.root.after_cancel(self._after_id)
        self._after_id = self.root.after(250, self.rebuild)

    def grid_size(self):
        x0, y0, x1, y1 = self.cfg["canvas"]
        # точка картинки меньше 2 пикселей экрана уже не получится
        w = min(MAX_WIDTH, max(8, (x1 - x0) // 2), max(8, self.iv(self.v_width, 64)))
        h = max(1, round(w * (y1 - y0) / max(1, (x1 - x0))))
        return w, h

    def rebuild(self):
        self._after_id = None
        if self.job:
            return
        self.save_settings()
        self.l_brush.config(text=self.brush_hint())
        if self.src is None:
            return
        pal = self.cfg.get("palette")
        if not pal or "canvas" not in self.cfg:
            self.c_prev.delete("all")
            self.show_preview(self.source())
            self.l_info.config(text="Это просто картинка. Настрой табличку - и тут будет видно, как она получится.")
            return
        w, h = self.grid_size()
        skip = self.v_bg.get() == BG_SKIP
        big = None
        if self.v_auto.get():
            small = self.brush_size(w)
            cell = max(16, self.iv(self.v_tex, 256)) / w
            cells = min(BIG_BRUSH, BRUSH_MAX / cell)
            big = (round(cells * cell, 2), small, cells)
            if big[0] < small * 2:
                big = None
        key = repr((id(self.src), self.cfg["canvas"], self.crop, w, h, pal, skip, big, self.v_contain.get(), self.v_dither.get(),
                    self.iv(self.v_maxc, 0), self.v_clean.get(), self.v_lines.get()))
        if key == self.plan_key and self.ops:
            self.show_info()        # поменялась только задержка - план и прогресс те же
            return
        self.c_prev.delete("all")
        self.ops = []
        self.resume_pos = 0
        self.pb["value"] = 0
        self.l_info.config(text="Считаю…")
        self.root.update_idletasks()
        self.gw, self.gh = w, h
        more = "  (больше тут нельзя)" if self.iv(self.v_width, 64) > w else ""
        self.l_grid.config(text="→ сетка %d × %d точек%s" % (w, h, more))
        x0, y0, x1, y1 = self.cfg["canvas"]
        set_chunk((x1 - x0) / w)
        img = prepare_image(self.source(), w, h, self.v_contain.get())
        idx = quantize(img, pal, self.v_dither.get(), self.iv(self.v_maxc, 0), self.v_clean.get())
        self.ops, self.counts, self.bg = build_plan(idx, w, h, pal, self.v_lines.get(), skip, big)
        self.plan_key = key
        self.idx = idx

        prev = Image.new("RGB", (w, h))
        prev.putdata([tuple(pal[v]) if v >= 0 else (70, 70, 70) for v in idx])
        self.show_preview(prev, nearest=True)
        self.show_info()

    def show_info(self):
        delay = max(5, self.iv(self.v_delay, 25)) / 1000
        secs = estimate_steps(self.ops) * delay
        colors = sum(1 for op in self.ops if op[0] == "c")
        strokes = sum(1 for op in self.ops if op[0] == "p")
        info = "Цветов: %d,  мазков: %d,  примерно %s." % (colors, strokes, fmt_time(secs))
        if self.v_bg.get() == BG_SKIP and self.bg >= 0:
            info += "\nФон не рисую - сначала закрась табличку цветом №%d (строка %d, столбец %d)." % (
                self.bg + 1, self.bg // self.cfg["cols"] + 1, self.bg % self.cfg["cols"] + 1)
        self.l_info.config(text=info)

    def show_preview(self, im, nearest=False):
        k = min(440 / im.width, 250 / im.height)
        size = (max(1, int(im.width * k)), max(1, int(im.height * k)))
        im = im.convert("RGB").resize(size, NEAREST if nearest else LANCZOS)
        self._tkimg = ImageTk.PhotoImage(im)
        self.c_prev.create_image(220, 125, image=self._tkimg)

    # ---------- запуск рисования ----------
    def arm(self, mode):
        if self.job:
            return
        if not IS_WIN:
            messagebox.showinfo("Rust Painter", "Работает только на Windows.")
            return
        if not self.cfg.get("palette"):
            messagebox.showinfo("Rust Painter", "Сначала настрой табличку и палитру (шаг 2).")
            return
        if mode == "paint":
            self.rebuild()      # вдруг табличку настроили заново
        if mode in ("paint", "resume") and not self.ops:
            messagebox.showinfo("Rust Painter", "Сначала открой картинку.")
            return
        if mode == "resume" and self.resume_pos <= 0:
            mode = "paint"
        self.cal_step = None
        self.armed = mode
        if mode == "test":
            self.set_status("Переключись в Rust, выбери в игре любой цвет и нажми F9. "
                            "Нарисую ряд точек и линию в левом верхнем углу.", "#b35900")
        else:
            self.set_status("Переключись в Rust (табличка открыта) и нажми F9 - начну. "
                            "Пауза - F8 или дёрни мышку, стоп - F10.", "#b35900")

    def can_measure(self):
        """Пробный квадрат ставим, только если картина его потом закрасит."""
        if not self.v_auto.get() or self.v_bg.get() == BG_SKIP:
            return False
        w, h = self.gw, self.gh
        r = int(w * 0.17) + 2
        return all(0 <= y < h and self.idx[y * w + x] >= 0
                   for y in range(h // 2 - r, h // 2 + r + 1)
                   for x in range(w // 2 - r, w // 2 + r + 1))

    def start_job(self, measured=False):
        mode = self.armed
        if mode == "paint" and not measured and self.size_ok != self.cfg["canvas"]:
            try:
                bigger = sign_is_bigger(self.cfg["canvas"])
            except Exception:
                bigger = False
            if bigger:
                self.size_ok = list(self.cfg["canvas"])
                beep(400, 300)
                self.set_status("Похоже, табличка на экране больше, чем отмечено. Нажми «Настроить (кнопкой F9)» "
                                "и отметь её заново. Если так и задумано - нажми F9 ещё раз.", "#c00")
                return
        self.armed = None
        delay = max(5, self.iv(self.v_delay, 25)) / 1000
        brush = self.brush_size(None if mode == "test" else self.gw)
        if not self.v_auto.get() and (mode == "test" or all(op[0] != "b" for op in self.ops)):
            brush = None
        if mode == "test":
            w, h = self.grid_size()
            n = min(12, w - 2)
            ops = [("p", [(x, 1)]) for x in range(1, n + 1)]
            if h > 4:
                ops.append(("p", [(1, 3), (n, 3)]))
            job = PaintJob(ops, 0, self.cfg, w, h, delay, self.stop_event, is_test=True, brush=brush)
        else:
            start = self.resume_pos if mode == "resume" else 0
            if mode == "paint" and not measured and self.can_measure():
                self.stop_event.clear()
                self.job = PaintJob([], 0, self.cfg, self.gw, self.gh, delay, self.stop_event,
                                    is_test=True, brush=PROBE_SIZE, measure=True)
                self.set_status("Измеряю холст… (F8 - пауза, F10 - стоп)", "#0b57d0")
                self.job.start()
                return
            job = PaintJob(self.ops, start, self.cfg, self.gw, self.gh, delay, self.stop_event,
                           brush=brush, inspect=self.v_auto.get() and bool(brush))
        self.stop_event.clear()
        self.job = job
        if not job.is_test:
            self.save_progress(job.pos)
        self.set_status(("Настраиваю кисть…" if brush else "Рисую…") + " (F8 - пауза, F10 - стоп)", "#0b57d0")
        job.start()

    def start_repair(self, job):
        """Ищет на готовой картине пропуски и запускает дорисовку. Не больше двух раз."""
        if job.shot is None or job.repair >= 2 or len(self.idx) != self.gw * self.gh:
            return False
        bad = find_missed(self.idx, self.gw, self.gh, job.shot)
        if len(bad) < max(4, len(self.idx) * 0.0005):
            return False
        # кистью ровно в точку, чтобы не задеть соседние цвета
        size = round(max(1.0, 1.1 * max(16, self.iv(self.v_tex, 256)) / self.gw), 2)
        self.job = PaintJob(build_repair(self.idx, self.gw, self.gh, bad), 0, self.cfg, self.gw, self.gh,
                            job.delay, self.stop_event, is_test=True, brush=size, inspect=True,
                            repair=job.repair + 1)
        self.job.reason_ok = "Готово! Картина нарисована, пропуски дорисованы."
        self.job.start()
        return True

    def job_finished(self):
        job = self.job
        self.job = None
        if job.measure and job.completed:       # холст измерен - пересчитываем и рисуем
            if job.tex:
                self.v_tex.set(job.tex)
            self.rebuild()
            self.armed = "paint"
            self.start_job(measured=True)
            return
        if job.repair:
            if job.completed and self.start_repair(job):
                return
            if not job.completed:
                job.reason = "Картина нарисована, дорисовку пропусков ты остановил."
                job.completed = True
        if not job.is_test:
            self.resume_pos = 0 if job.completed else job.pos
            if job.completed:
                self.pb["value"] = 100
                try:
                    os.remove(PROGRESS_FILE)
                except OSError:
                    pass
                if self.start_repair(job):
                    return
            else:
                self.save_progress(job.pos)
        self.set_status(job.reason, "#1a7f37" if job.completed else "#b35900")
        beep(1000, 150)

    # ---------- главный цикл: клавиши и прогресс ----------
    def tick(self):
        try:
            f9 = self.key_edge(VK_F9)
            f10 = self.key_edge(VK_F10)
            f8 = self.key_edge(VK_F8)
            if self.job and self.job.paused and (f8 or f9) and not f10:
                self.job.delay = max(5, self.iv(self.v_delay, 25)) / 1000
                self.job.paused = False
                beep(1200, 80)
            elif self.job and f8:
                self.job.pause_event.set()
            elif f10:
                if self.job:
                    self.stop_event.set()
                elif self.armed or self.cal_step is not None:
                    self.armed = None
                    self.cal_step = None
                    self.set_status("Отменено.", "#666")
            elif f9 and not self.job:
                if self.cal_step is not None:
                    self.capture_point()
                elif self.armed:
                    self.start_job()
            if self.job:
                job = self.job
                if job.finished:
                    self.job_finished()
                elif job.paused:
                    self.set_status("%s Дальше - F8 в Rust. Стоп - F10." % job.pause_text, "#b35900")
                elif job.setting_up:
                    self.set_status("Настраиваю кисть… (F8 - пауза, F10 - стоп)", "#0b57d0")
                elif job.repair:
                    self.set_status("Дорисовываю пропуски… %d%%  (F8 - пауза, F10 - стоп)" % (
                        100 * job.cost[job.pos] / max(1, job.cost[-1])), "#0b57d0")
                elif not job.is_test and job.ops:
                    self.pb["value"] = 100 * job.cost[job.pos] / max(1, job.cost[-1])
                    self.set_status("Рисую… %d%%, осталось ≈ %s  (F8 - пауза, F10 - стоп)" % (
                        self.pb["value"], fmt_time(job.eta())), "#0b57d0")
                if self.job and not job.is_test and time.time() - self.saved_at > 10:
                    self.save_progress(job.pos)
        finally:
            self.root.after(20, self.tick)

    def key_edge(self, vk):
        now = key_pressed(vk)
        was = self.prev_keys.get(vk, False)
        self.prev_keys[vk] = now
        return now and not was

    def on_close(self):
        self.stop_event.set()
        if self.job:
            self.job.join(1)        # даём отпустить кнопку мыши
            if not self.job.is_test and not self.job.completed:
                self.save_progress(self.job.pos)
        self.save_settings()
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista" if IS_WIN else "clam")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
