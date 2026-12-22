"""قارئُ بي دي إف والصور: نصُّ الملفّ أوّلًا، ثمّ القراءةُ الآليّة لما لا نصَّ فيه (من «سَبْر الوارث»).

لكلّ صفحة:
  ١) يُستخرج نصُّها المضمَّن بأسطره وأحجام خطّه.
  ٢) إن قلّ (أقلّ من ٢٥ حرفًا: صفحةٌ مصوَّرة) أو فسد (خريطةُ حروفٍ مكسورة في الملفّ) قُرئت صورتُها آليًّا.
  ٣) إن ظهرت الكلماتُ معكوسة (ملفٌّ حفظ العربيّة بترتيب رسمها) قُلبت الأسطر.
  ٤) تُقسم الصفحة: رأسٌ ومتنٌ وحاشيةٌ ورقمٌ مطبوع (layout.py).
والصورُ (png وjpg وtif…) تُفتح كتابًا صفحاتُه مصوَّرةٌ كلُّها.
"""
import arabic
from readers import ReaderError, make_page
from readers import glyphmap, layout, notes, tanqiya
from readers.arabic_pdf import best_lines, mushaf_pieces, sample_bias

try:
    import pymupdf as fitz          # الاسمُ الجديد للمكتبة
except ImportError:  # pragma: no cover
    try:
        import fitz                 # اسمُها في النسخ الأقدم
    except ImportError:
        fitz = None

TOOL_MARKERS = ("microsoft word", "acdsee", "proprint", "acrobat", "scanner", "untitled", "print job",
                ".pdf", ".doc", ".tif", "adobe", "pdf-xchange", "abbyy", "nitro")
OCR_LONG_SIDE = 3000       # طولُ الصورة المقروءة آليًّا بالنقاط الضوئيّة (سَبْر الوارث قاس ١٨٠٠ فرفعها لدقّة الطباعة القديمة)
TEXT_LAYER_MIN = 0.88     # دون هذا التوافقِ مع القراءة الآليّة يُعدّ نصُّ الملفّ معيبًا
FOOT_ZOOM_MAX = 8.0        # أقصى تكبيرٍ للحاشية المقروءة وحدها (المتنُ أقصاه ٦)
MUSHAF_ZOOM = 6.0          # تكبيرُ موضع خطّ المصحف للقراءة الآليّة (قيس على الصفحة 03: ٤ و٨ أسوأ)
HIDDEN_COVER = 0.8         # صورةٌ تغطّي هذا القدرَ من الصفحة فأكثر: صفحةٌ مصوَّرة (hidden_scan)
MIN_LETTERS = 25           # أقلُّ من هذا في نصّ الملفّ: الصفحةُ مصوَّرة


def usable_meta(raw) -> str:
    """بياناتُ الملفّ تكذب كثيرًا («ACDSee ProPrint Job»، ترميزٌ مكسور): لا تُقبل إلّا عربيّةً صالحة."""
    v = (raw or "").strip()
    if not (4 <= len(v) <= 300) or v.startswith("<") or any(m in v.lower() for m in TOOL_MARKERS):
        return ""
    q = arabic.quality(v)
    return arabic.clean_raw(v) if q["letters"] >= 3 and q["arabic"] >= 0.4 else ""


def spread_gutter(page):
    """صورةٌ فيها صفحتان متجاورتان (عرضُها أكبرُ من طولها): موضعُ الفاصل بينهما نسبيًّا (٠–١)، أو None.
    الفاصلُ أعرضُ شريطٍ رأسيٍّ خالٍ من الحبر (أو ظلُّ الكعب الأسود) قربَ الوسط، بين ربع العرض وثلاثة أرباعه.
    قيس على كتابين مصوَّرين صفحتين في صورة (٨٠ صفحة): يقع الفاصلُ بين الصفحتين، أو في الصفحة البيضاء إن كانت إحداهما فارغة."""
    W, H = page.rect.width, page.rect.height
    if W < H * 1.15:
        return None
    z = 400 / W
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, alpha=False)
    w, h, s, st = pix.width, pix.height, pix.samples, pix.stride
    y0, y1 = int(h * 0.12), int(h * 0.88)
    col = [sum(1 for y in range(y0, y1) if s[y * st + x] < 140) / max(1, y1 - y0) for x in range(w)]
    ink = sorted(c for c in col[int(w * .1):int(w * .9)] if c > 0.005)
    med = ink[len(ink) // 2] if ink else 0
    empty = [c <= max(0.004, med * 0.08) or c > 0.85 for c in col]
    runs, x, end = [], int(w * .25), int(w * .75)
    while x < end:
        if empty[x]:
            a = x
            while x < end and empty[x]:
                x += 1
            runs.append((x - a, (a + x) / 2 / w))
        x += 1
    if not runs:
        return None
    width, center = max(runs, key=lambda r: r[0] - abs(r[1] - .5) * w * 0.3)
    return center if width >= w * 0.02 else None


class PdfBook:
    def __init__(self, path, kind: str, ocr=None, preset=None):
        """preset: ما قرّرته عمليّةٌ أخرى فتحت الكتابَ نفسَه (مصوَّرٌ؟ نصُّه معيب؟)، فلا يُعاد فحصُه (readers/parallel.py)."""
        self.path = str(path)
        if fitz is None:
            raise ReaderError("مكتبةُ قراءة بي دي إف غير منصّبة: أعد التنصيب.")
        try:
            self.doc = fitz.open(str(path))
        except Exception as e:
            raise ReaderError("تعذّر فتحُ الملفّ: %s" % e)
        if self.doc.needs_pass:
            raise ReaderError("الملفُّ محميٌّ بكلمة سرّ.")
        self.kind, self.ocr = kind, ocr
        # خريطةُ الحروف المعيبة في ملفّات وورد تُصلَح من الخطّ المضمَّن، في الذاكرة، قبل أيّ قراءة (glyphmap.py).
        # وفحصُ النصّ بالصورة بعده كما كان: فإن بقي معيبًا قُرئ آليًّا.
        try:
            self.fixed = glyphmap.repair(self.doc) if kind == "pdf" else 0
        except Exception:
            self.fixed = 0
        self.unit, self.approx = "صفحة", False
        self.total = self.doc.page_count
        md = self.doc.metadata or {}
        self.title = usable_meta(md.get("title")) if kind == "pdf" else ""
        self.author = ""                   # مؤلّفُ الملفّ في بياناته كثيرًا ما يكون ناسخَه: تلميحٌ لا مؤلّف
        self.hints = {k: usable_meta(md.get(k)) for k in ("title", "author", "subject")} if kind == "pdf" else {}
        if self.fixed:      # نصُّه أُعيد بناؤه من خطّه المضمَّن: يُعلَّم فيه المشكوك فيه (wajiha.api_words)، ولا يدخل القاموس
            self.hints["glyphmap"] = self.fixed
        self.toc = []
        if preset is not None:
            self.scanned_guess, self.force_ocr, self.bias = preset["scanned_guess"], preset["force_ocr"], preset["bias"]
            return
        if kind == "pdf":
            try:
                for lvl, t, pg in self.doc.get_toc(simple=True):
                    t = arabic.clean_raw(t or "")
                    if t and 1 <= pg <= self.total:
                        self.toc.append((lvl, t, pg))
            except Exception:
                self.toc = []
        self.scanned_guess = kind == "image" or self._guess_scanned()
        self.bias = [0, 0, 0] if self.scanned_guess else sample_bias(self.doc, fitz, self.total)
        self.force_ocr = False
        self._hidden = 0
        if kind == "pdf" and not self.scanned_guess and ocr is not None and ocr.ok:
            score = self._text_layer_score()
            if score is None and self._hidden:
                # صفحاتُ العيّنة كلُّها مصوَّرةٌ تحت طبقة قراءةٍ آليّةٍ قديمةٍ خفيّة: كتابٌ مصوَّر، تُقرأ صورُه
                self.force_ocr, self.scanned_guess = True, True
                self.hints["note"] = "صفحاتُه مصوَّرةٌ تحت نصٍّ خفيٍّ من قراءةٍ آليّةٍ قديمة، فقُرئت صورُها آليًّا"
            elif score is not None and score < TEXT_LAYER_MIN:
                # نصُّ الملف المضمَّن معيب (حروفٌ ناقصة أو مقطَّعة، كما في ملفّاتٍ حُفظت من وورد): تُقرأ صورةُ كلّ صفحة بدله
                self.force_ocr, self.scanned_guess = True, True
                self.hints["note"] = "نصُّ الملفّ المضمَّن معيب (توافقُه مع الصورة %d٪) فقُرئت صفحاتُه آليًّا" % round(score * 100)

    def _text_layer_score(self):
        """يقابل نصَّ الملفّ المضمَّن بالقراءة الآليّة لصورة أربع صفحاتٍ من الكتاب: نسبةُ كلمات النصّ المضمَّن الموجودة في
        ما قرأته الآلةُ من الصورة. السليمُ ٠٫٩٢ فأكثر في ما قيس، والمعيبُ دون ٠٫٨٥. ويعيد None إن لم تتّسع العيّنة."""
        if self.total < 1:
            return None
        sc = []
        for f in (0.2, 0.4, 0.6, 0.8):
            i = min(self.total - 1, int(self.total * f))
            try:
                page = self.doc[i]
                if hidden_scan(page, fitz):     # تُقرأ صورتُها وحدها في كلّ حال، فلا تشهد على نصّ الكتاب
                    self._hidden += 1
                    continue
                lines, _ = best_lines(page, fitz, self.bias)
                mine = [w for w in arabic.normalize(" ".join(l["t"] for l in lines)).split() if len(w) > 1]
                if len(mine) < 30:
                    continue
                W, H = page.rect.width or 1, page.rect.height or 1
                side = min(OCR_LONG_SIDE, getattr(self.ocr, "max_side", None) or OCR_LONG_SIDE)
                z = max(1.0, min(6.0, side / max(W, H)))
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, alpha=False)
                theirs = {w for g in self.ocr.recognize(pix.tobytes("png"))
                          for w in arabic.normalize(g["text"]).split() if len(w) > 1}
                sc.append(sum(1 for w in mine if w in theirs) / len(mine))
            except Exception:
                continue
        return sum(sc) / len(sc) if sc else None

    def _guess_scanned(self) -> bool:
        """عيّنةٌ من خمس صفحاتٍ متباعدة: أفيها نصٌّ مضمَّن؟ (لترتيب القراءة: النصّيُّ أوّلًا لأنّه أسرع)."""
        if not self.total:
            return False
        idx = sorted({min(self.total - 1, int(self.total * f)) for f in (0.1, 0.3, 0.5, 0.7, 0.9)})
        letters = 0
        for i in idx:
            try:
                letters += sum(1 for c in self.doc[i].get_text("text") if c.isalpha())
            except Exception:
                pass
        return letters / len(idx) < MIN_LETTERS

    def close(self) -> None:
        try:
            self.doc.close()
        except Exception:
            pass

    def pages(self, start: int = 1):
        # الكتابُ الذي تُقرأ صفحاتُه كلُّها آليًّا (مصوَّر، أو نصُّه معيب) يُقرأ بعدّة عمليّاتٍ معًا حيث يُتاح
        if self.kind == "pdf" and self.scanned_guess and self.ocr is not None and self.ocr.ok:
            from readers import parallel
            yield from parallel.pages(self, start)
            return
        for i in range(max(0, start - 1), self.total):
            yield self.read(i)

    # ───────────────────── الصفحة ─────────────────────

    def read(self, i: int) -> dict:
        n = i + 1
        try:
            page = self.doc[i]
        except Exception as e:
            return make_page(n, method="error", weak=True, body="", head="تعذّرت قراءةُ الصفحة: %s" % e)
        lines, self.last_variant = ([], None) if self.kind == "image" else best_lines(page, fitz, self.bias)
        raw = "\n".join(l["t"] for l in lines)
        q = arabic.quality(raw)
        needs_ocr = self.kind == "image" or q["letters"] < MIN_LETTERS or arabic.is_garbage(q) or self.force_ocr
        if not needs_ocr and self.kind == "pdf" and hidden_scan(page, fitz):
            needs_ocr = True        # صفحةٌ مصوَّرةٌ تحت نصٍّ خفيّ، ولو كان الكتابُ نصّيًّا
        # تعذّر بناءُ السطر في كتابٍ تغلب فيه الصيغةُ المبنيّة: فنصُّه كما هو معيبٌ (مركّباتٌ معكوسة)، والقراءةُ الآليّة أصدق
        if self.last_variant == "تعذّر البناء" and max(self.bias[1], self.bias[2]) > self.bias[0]:
            needs_ocr = True
        if needs_ocr:
            if self.ocr is not None and self.ocr.ok:
                return self._ocr(page, n)
            # بلا قراءةٍ آليّة: يُحفظ ما وُجد، وتُعلَّم الصفحة ضعيفة إن كان فيها شيءٌ لم يُقرأ
            has_image = bool(page.get_images(full=False)) if self.kind != "image" else True
            if not lines:
                return make_page(n, method="none", weak=has_image)
        if self.last_variant in ("كما هو", "تعذّر البناء") and arabic.looks_reversed(arabic.normalize(raw)):
            for l in lines:
                l["t"] = arabic.unreverse_line(l["t"])
        lines += self._mushaf(page)
        rec = layout.split_page(lines, ocr=False)
        for k in ("head", "body", "foot"):
            rec[k] = fix_allah(rec[k])
        return make_page(n, rec["body"], rec["foot"], rec["head"], rec["printed"], "text", None, rec["boxes"],
                         weak=arabic.is_garbage(q), catch=rec.get("catch"))

    def _mushaf(self, page) -> list:
        """الآياتُ المكتوبةُ بخطّ المصحف (QCF): رموزُه كلماتٌ مرسومةٌ لا حروفَ لها في الملفّ، فتُقرأ صورةُ موضعها وحده آليًّا،
        ثمّ تُطابَق بآيات القرآن (ayat.mushaf): فإن صحّت المطابقةُ أُخذ لفظُ الآيات من النصّ المرفق، وإلّا بقي ما قرأته الآلة.
        وبلا قراءةٍ آليّة لا يُكتب لها شيء (كانت تُستخرج رموزًا لا معنى لها). ← قطعُ أسطرٍ تُضمّ إلى أسطر الصفحة."""
        pieces = mushaf_pieces(page, fitz)
        if not pieces or self.ocr is None or not self.ocr.ok:
            return []
        W, H = page.rect.width or 1, page.rect.height or 1
        side = getattr(self.ocr, "max_side", None) or OCR_LONG_SIDE
        words, spans = [], []
        for p in pieces:
            r = p["rect"] + (-3, -4, 3, 4)
            r &= page.rect
            z = max(1.0, min(MUSHAF_ZOOM, side / max(r.width or 1, r.height or 1)))
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=r, colorspace=fitz.csGRAY, alpha=False)
                got = self.ocr.recognize(pix.tobytes("png"))
            except Exception:
                got = []
            # كلماتُ القطعة من اليمين، وإن قسمتها الآلةُ أسطرًا
            ws = sorted((w for g in got for w in (g.get("words") or [{"t": g["text"], "x": g["x"], "w": g["w"]}])),
                        key=lambda w: -(w["x"] + w["w"]))
            toks = [t for w in ws for t in arabic.clean_raw(w["t"]).split()]
            spans.append((len(words), len(words) + len(toks)))
            words += toks
        if not words:
            return []
        import ayat
        try:
            got = ayat.mushaf(words)
        except Exception:
            got = None
        out_words, where = got if got else (words, {k: k for k in range(len(words))})
        out = []
        for q, (p, (a, b)) in enumerate(zip(pieces, spans)):
            if a == b:
                continue
            nxt = next((spans[k][0] for k in range(q + 1, len(spans)) if spans[k][0] < spans[k][1]), None)
            t = " ".join(out_words[where[a]: where[nxt] if nxt is not None else len(out_words)])
            if not t.strip():
                continue
            r = p["rect"]
            out.append({"t": t, "x": r.x0 / W, "y": r.y0 / H, "w": r.width / W, "h": max(1e-4, r.height / H),
                        "size": p["size"], "pw": W, "sp": True, "spl": True, "spr": True, "mushaf": bool(got)})
        return out

    def _ocr(self, page, n: int) -> dict:
        """الصفحةُ المصوَّرة صفحتين في صورةٍ واحدة تُقرأ كلُّ صفحةٍ منها وحدها، اليمنى ثمّ اليسرى،
        فلا تختلط أسطرُهما؛ ويبقى رقمُ صفحة الملفّ واحدًا، ومواضعُ الكلمات على الصورة كلّها."""
        g = spread_gutter(page)
        if g is None:
            return self._ocr_one(page, n)
        R = page.rect
        parts = [self._ocr_one(page, n, fitz.Rect(R.x0 + R.width * g, R.y0, R.x1, R.y1)),    # اليمنى أوّلًا
                 self._ocr_one(page, n, fitz.Rect(R.x0, R.y0, R.x0 + R.width * g, R.y1))]
        if any(p["head"].startswith("تعذّرت القراءةُ الآليّة") for p in parts):
            return self._ocr_one(page, n)
        full = [p for p in parts if p["body"].strip() or p["foot"].strip()] or parts[:1]
        join = lambda k, sep: sep.join(p[k] for p in full if p[k].strip())
        confs = [p["conf"] for p in full if p["conf"] is not None]
        return make_page(n, join("body", "\n"), join("foot", "\n"), join("head", " · "),
                         next((p["printed"] for p in full if p["printed"]), None), "ocr",
                         round(sum(confs) / len(confs), 3) if confs else None,
                         [b for p in full for b in (p["boxes"] or [])], any(p["weak"] for p in full),
                         catch=full[-1].get("catch"))

    def _ocr_one(self, page, n: int, clip=None) -> dict:
        R = page.rect
        C = clip or R
        side = min(OCR_LONG_SIDE, getattr(self.ocr, "max_side", None) or OCR_LONG_SIDE)
        # الدقّةُ دقّةُ الصورة كلّها وإن قُرئ نصفُها: قيس التكبيرُ على عشر صفحاتٍ فلم يُحسّن، وغيّر مواضعَ الخطأ
        z = max(1.0, min(6.0, side / max(R.width or 1, R.height or 1)))
        try:
            pix = page.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, alpha=False, clip=clip)
            got = self.ocr.recognize(_prepared_png(pix))
        except Exception as e:
            return make_page(n, method="ocr", weak=True, head="تعذّرت القراءةُ الآليّة: %s" % e)
        lines = self._ocr_lines(got, R, C)
        if not lines:
            return make_page(n, method="ocr", conf=0.0, weak=False)
        marks = notes.markers(page) if self.kind == "pdf" else []
        if marks:
            notes.merge(lines, marks)      # أرقامُ الحواشي من نصّ الملفّ، لا من القراءة
            lines = [l for l in lines if l["t"].strip()]
        raw = "\n".join(l["t"] for l in lines)
        order = "letters" if arabic.looks_reversed(arabic.normalize(raw)) else (
            "words" if getattr(self.ocr, "word_order_check", False) and looks_word_reversed(arabic.normalize(raw)) else None)
        _reorder(lines, order)
        try:
            rules = layout.find_rules(pix.samples, pix.width, pix.height, pix.stride)
        except Exception:
            rules = []
        rec = layout.split_page(lines, ocr=True, rules=rules)
        if rec["foot"].strip() and tanqiya.enabled("foot"):
            rec = self._foot_again(page, R, C, z, side, lines, rules, marks, order, rec) or rec
        confs = [l["conf"] for l in lines if l.get("conf") is not None]
        conf = round(sum(confs) / len(confs), 3) if confs else None
        q = arabic.quality(rec["body"] + "\n" + rec["foot"])
        # ثقةُ أداة الماك في العربيّة بين ٠٫٣ و٠٫٥ والنصُّ صالح (قيس على كتابين مصوَّرين)؛ فالضعيفُ ما دون ٠٫٢٥ أو ما فسد
        weak = (conf is not None and conf < 0.25) or arabic.is_garbage(q)
        return make_page(n, rec["body"], rec["foot"], rec["head"], rec["printed"], "ocr", conf, rec["boxes"], weak,
                         catch=rec.get("catch"))

    @staticmethod
    def _ocr_lines(got: list, R, C) -> list:
        """أسطرُ القراءة الآليّة لموضعٍ C من الصفحة R ← أسطرٌ بمواضعَ نسبيّةٍ من الصفحة كلّها."""
        ox, oy = (C.x0 - R.x0) / (R.width or 1), (C.y0 - R.y0) / (R.height or 1)
        sx, sy = C.width / (R.width or 1), C.height / (R.height or 1)
        if (ox, oy, sx, sy) != (0, 0, 1, 1):
            for g in got:
                g["x"], g["w"], g["y"], g["h"] = ox + g["x"] * sx, g["w"] * sx, oy + g["y"] * sy, g["h"] * sy
                for w in g.get("words") or []:
                    w["x"], w["w"], w["y"], w["h"] = ox + w["x"] * sx, w["w"] * sx, oy + w["y"] * sy, w["h"] * sy
        return [{"t": arabic.clean_raw(g["text"]), "x": g["x"], "y": g["y"], "w": g["w"], "h": g["h"],
                 "size": g["h"], "conf": g.get("conf"), "words": g.get("words")} for g in got if g.get("text", "").strip()]

    def _foot_again(self, page, R, C, z, side, lines, rules, marks, order, rec):
        """الحاشيةُ تُقرأ ثانيةً وحدها مكبَّرة: خطُّها أصغرُ من المتن، فيصغر في الصورة عمّا يحسن المحرّكُ قراءتَه.
        تُقصّ من أعلى أوّل سطرٍ منها إلى أسفل آخره بعرض الصفحة، وتُكبَّر حتّى يبلغ طولُها حدَّ الصورة (وضعفُ التكبير أقصاه).
        وتُستبدل أسطرُها بما قُرئ، ثمّ تُقسم الصفحةُ من جديد. وإن قلّ ما قُرئ عمّا كان، أو تغيّر المتن، بقيت القراءةُ الأولى."""
        fb = [b for b in rec["boxes"] if b["l"] == "f"]
        if not fb:
            return None
        hs = sorted(b["h"] for b in fb)
        pad = hs[len(hs) // 2] * 0.4
        y0, y1 = max(0.0, min(b["y"] for b in fb) - pad), min(1.0, max(b["y"] + b["h"] for b in fb) + pad)
        # بين أعلى الحاشية وآخر سطرٍ من المتن: لا يُقصّ من المتن شيء
        above = [l["y"] + l["h"] for l in lines if l["y"] + l["h"] / 2 < min(b["y"] for b in fb)]
        if above:
            y0 = max(y0, max(above) + 0.002)
        F = fitz.Rect(C.x0, R.y0 + R.height * y0, C.x1, R.y0 + R.height * y1) & C
        if F.is_empty or F.height < 4:
            return None
        # تُكبَّر بقدر ما صغر خطُّها عن المتن (نسبةُ ارتفاع أسطرهما)، فتُقرأ حروفُها بالحجم الذي تُقرأ به حروفُ المتن
        bh = sorted(b["h"] for b in rec["boxes"] if b["l"] == "b")
        if not bh:
            return None
        ratio = bh[len(bh) // 2] / (hs[len(hs) // 2] or 1)
        z2 = min(FOOT_ZOOM_MAX, z * min(2.0, ratio), side / max(F.width, F.height))
        if z2 < z * 1.15:           # خطُّ الحاشية كخطّ المتن، أو لا تكبيرَ يُذكر: تبقى القراءةُ الأولى
            return None
        try:
            fpix = page.get_pixmap(matrix=fitz.Matrix(z2, z2), colorspace=fitz.csGRAY, alpha=False, clip=F)
            got = self.ocr.recognize(_prepared_png(fpix))
        except Exception:
            return None
        new = self._ocr_lines(got, R, F)
        if not new:
            return None
        if marks:
            notes.merge(new, [m for m in marks if y0 <= (m["y0"] + m["y1"]) / 2 <= y1])
            new = [l for l in new if l["t"].strip()]
        _reorder(new, order)
        keep = [l for l in lines if not (y0 <= l["y"] + l["h"] / 2 <= y1)]
        rec2 = layout.split_page(keep + new, ocr=True, rules=rules)
        letters = lambda t: sum(1 for ch in t if "ء" <= ch <= "ي")
        if rec2["body"] != rec["body"] or letters(rec2["foot"]) < 0.8 * letters(rec["foot"]):
            return None
        return rec2

    def render(self, n: int, zoom: float = 2.0):
        """صورةُ الصفحة (لأداة الصور)."""
        page = self.doc[n - 1]
        return page, page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)


# لفظُ الجلالة في ملفّات وورد: يُرسم بحرفٍ مركّب يُحفظ في نصّ الملفّ «للا» بلا هاء، فيُقرأ «اللَ».
# و«الل» ليست كلمةً عربيّة، فلا تأتي إلّا من هذا: تُردّ الهاء (وما قبلها من حرف عطفٍ أو جرّ أو قسَمٍ يبقى)
_ALLAH = __import__("re").compile(r"(?<![ء-ي])([وفبت]{0,2}الل)([ً-ْ]*)(?![ء-يً-ْ])")


def _reorder(lines: list, order) -> None:
    """أسطرُ قراءةٍ معكوسة: «letters» حروفُها مقلوبة، و«words» كلماتُها في ترتيبٍ معكوس."""
    for l in lines:
        if order == "letters":
            l["t"] = arabic.unreverse_line(l["t"])
            l.pop("words", None)       # تغيّر النصّ عن الكلمات المقروءة: لا مواضعَ للكلمات
        elif order == "words":
            l["t"] = " ".join(reversed(l["t"].split()))
            if l.get("words"):
                l["words"] = list(reversed(l["words"]))


def _prepared_png(pix) -> bytes:
    """صورةُ القراءة الآليّة بعد تنقيتها (tanqiya: أبيضُ وأسود، وحذفُ الحركات الصغيرة). وإن تعذّرت التنقيةُ قُرئت كما هي."""
    if not (tanqiya.enabled("bin") or tanqiya.enabled("marks")):
        return pix.tobytes("png")
    try:
        img, _info = tanqiya.prepare(pix.samples, pix.width, pix.height, pix.stride)
        return fitz.Pixmap(fitz.csGRAY, pix.width, pix.height, img, 0).tobytes("png")
    except Exception:
        return pix.tobytes("png")


def hidden_scan(page, fitz) -> bool:
    """صفحةٌ مصوَّرةٌ تحت طبقة قراءةٍ آليّةٍ قديمةٍ خفيّة: صورةٌ تغطّي أكثرَ الصفحة، وأكثرُ حروف نصّها لا يُرسم (نمطُ الرسم 3).
    نصُّها ليس ما في الصفحة بل ما قرأه برنامجٌ آخر، وقد يكون حروفًا لاتينيّةً لا معنى لها، فتُقرأ صورتُها.
    قيس على كلّ صفحات مكتبة المجرّب: 466 صفحةً في ثلاثة كتب، ولا صفحةَ في كتابٍ نصّيٍّ سليم."""
    try:
        area = abs(page.rect) or 1
        if not any(abs(fitz.Rect(im["bbox"]) & page.rect) / area > HIDDEN_COVER for im in page.get_image_info()):
            return False
        chars = hidden = 0
        for sp in page.get_texttrace():
            n = sum(1 for c in sp["chars"] if c[0] > 32)
            chars += n
            if sp.get("type") == 3 or sp.get("opacity", 1) == 0:
                hidden += n
        return chars > 0 and hidden / chars > 0.5
    except Exception:
        return False


def fix_allah(t: str) -> str:
    return _ALLAH.sub(lambda m: m.group(1) + m.group(2) + "ه", t) if t else t


_BIGRAMS = [("صلي", "الله"), ("رضي", "الله"), ("رسول", "الله"), ("بسم", "الله"), ("الله", "عليه"),
            ("عليه", "وسلم"), ("قال", "رسول"), ("الله", "تعالي")]


def looks_word_reversed(norm_text: str) -> bool:
    """كلماتُ السطر سليمةٌ وترتيبُها معكوس (قد تفعله بعضُ محرّكات القراءة الآليّة): أزواجٌ شائعةٌ تظهر مقلوبة."""
    w = norm_text.split()
    pairs = list(zip(w, w[1:]))
    fwd = sum(1 for p in pairs if p in _BIGRAMS)
    rev = sum(1 for a, b in pairs if (b, a) in _BIGRAMS)
    return rev >= 2 and rev > 2 * fwd
