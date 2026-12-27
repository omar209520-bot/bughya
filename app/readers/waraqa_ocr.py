"""قارئٌ ثانٍ للكتب القديمة: «ورقة» (Waraqa، رخصة Apache-2.0)، يختاره المستخدم لكتابٍ بعينه، ولا يعمل من نفسه.

يعمل على الجهاز وحده بلا اتّصال: نموذجاه في مجلّد models/waraqa (v1.onnx يقرأ السطر، وlines.onnx يجد الأسطر)، أو حيث يشير
BUGHYA_WARAQA. وهو أبطأُ من محرّك ويندوز وأدقُّ منه كثيرًا في الطباعة القديمة. ويعيد ما يعيده readers/ocr.py، فتُقسم الصفحةُ
(متنٌ وحاشيةٌ ورأس) بالطريقة نفسها.

- القارئُ يعطي لكلّ شريحةٍ من صورة السطر احتمالَ كلّ حرف، ومنها تُؤخذ مواضعُ الكلمات في الصورة واحتمالُ المسافة بين كلّ حرفين.
- ووصلُ الكلمتين وقطعُ الكلمة يُراجَعان بقاموس المستخدم إن كان صالحًا، بشرطين معًا: أن يتردّد القارئُ في المسافة نفسها، وأن
  يعرف القاموسُ ما تصير إليه الكلمة ولا يعرف ما كانت عليه.
- وإن حضر قاموسُ الشيوع (readers/kalimat.py) قام مقام ذلك، ورجّح أيضًا بين حرفين تردّد بينهما القارئ. ولا يُكتب حرفٌ لم يقترحه القارئ.
"""
import os
import pathlib
import re
import sys

ENV = "BUGHYA_WARAQA"
FILES = ("v1.onnx", "lines.onnx")
CUT = 0.5            # احتمالُ المسافة الذي تُكتب عنده
SPLIT_FROM = 0.1     # يُفصل الموصولُ عند مسافةٍ بلغ احتمالُها هذا (قيس من 0.004 إلى 0.1: ما دونه يفصل كلماتٍ صحيحة)
JOIN_TO = 0.9        # ويُوصل المقطوعُ عند مسافةٍ لم يبلغ احتمالُها هذا
TILT = 0.4           # ميلُ الصفحة بالدرجات الذي تُعدَّل عنده صورتُها قبل القراءة (وما دونه لم يُفد تعديلُه في ما قيس)
SIDE = 1280          # الكاشفُ يُسقط بعضَ الأسطر المتلاصقة في صورته المعتادة (960)، فيُبحث عنها في صورةٍ أدقّ. ولا تُؤخذ منها الأسطرُ
                     # كلُّها: قيس على 13 صفحةً مصحَّحة فزاد خطأُ الكلمات من 14.3 إلى 16.1 في المئة، لأنّ حدودَها أضيقُ ممّا تدرّب عليه القارئ
RESCUE = 0.45        # أدنى درجةٍ يُستنقذ بها السطر في الصورة الأدقّ (وحدُّ الكاشف 0.6)
PAD = 0.35           # هامشُ قصاصة السطر عن جانبيه، من ارتفاعه (كما في waraqa.book.analyze.line_crop)
_ENGINE = None


def folder() -> pathlib.Path:
    if os.environ.get(ENV):
        return pathlib.Path(os.environ[ENV])
    base = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else pathlib.Path(__file__).resolve().parents[2]
    return pathlib.Path(base) / "models" / "waraqa"


def missing() -> str:
    """سببُ تعذّره من غير تحميله، أو نصٌّ فارغ إن كان حاضرًا."""
    import importlib.util
    if any(not (folder() / f).is_file() for f in FILES):
        return "ملفّاتُ قارئ «ورقة» ليست في مجلّد البرنامج."
    if any(importlib.util.find_spec(m) is None for m in ("onnxruntime", "cv2", "pyclipper")):
        return "حزمةُ قارئ «ورقة» غير منصّبة."
    return ""


def _bare(w: str) -> str:
    import arabic
    return re.sub("[^ء-ي]", "", arabic.normalize(w))


def cuts(gaps: list, word, known) -> list:
    """مواضعُ بدء الكلمات في سطرٍ حروفُه بترتيب الصورة: gaps احتمالُ المسافة قبل كلّ حرف، وword(i, j) الكلمةُ بين موضعين،
    وknown(كلمة) أيعرفها القاموس (أو None إن لم يصلح القاموس، فيُكتفى باحتمال القارئ)."""
    n = len(gaps)
    at = {i for i in range(1, n) if gaps[i] >= CUT}
    if known is None:
        return sorted(at)
    ends = [0, *sorted(at), n]
    for i, j in zip(ends, ends[1:]):
        if len(_bare(word(i, j))) < 4 or known(word(i, j)):
            continue
        ok = [(gaps[k], k) for k in range(i + 1, j) if gaps[k] >= SPLIT_FROM
              and all(len(_bare(w)) > 1 and known(w) for w in (word(i, k), word(k, j)))]
        if ok:
            at.add(max(ok)[1])
    ends, k = [0, *sorted(at), n], 1
    while k < len(ends) - 1:
        i, m, j = ends[k - 1:k + 2]
        parts = [_bare(word(i, m)), _bare(word(m, j))]
        if (gaps[m] < JOIN_TO and all(parts) and any(len(p) == 1 or not known(p) for p in parts)
                and len(parts[0] + parts[1]) > 2 and known(word(i, j))):
            ends.pop(k)
        else:
            k += 1
    return ends[1:-1]


def rescue(sure: list, maybe: list) -> list:
    """ما وُجد في الصورة الأدقّ (maybe) ولم يُوجد في المعتادة (sure): ما كان في هيئة سطرٍ معتادِ الارتفاع، ولا يزاحم سطرًا ثابتًا.
    ويُمدّ ارتفاعُه إلى ارتفاع أسطر الصفحة، فتكون قصاصتُه كقصاصاتها."""
    if len(sure) < 5:
        return []
    tall = sorted(b[3] - b[1] for b in sure)[len(sure) // 2]
    out = []
    for b in maybe:
        h, cy = b[3] - b[1], (b[1] + b[3]) / 2
        if b in sure or h > 2 * tall or b[2] - b[0] < 3 * h:
            continue
        if any(min(b[2], s[2]) > max(b[0], s[0]) and (s[1] < cy < s[3] or b[1] < (s[1] + s[3]) / 2 < b[3]) for s in sure + out):
            continue
        d = max(0.0, tall - h) / 2
        out.append((b[0], b[1] - d, b[2], b[3] + d))
    return out


class _Waraqa:
    ok, reason, name, word_order_check, max_side = True, "", "ورقة", False, None
    key = "waraqa"           # اسمُه لعمليّات القراءة المتوازية (readers/parallel.py)

    def __init__(self, threads: int):
        import json
        from readers.waraqa_lib.lines import session
        from readers.waraqa_lib.text_lines import DBSettings, TextLineDetector
        self.session = session(folder() / "v1.onnx", threads)
        meta = self.session.get_modelmeta().custom_metadata_map
        self.alphabet = json.loads(meta["alphabet"])
        self.line_height, self.max_width = int(meta.get("line_height", 64)), int(meta.get("max_width", 2048))
        self.finder = TextLineDetector(folder() / "lines.onnx", DBSettings(long_side=960), threads=threads)
        self.space = self.alphabet.index(" ") + 1

    def _chars(self, probs):
        """[(الحرف، شريحتُه، أعلى احتمالٍ للمسافة قبله، شريحةُ تلك المسافة)] بترتيب الصورة من اليسار، ومتوسّطُ الثقة."""
        out, conf, prev, gap, where = [], [], 0, 0.0, 0
        for t, k in enumerate(probs.argmax(-1)):
            if probs[t, self.space] > gap:
                gap, where = float(probs[t, self.space]), t
            if k != 0 and k != self.space:
                if k != prev:
                    out.append((self.alphabet[k - 1], t, gap, where))
                    conf.append(float(probs[t, k]))
                else:
                    conf[-1] = max(conf[-1], float(probs[t, k]))
                gap, where = 0.0, t
            prev = k
        return out, (sum(conf) / len(conf) if conf else 0.0)

    def _map(self, gray, side=None):
        """خريطةُ الكاشف: احتمالُ أن تكون كلُّ نقطةٍ من الصفحة في سطر."""
        from readers.waraqa_lib import text_lines as tl
        f = self.finder
        return f.session.run(None, {f.input_name: tl.preprocess(gray, side or f.settings.long_side)})[0][0, 0]

    def _quads(self, prob, gray, least=None) -> list:
        from dataclasses import replace
        from readers.waraqa_lib import text_lines as tl
        s = self.finder.settings
        return tl.boxes_from_map(prob, gray.shape[1], gray.shape[0], replace(s, box_threshold=least) if least else s)

    def _tilt(self, prob, gray) -> float:
        """ميلُ أسطر الصفحة بالدرجات: وسيطُ ميل الأسطر الطويلة. والسطرُ المائل يدخل في قصاصته بعضُ جاريه فيفسد كلُّه."""
        import math
        found = []
        for q in self._quads(prob, gray):
            (ax, ay), (bx, by), (cx, cy) = (map(float, p) for p in q[:3])
            if math.hypot(bx - ax, by - ay) > 5 * math.hypot(cx - bx, cy - by):
                found.append(math.degrees(math.atan2(by - ay, bx - ax)))
        found.sort()
        a = found[len(found) // 2] if len(found) > 4 else 0.0
        return a if TILT <= abs(a) <= 10 else 0.0

    def _lines(self, prob, gray) -> list:
        """مواضعُ الأسطر: ما وجده الكاشف، وما أسقطه فاستُنقذ من صورةٍ أدقّ."""
        box = lambda q: (float(q[:, 0].min()), float(q[:, 1].min()), float(q[:, 0].max()), float(q[:, 1].max()))
        sure = [box(q) for q in self._quads(prob, gray)]
        return sure + rescue(sure, [box(q) for q in self._quads(self._map(gray, SIDE), gray, RESCUE)])

    def recognize(self, png: bytes):
        import cv2
        import numpy as np
        from readers import kalimat
        from readers.waraqa_lib.bidi import logical_from_visual
        from readers.waraqa_lib.lines import PAD_RIGHT, line_crop, normalize_contrast, scale_to_height
        import lexicon
        common_words = kalimat.load()
        known = lexicon.known if common_words is None and lexicon.ready() else None
        gray = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        H, W = gray.shape
        prob = self._map(gray)
        back, a = None, self._tilt(prob, gray)
        if a:
            turn = cv2.getRotationMatrix2D((W / 2, H / 2), a, 1.0)
            gray = cv2.warpAffine(gray, turn, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            back = cv2.invertAffineTransform(turn)
            prob = self._map(gray)

        def rect(x0, y0, x1, y1) -> dict:
            """الموضعُ في الصورة الأصل: يُردّ مركزُه إلى مكانه قبل التعديل، ويبقى طولُه وعرضُه."""
            if back is not None:
                cx, cy = back @ (((x0 + x1) / 2), ((y0 + y1) / 2), 1.0)
                w, h = x1 - x0, y1 - y0
                x0, y0 = max(0.0, cx - w / 2), max(0.0, cy - h / 2)
                x1, y1 = min(float(W), x0 + w), min(float(H), y0 + h)
            return {"x": float(x0 / W), "y": float(y0 / H), "w": float(max(0.0, x1 - x0) / W), "h": float(max(0.0, y1 - y0) / H)}

        boxes, out = self._lines(prob, gray), []
        for b in boxes:
            crop = line_crop(gray, b, neighbors=boxes)
            if not crop.size:
                continue
            a = scale_to_height(normalize_contrast(crop, gentle=True), self.line_height, self.max_width)
            width = -(-(a.shape[1] + PAD_RIGHT) // 4) * 4
            x = np.zeros((1, 1, a.shape[0], width), np.float32)
            x[0, 0, :, :a.shape[1]] = a
            logp, lengths = self.session.run(None, {"image": x, "widths": np.array([a.shape[1]], np.int64)})
            n = int(lengths[0])
            probs = np.exp(logp[0, :n])
            chars, conf = self._chars(probs)
            if not chars:
                continue
            word = lambda i, j: logical_from_visual("".join(c[0] for c in chars[i:j])).strip()
            if common_words is None:
                at = cuts([c[2] for c in chars], word, known)
            else:
                chars, at = kalimat.refine(probs, chars, self.alphabet, self.space, common_words)
            h = b[3] - b[1]
            left, span = b[0] - PAD * h, b[2] - b[0] + 2 * PAD * h
            place = lambda t: min(b[2], max(b[0], left + span * t / n))
            words, ends = [], [0, *at, len(chars)]
            for i, j in zip(ends, ends[1:]):       # حدُّ الكلمة وسطُ المسافة التي تليها، وطرفُ السطر في آخره
                x0 = place(chars[i][3] + 0.5) if i else b[0]
                x1 = place(chars[j][3] + 0.5) if j < len(chars) else b[2]
                words.append(dict(rect(x0, b[1], x1, b[3]), t=word(i, j)))
            words.reverse()                         # من اليمين
            text = logical_from_visual("".join((" " if i in at else "") + c[0] for i, c in enumerate(chars))).strip()
            toks = text.split()
            if len(toks) == len(words) and all(_bare(t) == _bare(w["t"]) for t, w in zip(toks, words)):
                for t, w in zip(toks, words):       # القوسُ والرقم يُكتبان كما في السطر، لا كما تُعكس الكلمةُ وحدها
                    w["t"] = t
            # السطرُ يُحفظ بموضعه في الصورة المعدَّلة، فتستقيم به قسمةُ الصفحة؛ والكلماتُ بمواضعها في الأصل لتُظلَّل
            out.append({"text": text, "conf": conf, "words": words,
                        "x": b[0] / W, "y": b[1] / H, "w": (b[2] - b[0]) / W, "h": h / H})
        return out


def _yield() -> None:
    """أدنى أولويّةٍ لعمليّة القراءة: لا تأخذ من المعالج إلّا ما تركته برامجُ المستخدم."""
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x00000040)
        except Exception:
            pass


def engine():
    """القارئُ محمَّلًا، أو كائنٌ ok فيه خطأٌ مع السبب."""
    global _ENGINE
    if _ENGINE is None:
        from readers import ocr, parallel
        why = missing()
        if not why:
            try:        # نصفُ الأنوية الحقيقيّة على الأكثر، وبأدنى أولويّة: يعمل المستخدم والقراءةُ جارية
                _ENGINE = _Waraqa(max(1, (os.cpu_count() or 2) // 4 // parallel.workers("waraqa")))
                _yield()
            except Exception as e:
                why = "تعذّر تشغيلُ قارئ «ورقة»: %s" % e
        if why:
            return ocr._None(why)       # لا يُحفظ التعذّر: قد تُنصَّب الملفّات والبرنامجُ مفتوح
    return _ENGINE
