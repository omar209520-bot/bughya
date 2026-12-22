"""تنقيةُ صورة الصفحة قبل القراءة الآليّة، للطبعات القديمة المشكولة. الصورةُ المعروضةُ للمستخدم لا تُمسّ.

  ١) حذفُ الحركات الصغيرة التي تلتصق بالحروف في القراءة فتُسقطها («أحمد» تُقرأ «امد»): الفتحةُ والكسرة وتنوينُهما
     (خطٌّ قصيرٌ مائلٌ من أعلى اليمين إلى أسفل اليسار) والشدّة (شكلٌ عريضٌ مفرَّغ). ويُحذف الغبارُ الأصغرُ من نقطة.
     ولا يُحذف ما يمسّ خطَّ الكتابة (الراءُ والزاي والدال والشرطةُ المائلة وأرقامُ الحاشية)، ولا النقط، ولا الضمّةُ والسكون
     والهمزة: الضمّةُ تشبه الهمزة في الحجم والشكل، وحذفُ الهمزة خطأٌ يُحسب. والحركةُ الملتصقةُ بحرفها لا تُعرف فتبقى.
     ولمعرفتها تُحوَّل الصورةُ إلى أبيضَ وأسود (عتبةُ أوتسو لكلّ مربّعٍ من الصفحة)، وتُقرأ الصورةُ الرماديّةُ نفسُها بعد حذفها.
  ٢) (اختياريّ، bin) قراءةُ الصورة بالأسود والأبيض: يذهب اصفرارُ الورق وظلُّ الكعب وما نفذ من الوجه الآخر.
بلا مكتبةٍ إضافيّة: كلُّ العمل بعمليّات البايتات في بايثون (الترجمة والتعابير النمطيّة)، فلا يكبر البرنامج (نحو ثلث ثانيةٍ للصفحة).

prepare(samples, w, h, stride) ← (بايتاتُ صورةٍ رماديّةٍ بعرض w، وإحصاءٌ لما فُعل).
ويُغيَّر بمتغيّر البيئة BUGHYA_OCR_PREP (للقياس قبل وبعد: tests/measure_ocr_prep.py): «0» بلا تنقية، أو قائمةٌ من
marks وbin وfoot (قراءةُ الحاشية وحدها مكبَّرة، في readers/pdf.py).
"""
import collections
import math
import os
import re

_INK = re.compile(b"\x00+")
TILES = 8                  # الصفحةُ ٨×٨ مربّعات، لكلٍّ عتبتُه
# الافتراضيّ حذفُ الحركات وحده. والأبيضُ والأسود (bin) وقراءةُ الحاشية وحدها (foot) لا يُفعَّلان حتّى يُقاسا على محرّك ويندوز:
# بالمحرّك البديل في القياس (tesseract) أضرّ الأبيضُ والأسود بالصفحات النظيفة، ولم تُحسّن قراءةُ الحاشية وحدها شيئًا
DEFAULT = {"marks"}
BLANK_SHARE = 0.004        # مربّعٌ حبرُه أقلُّ من هذا (بعتبة الصفحة كلّها) أبيضُ، فيأخذ عتبةَ الصفحة


def enabled(part: str) -> bool:
    """أمفعَّلٌ هذا الجزء (marks، bin، foot)؟ الافتراضيّ ما في DEFAULT."""
    v = os.environ.get("BUGHYA_OCR_PREP", "").strip().lower()
    if v in ("0", "off", "no", "false"):
        return False
    return part in ({x.strip() for x in v.split(",")} if v else DEFAULT)


def _otsu(hist) -> int:
    """عتبةُ أوتسو: القسمةُ التي تُبعد بين الحبر والورق أكثر، وتُعاد العتبةُ منتصفَ ما بين معدّليهما."""
    total = sum(hist)
    if not total:
        return 128
    sum_all = sum(i * c for i, c in enumerate(hist))
    wb = sb = 0
    best, thr = -1.0, 128
    for t in range(256):
        wb += hist[t]
        if not wb:
            continue
        wf = total - wb
        if not wf:
            break
        sb += t * hist[t]
        mb, mf = sb / wb, (sum_all - sb) / wf
        v = wb * wf * (mb - mf) ** 2
        if v > best:
            best, thr = v, int(round((mb + mf) / 2))      # منتصفُ ما بين معدّل الحبر ومعدّل الورق
    return thr


def _hist(samples: bytes, stride: int, x0: int, x1: int, y0: int, y1: int, step: int = 2) -> list:
    c = collections.Counter()
    for y in range(y0, y1, step):
        c.update(samples[y * stride + x0:y * stride + x1:step])
    return [c.get(i, 0) for i in range(256)]


_TABLES = {}
SOFT = 24                  # حولَ العتبة تدرّجٌ رماديٌّ بهذا القدر من كلّ جهة، فتبقى حوافُّ الحروف ناعمةً كما يراها المحرّك


def _table(t: int, soft: int = 0) -> bytes:
    """جدولُ ترجمة: ما دون العتبة حبرٌ (٠) وما فوقها ورق (٢٥٥)، وبينهما تدرّجٌ بعرض soft من كلّ جهة."""
    tb = _TABLES.get((t, soft))
    if tb is None:
        if soft:
            tb = bytes(0 if v <= t - soft else 255 if v >= t + soft else int(255 * (v - t + soft) / (2 * soft))
                       for v in range(256))
        else:
            tb = bytes(0 if v <= t else 255 for v in range(256))
        _TABLES[(t, soft)] = tb
    return tb


def binarize(samples: bytes, w: int, h: int, stride: int = None, soft: int = 0) -> bytes:
    """أبيضُ وأسودُ بعتبةٍ لكلّ مربّع، تتدرّج رأسيًّا بين مراكز المربّعات فلا يظهر حدُّ المربّع خطًّا."""
    stride = stride or w
    g = _otsu(_hist(samples, stride, 0, w, 0, h, 3))
    tw, th = max(1, math.ceil(w / TILES)), max(1, math.ceil(h / TILES))
    cols, rows = math.ceil(w / tw), math.ceil(h / th)
    grid = []
    for r in range(rows):
        line = []
        for c in range(cols):
            x0, x1, y0, y1 = c * tw, min(w, (c + 1) * tw), r * th, min(h, (r + 1) * th)
            hist = _hist(samples, stride, x0, x1, y0, y1)
            n = sum(hist) or 1
            dark = sum(hist[:g + 1]) / n
            if dark < BLANK_SHARE:
                line.append(g)
                continue
            t = _otsu(hist)
            # المربّعُ الذي أكثرُه حبرٌ أو أكثرُه ورقٌ صافٍ تنحرف فيه عتبتُه: لا تبعد عن عتبة الصفحة كثيرًا
            line.append(max(g - 60, min(g + 40, t)))
        grid.append(line)
    out = bytearray()
    for y in range(h):
        fy = (y + 0.5) / th - 0.5
        r0 = max(0, min(rows - 1, int(math.floor(fy))))
        r1 = min(rows - 1, r0 + 1)
        a = max(0.0, min(1.0, fy - r0))
        row = samples[y * stride:y * stride + w]
        for c in range(cols):
            t = int(round(grid[r0][c] * (1 - a) + grid[r1][c] * a))
            out += row[c * tw:min(w, (c + 1) * tw)].translate(_table(t, soft))
    return bytes(out)


class _Comp:
    __slots__ = ("x0", "x1", "y0", "y1", "n", "sx", "sy", "sxx", "syy", "sxy")

    def __init__(self):
        self.x0 = self.y0 = 1 << 30
        self.x1 = self.y1 = -1
        self.n = self.sx = self.sy = self.sxx = self.syy = self.sxy = 0


def _find(par: list, i: int) -> int:
    while par[i] != i:
        par[i] = par[par[i]]
        i = par[i]
    return i


def components(img: bytes, w: int, h: int):
    """المكوّناتُ المتّصلة (اتّصالٌ ثُمانيّ) من مسارات الحبر في كلّ سطر. ← (runs، labels، comps، profile)
    runs: [(y، a، b)]، وlabels: رقمُ مكوّن كلّ مسار، وcomps: {رقم: _Comp}، وprofile: الحبرُ في كلّ سطرٍ أفقيّ."""
    runs, par = [], []
    prev = []                 # مساراتُ السطر السابق: (a، b، رقم)
    profile = [0] * h
    for y in range(h):
        cur = []
        row = img[y * w:(y + 1) * w]
        j = 0
        for m in _INK.finditer(row):
            a, b = m.start(), m.end()
            i = len(runs)
            runs.append((y, a, b))
            par.append(i)
            profile[y] += b - a
            while j < len(prev) and prev[j][1] < a:      # مساراتٌ تنتهي قبل هذا بأكثر من خانة: لا تمسّ ما بعده
                j += 1
            k = j
            while k < len(prev) and prev[k][0] <= b:
                ra, rb = _find(par, prev[k][2]), _find(par, i)
                if ra != rb:
                    par[rb] = ra
                k += 1
            cur.append((a, b, i))
        prev = cur
    labels = [_find(par, i) for i in range(len(runs))]
    comps = {}
    for (y, a, b), lab in zip(runs, labels):
        c = comps.get(lab)
        if c is None:
            c = comps[lab] = _Comp()
        n = b - a
        sx = (a + b - 1) * n / 2
        sxx = ((b - 1) * b * (2 * b - 1) - (a - 1) * a * (2 * a - 1)) / 6 if a > 0 else (b - 1) * b * (2 * b - 1) / 6
        c.n += n
        c.sx += sx
        c.sy += y * n
        c.sxx += sxx
        c.syy += y * y * n
        c.sxy += y * sx
        if a < c.x0:
            c.x0 = a
        if b - 1 > c.x1:
            c.x1 = b - 1
        if y < c.y0:
            c.y0 = y
        if y > c.y1:
            c.y1 = y
    return runs, labels, comps, profile


def _smooth_peaks(profile: list, sw: float) -> tuple:
    """توزيعُ الحبر على السطور الأفقيّة منعَّمًا بعرض القلم، وقممُه."""
    k = max(1, int(sw))
    h = len(profile)
    acc = [0] * (h + 1)
    for i, v in enumerate(profile):
        acc[i + 1] = acc[i] + v
    sm = [(acc[min(h, i + k + 1)] - acc[max(0, i - k)]) / (min(h, i + k + 1) - max(0, i - k)) for i in range(h)]
    peaks = [i for i in range(1, h - 1) if sm[i] >= sm[i - 1] and sm[i] > sm[i + 1] and sm[i] > 0]
    return sm, peaks


def _pitch(profile: list, sw: float) -> float:
    """المسافةُ المعتادة بين سطرين من الكلام: الإزاحةُ التي يشبه بها توزيعُ الحبر نفسَه أكثرَ ما يشبه (قمّةٌ في التشابه لا طرف)."""
    h = len(profile)
    lo, hi = int(4 * sw), min(h // 3, int(60 * sw))
    if hi - lo < 3:
        return 8 * sw
    m = sum(profile) / (h or 1)
    d = [v - m for v in profile]
    ac = [sum(a * b for a, b in zip(d, d[k:])) / (h - k) for k in range(lo - 1, hi + 1)]
    best, lag = None, 8 * sw
    for j in range(1, len(ac) - 1):
        if ac[j] >= ac[j - 1] and ac[j] >= ac[j + 1] and (best is None or ac[j] > best):
            best, lag = ac[j], lo - 1 + j
    return float(lag)


def _baselines(profile: list, sw: float) -> list:
    """خطوطُ الكتابة: أكثرُ السطور الأفقيّة حبرًا في كلّ سطرٍ من الكلام (القمم البارزة في توزيع الحبر).
    وقمّتان أقربُ من نصف المسافة بين سطرين (_pitch): الأقوى خطُّ الكتابة، والأخرى صفُّ حركاتٍ أو نقط."""
    sm, peaks = _smooth_peaks(profile, sw)
    if not peaks:
        return []
    top = sorted(sm[i] for i in peaks)
    ref = top[int(len(top) * 0.9)] if len(top) > 1 else top[0]
    strong = sorted((i for i in peaks if sm[i] >= 0.3 * ref), key=lambda i: -sm[i])
    gap = max(3 * sw, 0.5 * _pitch(profile, sw))
    out = []
    for i in strong:
        if all(abs(i - j) >= gap for j in out):
            out.append(i)
    return sorted(out)


def _stroke(runs: list) -> float:
    lens = sorted(b - a for _y, a, b in runs)
    return float(lens[len(lens) // 2]) if lens else 2.0


def mark_kind(c: _Comp, sw: float, bases: list):
    """نوعُ المكوّن الصغير إن كان ممّا يُحذف: «غبار» أو «مائلة» (فتحةٌ أو كسرةٌ أو تنوينُهما) أو «شدّة»، وإلّا None."""
    w, h = c.x1 - c.x0 + 1, c.y1 - c.y0 + 1
    if c.n < max(3, 0.2 * sw * sw):
        return "غبار"
    if max(w, h) > 4.5 * sw or c.n > 10 * sw * sw:
        return None                                 # حرفٌ أو جزءُ كلمة
    for b in bases:                                 # يمسّ خطَّ الكتابة: حرفٌ (راءٌ أو دالٌ أو همزة) أو رقمٌ أو شرطة
        if c.y0 <= b + 0.4 * sw and c.y1 >= b - 0.4 * sw:
            return None
    n = c.n
    mx, my = c.sx / n, c.sy / n
    vxx, vyy, vxy = c.sxx / n - mx * mx + 1 / 12, c.syy / n - my * my + 1 / 12, c.sxy / n - mx * my
    tr, det = vxx + vyy, vxx * vyy - vxy * vxy
    disc = math.sqrt(max(0.0, tr * tr / 4 - det))
    l1, l2 = tr / 2 + disc, max(1e-6, tr / 2 - disc)
    elong = math.sqrt(l1 / l2)
    ang = abs(math.degrees(0.5 * math.atan2(2 * vxy, vxx - vyy)))      # زاويةُ المحور الأطول عن الأفق
    fill = n / float(w * h)
    # من أعلى اليمين إلى أسفل اليسار (السينُ يزيد والصادُ ينقص: vxy < 0)، ورفيعٌ بعرض القلم تقريبًا.
    # والحبرُ المنتشرُ في الطبعات القديمة يجعل الفتحةَ قصيرةً غليظة: طولُها ضعفُ عرضها أو دونه بقليل
    if elong >= 1.5 and 20 <= ang <= 70 and vxy < 0 and n / max(w, h) <= 1.7 * sw and max(w, h) <= 3.5 * sw \
            and n <= 4.5 * sw * sw:
        return "مائلة"
    if 2.0 * sw <= w <= 4.5 * sw and 0.7 * sw <= h <= 2.4 * sw and fill <= 0.45 and ang <= 25:
        return "شدّة"
    return None


def strip_marks(img: bytes, w: int, h: int) -> tuple:
    """يجد في صورةٍ بالأسود والأبيض الحركاتِ والغبارَ (mark_kind). ← (مساراتُ ما يُحذف [(y، a، b)]، {النوع: العدد})."""
    runs, labels, comps, profile = components(img, w, h)
    if not runs:
        return [], {}
    sw = max(1.0, _stroke(runs))
    bases = _baselines(profile, sw)
    kill, count = set(), collections.Counter()
    for lab, c in comps.items():
        k = mark_kind(c, sw, bases)
        if k:
            kill.add(lab)
            count[k] += 1
    return [r for r, lab in zip(runs, labels) if lab in kill], dict(count)


def _whiten(img: bytes, w: int, gone: list) -> bytes:
    """يبيّض مساراتِ ما حُذف. (وتبييضُ ما حولها من حوافّ رماديّة بنقطةٍ أو اثنتين لم يغيّر القياس.)"""
    out = bytearray(img)
    for y, a, b in gone:
        out[y * w + a:y * w + b] = b"\xff" * (b - a)
    return bytes(out)


def prepare(samples: bytes, w: int, h: int, stride: int = None) -> tuple:
    """الصورةُ المنقّاة للقراءة الآليّة (رماديّةٌ بعرض w بلا حشو) وإحصاءُ ما حُذف. إن عُطّل الجزءان أُعيدت كما هي."""
    stride = stride or w
    gray = samples if stride == w else b"".join(samples[y * stride:y * stride + w] for y in range(h))
    info = {}
    if not enabled("bin") and not enabled("marks"):
        return gray, info
    img = binarize(gray, w, h)          # الحركاتُ لا تُعرف إلّا في الأبيض والأسود، وإن بقيت الصورةُ المقروءة رماديّة
    out = binarize(gray, w, h, soft=SOFT) if enabled("bin") else gray
    if enabled("bin"):
        info["bin"] = True
    if enabled("marks"):
        gone, count = strip_marks(img, w, h)
        info["marks"] = count
        out = _whiten(out, w, gone)
    return out, info
