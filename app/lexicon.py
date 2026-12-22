"""قاموسُ الكلمات المعروفة: يُبنى من الكتب التي قُرئ نصُّ ملفّها سليمًا في مكتبة المستخدم، ومعه ألفاظُ القرآن.
فائدتُه أن يُعلِّم في الصفحات المقروءة آليًّا الكلماتِ التي لا يعرفها، لتُراجَع بالصورة. ولا يُصحّح شيئًا.

قيس على صفحات المرجع بقاموسٍ من ٢٤ كتابًا: عَلَّم ٤١٪ من الكلمات الخاطئة، وكان ثلثُ ما علَّمه صحيحًا. فالكلمةُ غير
المعلَّمة قد تكون خاطئة أيضًا (كلمةٌ صحيحةٌ في غير موضعها)، ويُقال ذلك للمستخدم.

والسياق (فهرسُ الأزواج المتجاورة، lexicon.pairs): أكثرُ خطأ القراءة الآليّة في النقط، فيُنتج كلمةً أخرى صحيحة («قال» ← «فال»)
يعرفها القاموس فلا تُعلَّم. فتُعلَّم الكلمةُ المعروفة أيضًا إن اجتمع فيها ثلاثة:
    ١. لم يَرِد زوجُها مع جارتها السابقة ولا اللاحقة في كتب المستخدم؛
    ٢. ولها بديلٌ بإبدال حرفٍ واحدٍ بآخرَ من مجموعة نقطه (DOTS) يعرفه القاموس، وليس أندرَ منها فيه؛
    ٣. وورد زوجُ البديل مع إحدى الجارتين PAIR_MIN مرّةً فأكثر.
والفهرسُ مرشّحا بلوم (ما ورد، وما تكرّر) لا قائمةُ الأزواج: مكتبةٌ من عشرات الكتب فيها ملايين الأزواج.
قيس بالمحاكاة على نصّ القرآن وحده (tests/measure_marks.py --sim)، ولم يُقَس بعدُ على قراءةٍ آليّةٍ حقيقيّة.

والحرفُ الساقطُ من القراءة أو الزائد («أحمد» تُقرأ «امد»):
    - الكلمةُ التي لا يعرفها القاموس يُقترح لها أقربُ ما يعرفه بحرفٍ ساقطٍ أو زائدٍ أو نقطٍ مبدَّل (_near)؛
    - والمعروفةُ الغريبةُ في موضعها يُقترح لها الحرفُ الساقطُ أو الزائد إن ورد بديلُها مع جارتيها المعروفتين (_odd، GAP_SIDES).
قيس بالمحاكاة على كتب التراجم (tests/measure_near.py).
"""
import collections
import hashlib
import re
import struct
import zlib

import arabic
import common

PATH = common.DATA / "lexicon.json"
MIN_WORDS = 3000            # كلماتٌ مختلفة من كتب المستخدم النصّيّة؛ أقلُّ منها لا يُعلَّم شيء (بـ٣٧٦٧: صحّ ٧ من ١٦ معلَّمة في صفحة 06)
PREFIX = "وفبكل"
OCR_BOOKS = 3               # كلمةُ القراءة الآليّة تدخل القاموس إن وردت في هذا العدد من الكتب المختلفة
PAIRS = common.DATA / "lexicon.pairs"
PAIR_MIN = 2                # زوجُ البديل مع الجارة يُعتدّ به إن ورد مرّتين فأكثر (بمرّةٍ واحدة تضاعفت العلاماتُ الكاذبة في المحاكاة). والفهرسُ لا يعدّ فوق اثنتين
DOTS = ("بتثني", "جحخ", "دذ", "رز", "سش", "صض", "طظ", "عغ", "فق")      # «ى ي» و«ه ة» يوحّدهما التطبيع فلا يُفرَّق بينهما
_DOT = {c: g for g in DOTS for c in g}
_ARABIC = re.compile("[ء-ي]")
_WORD = re.compile("[ء-ي]+")
_MAGIC = b"BUGHP1"
_K = 4                      # مواضعُ الزوج في المرشّح
_FILL = (0.30, 0.10)        # أقصى امتلاءٍ للمرشّحَين بعد الطيّ: خطأُ الأوّل ≈ ٠٫٨٪ (يُنقص العلامات)، والثاني ≈ ٠٫٠١٪ (يزيدها)
_cache = [None, 0.0, 0]
_pcache = [None, None]


class _Bloom:
    """مرشّحُ بلوم حجمُه قوّةُ اثنين، فيُطوى نصفين (يُضمّ نصفُه إلى نصفه) ما دام قليلَ الامتلاء، ولا يتغيّر جوابُه إلّا بزيادة خطئه."""

    def __init__(self, log2: int, data=None):
        self.log2, self.mask = log2, (1 << log2) - 1
        self.b = data if data is not None else bytearray(1 << (log2 - 3))

    def _pos(self, a: str, b: str):
        d = hashlib.blake2b((a + " " + b).encode("utf-8"), digest_size=8).digest()
        h, step = int.from_bytes(d[:4], "little"), int.from_bytes(d[4:], "little") | 1
        return [(h + i * step) & self.mask for i in range(_K)]

    def has(self, a: str, b: str) -> bool:
        bits = self.b
        return all(bits[p >> 3] & (1 << (p & 7)) for p in self._pos(a, b))

    def add(self, a: str, b: str) -> None:
        bits = self.b
        for p in self._pos(a, b):
            bits[p >> 3] |= 1 << (p & 7)

    def fold(self, fill: float) -> None:
        while self.log2 > 10:
            n = len(self.b) // 2
            lo, hi = int.from_bytes(self.b[:n], "little"), int.from_bytes(self.b[n:], "little")
            both = lo | hi
            if (both.bit_count() if hasattr(both, "bit_count") else bin(both).count("1")) > fill * n * 8:
                break
            self.b = bytearray(both.to_bytes(n, "little"))
            self.log2 -= 1
            self.mask = (1 << self.log2) - 1


class _Index:
    """يبني فهرسَ الأزواج: تُعطى له سلاسلُ الكلمات المطبَّعة (chain) ثمّ يُكتب (write). ذاكرتُه محدودة مهما كبرت المكتبة."""

    def __init__(self, chars: int):
        log2 = min(29, max(16, (chars * 4 + 1_000_000).bit_length()))     # ≈ ١٦ خانةً لكلّ كلمة، وأقصاه ٦٤ م.ب لكلّ مرشّحٍ أثناء البناء
        self.seen, self.twice = _Bloom(log2), _Bloom(log2)
        self.batch = collections.Counter()

    def chain(self, ws: list) -> None:
        ok = _WORD.fullmatch
        bad = {w for w in set(ws) if not ok(w)}      # الرقمُ والحرفُ اللاتينيّ يقطعان الجوار
        pairs = zip(ws, ws[1:])
        self.batch.update(pairs if not bad else [x for x in pairs if x[0] not in bad and x[1] not in bad])
        if len(self.batch) > 300_000:
            self.flush()

    def flush(self) -> None:
        s, t, pos = self.seen.b, self.twice.b, self.seen._pos        # المرشّحان بحجمٍ واحدٍ هنا، فمواضعُ الزوج فيهما واحدة
        for (a, b), c in self.batch.items():
            ps = pos(a, b)
            if c >= 2 or all(s[p >> 3] & (1 << (p & 7)) for p in ps):      # تكرّر في هذه الدفعة، أو ورد قبلها
                for p in ps:
                    t[p >> 3] |= 1 << (p & 7)
            for p in ps:
                s[p >> 3] |= 1 << (p & 7)
        self.batch.clear()

    def write(self) -> None:
        self.flush()
        self.seen.fold(_FILL[0])
        self.twice.fold(_FILL[1])
        PAIRS.parent.mkdir(parents=True, exist_ok=True)
        tmp = PAIRS.with_suffix(".pairs.tmp")
        tmp.write_bytes(_MAGIC + struct.pack("<BBB", _K, self.seen.log2, self.twice.log2)
                        + zlib.compress(bytes(self.seen.b) + bytes(self.twice.b), 6))
        for i in range(20):         # كما في common.write_json: ويندوز يرفض الاستبدال ما دام قارئٌ فاتحًا الملفّ
            try:
                tmp.replace(PAIRS)
                break
            except PermissionError:
                if i == 19:
                    raise
                import time
                time.sleep(0.1 * (i + 1))
        _pcache[0] = None


def _pairs():
    """(مرشّح ما ورد، مرشّح ما تكرّر)، أو None إن لم يُبنَ الفهرس بعد (قاموسٌ قديم): فيبقى التعليمُ بالقاموس وحده."""
    try:
        mtime = PAIRS.stat().st_mtime
    except OSError:
        return None
    if _pcache[0] is None or _pcache[1] != mtime:
        try:
            raw = PAIRS.read_bytes()
            if raw[:6] != _MAGIC:
                raise ValueError("صيغةٌ غير معروفة")
            k, l1, l2 = struct.unpack("<BBB", raw[6:9])
            data = zlib.decompress(raw[9:])
            n1 = 1 << (l1 - 3)
            if k != _K or len(data) != n1 + (1 << (l2 - 3)):
                raise ValueError("حجمٌ لا يطابق")
            _pcache[0] = (_Bloom(l1, data[:n1]), _Bloom(l2, data[n1:]))
        except Exception:
            _pcache[0] = False      # ملفٌّ تالف: كأنْ لا فهرس، حتى يُعاد البناء
        _pcache[1] = mtime
    return _pcache[0] or None


def build(con) -> int:
    """يبني القاموس من صفحات نصّ الملفّ في الكتب التي لم يُعلَّم نصُّ ملفّها معيبًا، ويعيد عددَ كلماته."""
    from collections import Counter
    words = Counter()
    where = ("FROM pages p JOIN books b ON b.id = p.book_id "
             "WHERE p.method = 'text' AND b.state != 'missing' AND (b.hints IS NULL OR (b.hints NOT LIKE '%note%' "
             "AND b.hints NOT LIKE '%glyphmap%'))")      # ولا ملفُّ وورد أُعيد بناءُ نصّه: قد تكون فيه أخطاءُ البناء
    # فهرسُ الأزواج من الصفحات نفسها. حجمُ المرشّحَين يُقدَّر من طول النصّ (الأزواجُ المختلفة لا تزيد على الكلمات)، ثمّ يُطوَيان.
    chars = con.execute("SELECT SUM(LENGTH(p.body) + LENGTH(COALESCE(p.foot, ''))) " + where).fetchone()[0] or 0
    index = _Index(chars)
    chain = index.chain
    for body, foot in con.execute("SELECT p.body, p.foot " + where):
        for t in (body, foot):
            if t:
                ws = arabic.normalize(t).split()
                words.update(w for w in ws if len(w) > 1 and _ARABIC.search(w))
                chain(ws)
    # وكلماتُ القراءة الآليّة التي تكرّرت في ثلاثة كتبٍ مختلفة فأكثر: خطأُ القراءة لا يتكرّر في كتبٍ مختلفة غالبًا.
    # (قيس على صفحات المرجع المقروءة آليًّا: قلّت العلاماتُ على الكلمات الصحيحة من ١٢١ إلى ٣٩،
    #  وبقي معلَّمًا ١٠٦ من ١٤٩ كلمةً خاطئةً كانت معلَّمة.)
    titles = {i: re.sub(r"[\d\s().\-_]+$", "", t or "") or str(i) for i, t in con.execute("SELECT id, title FROM books")}
    ocr_seen = {}
    for bid, body, foot in con.execute("SELECT p.book_id, p.body, p.foot FROM pages p JOIN books b ON b.id = p.book_id "
                                       "WHERE p.method = 'ocr' AND b.state != 'missing'"):
        for t in (body, foot):
            for w in arabic.normalize(t or "").split():
                if len(w) > 1 and _ARABIC.search(w) and w not in words:
                    ocr_seen.setdefault(w, set()).add(titles.get(bid, bid))
    words.update({w: 1 for w, b in ocr_seen.items() if len(b) >= OCR_BOOKS})
    lib = len(words)            # كلماتُ كتب المستخدم وحدها: بها يُحكم أنّ القاموس صالح (ألفاظُ القرآن وحدها تُعلّم نصفَ الكلمات)
    import ayat
    ayat._load()
    for v in ayat._verses:
        words.update(v["w"])
        chain(v["w"])
    index.write()
    common.write_json(PATH, {"words": dict(words), "lib": lib})
    _cache[0] = None
    return len(words)


def _load():
    try:
        mtime = PATH.stat().st_mtime
    except OSError:
        return None
    if _cache[0] is None or _cache[1] != mtime:
        data = common.read_json(PATH, {}) or {}
        _cache[0], _cache[1] = data.get("words", {}), mtime
        _cache[2] = data.get("lib", 0)
    return _cache[0]


def ready() -> bool:
    """صالحٌ إن كان في كتب المستخدم النصّيّة MIN_WORDS كلمةً مختلفة على الأقلّ (القاموسُ القديم بلا هذا العدد يُعاد بناؤه بالتحديث)."""
    w = _load()
    return bool(w) and len(_cache) > 2 and _cache[2] >= MIN_WORDS


def known(word: str) -> bool:
    """أمعروفةٌ هذه الكلمة؟ تُجرَّب بسوابقها (و، ف، ب، ك، ل) وبلا «ال». وما ليس فيه حرفٌ عربيّ (رقمٌ أو علامة) يُعدّ معروفًا."""
    return _known(re.sub("[^ء-ي]", "", arabic.normalize(word)), _load() or {})


def _known(w: str, lex: dict) -> bool:
    if len(w) < 2:
        return True
    for k in (0, 1, 2):
        if k and not all(c in PREFIX for c in w[:k]):
            break
        stem = w[k:]
        if stem in lex or (stem.startswith("ال") and len(stem) > 3 and stem[2:] in lex) or ("ال" + stem) in lex:
            return True
    return False


def _odd(w: str, prev, nxt, lex: dict, px, pair_min: int = PAIR_MIN):
    """كلمةٌ معروفةٌ غريبةٌ في موضعها: لم ترد مع جارتيها، وورد مكانَها بديلٌ يخالفها في النقط. (الجارةُ None: لا جارة.)

    يعيد البديلَ (موضعُ الحرف، والحرفُ البديل، والجارةُ التي ورد معها: «قبل» أو «بعد») أو None. وإن تعدّد البديلُ
    فالذي ورد مع الجارتين، ثمّ الأكثرُ في القاموس. والبديلُ اقتراحٌ يُعرض على المستخدم ولا يُطبَّق وحده."""
    if px is None or len(w) < 2 or not (prev or nxt):
        return None
    seen, twice = px
    if (prev and seen.has(prev, w)) or (nxt and seen.has(w, nxt)):
        return None
    alt, freq = (twice if pair_min >= 2 else seen), lex.get(w, 0)
    best, key = None, None
    for i, c in enumerate(w):
        for d in _DOT.get(c, ""):
            if d == c:
                continue
            a = w[:i] + d + w[i + 1:]
            if lex.get(a, 0) < freq or not _known(a, lex):
                continue
            before, after = bool(prev and alt.has(prev, a)), bool(nxt and alt.has(a, nxt))
            if before or after:
                k = (before and after, lex.get(a, 0))
                if key is None or k > key:
                    best, key = (i, d, "قبل" if before else "بعد"), k
    if best is not None or len(w) < 3 or GAP_SIDES > 2:
        return best
    # حرفٌ سقط من القراءة فبقيت كلمةٌ أخرى معروفة («احمد بن» قُرئت «امد بن»)، أو زاد حرف: البدائلُ أكثرُ من بدائل النقط،
    # فلا يُعلَّم إلّا ما ورد بديلُه مع الجارتين كلتيهما (GAP_SIDES)، وهو أكثرُ ورودًا منها في القاموس
    # والجارةُ التي لا يعرفها القاموس (خطأُ قراءةٍ هي أيضًا) أو لا جارةَ أصلًا: يُكتفى بالأخرى
    need = min(GAP_SIDES, sum(1 for x in (prev, nxt) if x and _known(x, lex)))
    if need < 1:
        return None
    edits = [(w[:i] + d + w[i:], i, d, "ins") for i in range(len(w) + 1) for d in LETTERS]
    if len(w) > 3:
        edits += [(w[:i] + w[i + 1:], i, w[i], "del") for i in range(len(w))]
    for a, i, d, op in edits:
        if a == w or lex.get(a, 0) <= freq or not _known(a, lex):
            continue
        before, after = bool(prev and alt.has(prev, a)), bool(nxt and alt.has(a, nxt))
        if before + after >= need:
            k = (before and after, lex.get(a, 0))
            if key is None or k > key:
                best, key = (i, d, "قبل" if before else "بعد", op), k
    return best


GAP_SIDES = 2               # الكلمةُ المعروفةُ يُقترح لها حرفٌ ساقطٌ أو زائد إن ورد بديلُها مع هذا العدد من جارتيها (٣: لا يُقترح)
LETTERS = "ءابتثجحخدذرزسشصضطظعغفقكلمنهوي"     # حروفُ الكلمة بعد التطبيع (الهمزاتُ على الألف والواو والياء تُطبَّع إليها)
NEAR_MIN = 20               # الاقتراحُ بلا شاهدٍ من الجارتين: كلمةٌ وردت في كتبك هذا العددَ فأكثر
NEAR_LEAD = 10              # ويزيد ورودُها على ورود أقرب منافسٍ لها بهذه النسبة فأكثر


def _freq(w: str, lex: dict) -> int:
    """ورودُ الكلمة في القاموس بأحسن صورها (بسوابقها أو بلا «ال»)، كما يجرّبها _known."""
    best = 0
    for k in (0, 1, 2):
        if k and not all(c in PREFIX for c in w[:k]):
            break
        stem = w[k:]
        best = max(best, lex.get(stem, 0), lex.get("ال" + stem, 0),
                   lex.get(stem[2:], 0) if stem.startswith("ال") and len(stem) > 3 else 0)
    return best


def _near(w: str, prev, nxt, lex: dict, px):
    """كلمةٌ لا يعرفها القاموس: أقربُ كلمةٍ يعرفها بحرفٍ سقط من القراءة («امد» ← «احمد»)، أو حرفٍ زائد، أو نقطٍ مبدَّل.

    يعيد (الموضع، الحرف، الجارةُ التي ورد معها البديلُ أو None، والعمل: ins أو del أو sub) أو None.
    يُقدَّم البديلُ الذي ورد زوجُه مع إحدى الجارتين (PAIR_MIN مرّةً) في كتب المستخدم، والذي ورد مع الجارتين أولى؛ وإن تعدّد
    فالأكثرُ ورودًا، ولا يُقترح إن قاربه منافسٌ في الحكم نفسه. وبلا شاهدٍ من الجارتين لا يُقترح إلّا بديلٌ كثيرُ الورود
    (NEAR_MIN) يزيد على كلّ منافسٍ له أضعافًا (NEAR_LEAD). والاقتراحُ يُعرض على المستخدم ولا يُطبَّق وحده."""
    if len(w) < 3:
        return None
    cands = {}
    for i in range(len(w) + 1):                     # حرفٌ سقط
        for d in LETTERS:
            cands.setdefault(w[:i] + d + w[i:], (i, d, "ins"))
    if len(w) > 3:                                  # حرفٌ زائد (لا تُقصَّر كلمةٌ ثلاثيّةٌ إلى حرفين)
        for i in range(len(w)):
            cands.setdefault(w[:i] + w[i + 1:], (i, w[i], "del"))
    for i, c in enumerate(w):                       # نقطٌ مبدَّل
        for d in _DOT.get(c, ""):
            if d != c:
                cands.setdefault(w[:i] + d + w[i + 1:], (i, d, "sub"))
    alt = px[1] if px is not None else None
    scored = []
    for a, (i, d, op) in cands.items():
        if a == w or not _known(a, lex):
            continue
        f = _freq(a, lex)
        before = bool(alt is not None and prev and alt.has(prev, a))
        after = bool(alt is not None and nxt and alt.has(a, nxt))
        scored.append(((before and after) + (before or after), f, (i, d, "قبل" if before else "بعد" if after else None, op)))
    if not scored:
        return None
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top, f, found = scored[0]
    rival = next((x[1] for x in scored[1:] if x[0] == top), 0)
    if top:                                         # شاهدٌ من الجارتين: يكفي أن يفضُل منافسَه في الحكم نفسه
        return found if f >= 2 * rival or (rival == 0) else None
    return found if f >= NEAR_MIN and f >= NEAR_LEAD * max(1, rival) else None


def marks(tokens: list, pair_min: int = PAIR_MIN, alts: list = None) -> list:
    """لكلّ كلمةٍ من كلمات النصّ المتتابعة: 0 لا تُعلَّم، 1 لا يعرفها القاموس، 2 معروفةٌ غريبةٌ في موضعها (السياق).

    الجارةُ أقربُ كلمةٍ قبلها أو بعدها؛ وعلامةُ الترقيم المنفردة لا تقطع الجوار (كما في بناء الفهرس)، والرقمُ يقطعه.
    وبلا فهرس أزواج (قاموسٌ قديم) لا يكون إلّا 0 و1 كما كان.
    وإن أُعطيت alts (قائمةٌ بطول tokens) كُتب فيها لكلّ كلمةٍ عُلّمت 2 بديلُها كما يعيده _odd، ولكلّ كلمةٍ عُلّمت 1
    أقربُ كلمةٍ يعرفها القاموس كما يعيده _near (إن وُجدت)، ولغيرهما None.
    """
    lex, px = _load() or {}, _pairs()
    parts = [arabic.normalize(t).split() for t in tokens]
    out = [0 if _known("".join(_WORD.findall("".join(ps))), lex) else 1 for ps in parts]
    full = [i for i, ps in enumerate(parts) if ps]
    for k, i in enumerate(full):
        ps = parts[i]
        if len(ps) != 1 or not _WORD.fullmatch(ps[0]) or (out[i] and alts is None) or (not out[i] and px is None):
            continue
        prev = parts[full[k - 1]][-1] if k else None
        nxt = parts[full[k + 1]][0] if k + 1 < len(full) else None
        prev = prev if prev and _WORD.fullmatch(prev) else None
        nxt = nxt if nxt and _WORD.fullmatch(nxt) else None
        if out[i]:              # لا يعرفها القاموس: يُقترح أقربُ ما يعرفه (حرفٌ سقط أو زاد أو نقطٌ مبدَّل)، ويبقى تعليمُها كما هو
            if lex:
                alts[i] = _near(ps[0], prev, nxt, lex, px)
            continue
        found = _odd(ps[0], prev, nxt, lex, px, pair_min)
        if found:
            out[i] = 2
            if alts is not None:
                alts[i] = found
    return out


def suggest(token: str, found) -> str:
    """البديلُ مكتوبًا في الكلمة كما قُرئت: يُبدَل الحرفُ وحده، ويبقى ما سواه (الهمزاتُ والتاءُ المربوطة والحركات والترقيم).
    found ما يعيده _odd أو _near لكلمةٍ واحدةٍ من tokens. وإن لم تتّفق حروفُ الكلمة وتطبيعُها عُرض البديلُ مطبَّعًا."""
    i, d, _side = found[:3]
    op = found[3] if len(found) > 3 else "sub"
    letters = [k for k, ch in enumerate(token) if _ARABIC.match(ch)]
    norm = "".join(_WORD.findall(arabic.normalize(token)))
    cut = 0 if op == "ins" else 1
    if len(letters) != len(norm) or i > len(letters) or (op != "ins" and i == len(letters)):
        return norm[:i] + ("" if op == "del" else d) + norm[i + cut:]
    if op == "ins":             # الحرفُ الساقطُ قبل الحرف i (أو بعد آخر حرف)
        k = letters[i] if i < len(letters) else letters[-1] + 1
        while i == len(letters) and k < len(token) and not _ARABIC.match(token[k]) and "ً" <= token[k] <= "ْ":
            k += 1              # حركاتُ الحرف الأخير تبقى معه
        return token[:k] + d + token[k:]
    k = letters[i]
    if op == "del":             # يُحذف الحرفُ الزائد وحركاتُه
        e = k + 1
        while e < len(token) and "ً" <= token[e] <= "ْ":
            e += 1
        return token[:k] + token[e:]
    return token[:k] + d + token[k + 1:]


def doubt(word: str, prev: str = None, nxt: str = None) -> bool:
    """أمشكوكٌ في الكلمة بين جارتيها؟ لا يعرفها القاموس، أو يعرفها وهي غريبةٌ في موضعها ولها بديلٌ يناسبه."""
    return bool(marks([prev or "0", word, nxt or "0"])[1])
