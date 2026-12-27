"""قاموسُ شيوع الكلمات لقارئ «ورقة»: يُرجَّح به بين ما تردّد فيه القارئُ نفسُه، في موضع المسافة وفي الحرف.

لا يُضيف قراءةً من عنده: يختار من أفضل قراءات «ورقة» للكلمة باحتمالاتها، فما وثقت به لا يُمسّ، ولا تتغيّر الأرقامُ والأقواس.
والملفّ app/data/kalimat.bin أعدادُ كلماتٍ لا نصوص: بصمةُ كلّ كلمةٍ (بعد توحيد الهمزات والياء والتاء) ودرجةُ شيوعها، من نصوص
المكتبة الشاملة، ولا تُستردّ منه الكلمات. وإن غاب عاد القارئُ إلى ما كان عليه.

قيس على 13 صفحةً مصحَّحة لم يُضبط عليها (وضُبطت الأعدادُ أدناه على كتابٍ آخر): انظر «قارئ ورقة» في اقرأني.md.
"""
import math
import pathlib
import re
import zlib

SPACE_WEIGHT, SPACE_COST = 0.3, 11      # وزنُ الشيوع في فصل الكلمات، وكلفةُ كلّ كلمةٍ زائدة
LETTER_WEIGHT = 0.4                     # ووزنُه في الترجيح بين حرفين
SURE_JOIN, SURE_SPLIT = 0.02, 0.9       # احتمالُ مسافةٍ دون الأوّل لا يُفصل عنده، وفوق الثاني لا يُوصل
SURE = 0.05                             # كلمةٌ لم يبلغ تردّدُ القارئ في شيءٍ منها هذا تبقى كما قرأها
WIDTH, FLOOR = 8, 0.01                  # عددُ القراءات المحفوظة في البحث، وأدنى احتمالٍ لحرفٍ يُنظر فيه
SCALE = 14                              # الدرجةُ في الملفّ: لوغاريتمُ العدد مضروبًا في هذا
MAGIC = b"KLMT1\0\0\0"
_FOLD = str.maketrans("أإآٱىةؤئ", "ااااي" "هوي")
_NOT_LETTER = re.compile("[^ء-غف-ي]")
_OTHER = re.compile("[ء-ي\u064b-\u0652\u0670\\s]")
_cache = [False, None]


def bare(w: str) -> str:
    return _NOT_LETTER.sub("", w.translate(_FOLD))


def path() -> pathlib.Path:
    import common
    return common.APP_DATA / "kalimat.bin"


def pack(counts: dict) -> bytes:
    """{كلمة: عدد} ← الملفّ."""
    import numpy as np
    best = {}
    for w, c in counts.items():
        h = zlib.crc32(w.encode("utf-8"))
        best[h] = max(best.get(h, 0), min(255, round(SCALE * math.log(c + 0.3))))
    keys = sorted(best)
    return MAGIC + np.array(keys, "<u4").tobytes() + np.array([best[k] for k in keys], "u1").tobytes()


class Kalimat:
    def __init__(self, data: bytes):
        import numpy as np
        n, rest = divmod(len(data) - len(MAGIC), 5)
        if data[:len(MAGIC)] != MAGIC or rest or not n:
            raise ValueError("ملفُّ القاموس غير صالح")
        self.keys = np.frombuffer(data, "<u4", n, len(MAGIC))
        self.vals = np.frombuffer(data, "u1", n, len(MAGIC) + 4 * n)
        self.seen = {}

    def weight(self, w: str) -> float:
        """لوغاريتمُ شيوع الكلمة (المطبَّعة)، وما لا يعرفه فأدنى الدرجات."""
        v = self.seen.get(w)
        if v is None:
            h = zlib.crc32(w.encode("utf-8"))
            i = int(self.keys.searchsorted(self.keys.dtype.type(h)))
            v = self.vals[i] / SCALE if i < len(self.keys) and self.keys[i] == h else math.log(0.3)
            if len(self.seen) > 50000:
                self.seen.clear()
            self.seen[w] = v
        return v


def load():
    """القاموسُ محمَّلًا مرّةً، أو None."""
    if not _cache[0]:
        _cache[0] = True
        try:
            _cache[1] = Kalimat(path().read_bytes())
        except (OSError, ValueError):
            _cache[1] = None
    return _cache[1]


def spaces(chars: list, weight) -> list:
    """مواضعُ بدء الكلمات في سطرٍ حروفُه بترتيب الصورة (الحرف، شريحتُه، احتمالُ المسافة قبله، شريحتُها). والنجمةُ كلمةٌ وحدها."""
    n, raw = len(chars), "".join(c[0] for c in chars)
    star = [c[0] == "*" for c in chars]
    gap = [min(max(c[2], 1e-4), 1 - 1e-4) for c in chars]
    best = [(0.0, 0)]
    for j in range(1, n + 1):
        top, joined = None, 0.0
        for i in range(j - 1, max(-1, j - 41), -1):
            if j - i > 1:
                if star[i] or star[j - 1] or gap[i + 1] > SURE_SPLIT:
                    break
                joined += math.log(1 - gap[i + 1])
            if i and gap[i] < SURE_JOIN and not (star[i] or star[i - 1]):
                continue
            if best[i] is None:
                continue
            w = bare(raw[i:j][::-1])
            s = best[i][0] + joined + (math.log(gap[i]) if i else 0.0) + (SPACE_WEIGHT * (weight(w) - SPACE_COST) if w else 0.0)
            if top is None or s > top[0]:
                top = (s, i)
        best.append(top)
    if best[n] is None:         # كلمةٌ أطولُ من الحدّ: يبقى تقسيمُ القارئ
        return [i for i in range(1, n) if gap[i] >= 0.5]
    at, j = [], n
    while j:
        j = best[j][1]
        if j:
            at.append(j)
    return at[::-1]


def readings(probs, alphabet, space: int) -> list:
    """[(قراءة، لوغاريتمُ احتمالها)] لشرائح كلمةٍ واحدة؛ وفارغةٌ إن كان القارئُ واثقًا من كلّ حروفها."""
    import numpy as np
    blank = probs[:, 0] + probs[:, space]
    if not len(probs) or float((1 - np.maximum(probs.max(1), blank)).max()) < SURE:
        return []
    add2 = np.logaddexp
    beams = {(): (0.0, -1e9)}
    for t in range(len(probs)):
        rest = math.log(max(float(blank[t]), 1e-9))
        keys = [(int(k), math.log(float(probs[t, k]))) for k in np.nonzero(probs[t] > FLOOR)[0] if k != 0 and k != space]
        new = {}

        def put(s, side, v):
            a = new.setdefault(s, [-1e9, -1e9])
            a[side] = add2(a[side], v)
        for s, (b, e) in beams.items():
            put(s, 0, add2(b, e) + rest)
            for k, lp in keys:
                if s and s[-1] == k:
                    put(s, 1, e + lp)
                    put(s + (k,), 1, b + lp)
                else:
                    put(s + (k,), 1, add2(b, e) + lp)
        beams = dict(sorted(((s, tuple(v)) for s, v in new.items()), key=lambda x: -add2(*x[1]))[:WIDTH])
    return [("".join(alphabet[k - 1] for k in s), float(add2(*v))) for s, v in beams.items()]


def choose(raw: str, found: list, weight):
    """القراءةُ الراجحة (بترتيب الصورة)، أو None إن بقيت الكلمةُ بحروفها. ولا يُنظر إلّا في ما وافقها في أرقامها وعلاماتها."""
    same = [(v + LETTER_WEIGHT * weight(bare(u[::-1])), u) for u, v in found
            if bare(u) and _OTHER.sub("", u) == _OTHER.sub("", raw)]
    top = max(same)[1] if same else raw
    return top if bare(top) != bare(raw) else None


def refine(probs, chars: list, alphabet, space: int, words) -> tuple:
    """(الحروفُ بعد الترجيح، مواضعُ بدء الكلمات)."""
    at = spaces(chars, words.weight)
    edge = lambda i: min(max(chars[i][3], chars[i - 1][1] + 1), chars[i][1])      # بين الحرفين لا على أحدهما
    out, starts = [], []
    for i, j in zip([0, *at], [*at, len(chars)]):
        if i:
            starts.append(len(out))
        part = chars[i:j]
        raw = "".join(c[0] for c in part)
        if len(bare(raw)) > 1:
            new = choose(raw, readings(probs[edge(i) if i else 0:edge(j) if j < len(chars) else len(probs)], alphabet, space), words.weight)
            if new:
                m, n = len(part), len(new)
                part = [(c, part[min(m - 1, k * m // n)][1], 0.0, part[min(m - 1, k * m // n)][1]) for k, c in enumerate(new)]
                part[0] = (new[0], part[0][1], *chars[i][2:])
        out += part
    return out, starts
