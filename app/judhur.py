"""البحثُ بالجذر: جدولٌ يربط كلَّ كلمةٍ في المكتبة بجذرها، فيُوسَّع لفظُ السؤال إلى صيغه الموجودة في الكتب.

لا يُكتب الجذرُ في جدول البحث (fts)، ولا تُقرأ الكتبُ من جديد: يُبنى جدولُ roots من نصوص الصفحات المحفوظة،
وعند البحث بالجذر تُستبدل كلمةُ السؤال بصيغها كلّها (قال ← يقول، مقالة، فقال، والقول…)، فيمرّ البحثُ
في جدول البحث الحاليّ كما يمرّ بالسوابق اليوم.

استخراجُ الجذر: مرشّحاتُ Tashaphyne (طه زروقي، GPL-3) وجذرُ ISRI (من NLTK، Apache-2.0، منسوخٌ في vendor/isri.py)،
ومعها قواعدُ للمعتلّ؛ ثمّ يُرجَّح بين المرشّحات بالجذر الذي يتكرّر مرشّحًا لأكثر كلمات المكتبة.
وجدولُ التصحيح (data/roots_override.tsv) يغلب على ذلك، وجدولُ ما لا جذر له (data/no_root.tsv) يُخرج الأدواتِ والأعلام.

    maktaba.py roots           يعيد بناء جدول الجذور
    judhur.py قال               جذرُ الكلمة وصيغُها في المكتبة (للتجربة)
"""
import collections
import hashlib
import math
import pathlib
import re
import sys
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import arabic  # noqa: E402

VERSION = "2"                     # يُرفع مع كلّ تغييرٍ في الاستخراج، فيُعاد بناءُ جدول الجذور
DATA = pathlib.Path(__file__).resolve().parent / "data"
OVERRIDE = DATA / "roots_override.tsv"
NO_ROOT = DATA / "no_root.tsv"
WEAK = 0.3                        # وزنُ ما يُشتقّ بقواعد المعتلّ (لا تظهر حروفُه كلُّها في الكلمة)
LIMIT = 400                       # أكثرُ الصيغ لكلّ كلمة: مجموعةُ OR من ٥٠٠ صيغة نحو ٠٫٠٧ ثانية في البحث

SCHEMA = """
CREATE TABLE IF NOT EXISTS roots(
  form TEXT NOT NULL,
  root TEXT NOT NULL,
  n INTEGER DEFAULT 0,
  src TEXT,
  PRIMARY KEY(form, root)
);
CREATE INDEX IF NOT EXISTS roots_root ON roots(root);
"""

# ما يُحذف قبل استخراج الجذر: الحركاتُ وعلاماتُ الضبط والتطويل. والهمزاتُ تبقى (توحيدُها يُفسد الجذر: يؤمنون ← يومنون)
_DROP = {c: None for c in (*range(0x0610, 0x061B), *range(0x064B, 0x0660), 0x0670, 0x0640, *range(0x06D6, 0x06EE),
                           0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x061C)}
_LETTERS = re.compile("[ء-يٱ]+")
_HAMZA = str.maketrans({"أ": "ء", "إ": "ء", "ؤ": "ء", "ئ": "ء", "آ": "ء", "ٱ": "ا", "ى": "ي", "ة": "ه"})
_WEAK = "اوي"

_stemmer = None
_isri = None
_valid = None
_data = None


def _tools():
    global _stemmer, _isri, _valid
    if _stemmer is None:
        from tashaphyne.stemming import ArabicLightStemmer
        from vendor.isri import ISRIStemmer
        _stemmer, _isri = ArabicLightStemmer(), ISRIStemmer()
        _valid = _stemmer.is_root
    return _stemmer, _isri


def strip(word: str) -> str:
    """الكلمةُ بلا حركاتٍ ولا تطويل، وهمزاتُها باقية."""
    w = word.translate(_DROP)
    if any("ﭐ" <= c <= "﻿" for c in w):
        w = unicodedata.normalize("NFKC", w)
    return w


# أجوفُ بالياء جذرُه في المعاجم بالواو، فيُجمع معه في البحث: قام وأقام والقيامة مع يقوم والقوم
_ALIAS = {"قيم": "قوم", "قيل": "قول", "خيف": "خوف", "ميت": "موت"}


def _root_form(r: str) -> str:
    """صورةُ الجذر الموحّدة: الهمزةُ «ء» في كلّ موضع، والألفُ المقصورة ياء."""
    r = r.translate(_HAMZA)
    if r.startswith("ءا") and len(r) == 4:          # آمن ← ءامن ← ءمن
        r = "ء" + r[2:]
    if r.startswith("ا"):                            # لا يبدأ جذرٌ بألف: ISRI يردّ الهمزةَ الأولى ألفًا (امن ← ءمن)
        r = "ء" + r[1:]
    r = _ALIAS.get(r, r)
    if len(r) == 3 and r[2] in "وي":                 # الناقص: لامُه واوٌ أو ياءٌ يُخطئ فيها الاستخراجُ كثيرًا (صلو/صلي)،
        r = r[:2] + "ى"                              # فتُجمعان في «ى»، وتُعرض «و/ي»
    return r


def _weak(stem: str) -> set:
    """مرشّحاتُ المعتلّ والمهموز من جذعٍ ثلاثيٍّ أو ثنائيّ: قال ← قول وقيل، رمى ← رمي، قائم ← قوم، يعد ← وعد."""
    out = set()
    if len(stem) == 3 and stem[1] in "اويء":         # قال، باع، قيل، قءم (قائم بعد حذف ألف فاعل)
        out |= {stem[0] + c + stem[2] for c in "وي"}
    if len(stem) == 3 and stem[2] in "اىي":          # دعا، رمى، يصلي ← صلي
        out |= {stem[:2] + c for c in "وي"}
    if len(stem) == 2:                               # يعد ← وعد، يرى ← رءي، دع ← دعو، مد ← مدد، يوم ← أيام
        a, b = stem
        out |= {"و" + a + b, a + b + b, a + b + "و", a + b + "ي", a + "و" + b, a + "ي" + b}
        if b in "يى":
            out.add(a + "ءي")
    return out


# أوزانٌ يُقرأ منها الجذرُ مباشرةً (بعد حذف أداة التعريف وحروف العطف والجرّ ولواحق الجمع والتأنيث)
_PATTERNS = [
    (re.compile("^(.)ا(.)(.)$"), lambda g: [g[0] + g[1] + g[2]]),                         # فاعل
    (re.compile("^(.)(.)ا(.)$"), lambda g: [g[0] + g[1] + g[2]]),                         # فعال
    (re.compile("^(.)(.)ي(.)$"), lambda g: [g[0] + g[1] + g[2]]),                         # فعيل
    (re.compile("^م(.)(.)و(.)$"), lambda g: [g[0] + g[1] + g[2]]),                        # مفعول
    (re.compile("^ت(.)(.)ي(.)$"), lambda g: [g[0] + g[1] + g[2]]),                        # تفعيل
    (re.compile("^[اإ](.)(.)ا(.)$"), lambda g: ([c + g[1] + g[2] for c in "ءو"] if g[0] == "ي"
                                            else [g[0] + g[1] + g[2]])),                # إفعال، إيمان ← ءمن
    (re.compile("^[اأ](.)ا(.)$"), lambda g: [g[0] + c + g[1] for c in "وي"]),            # أفعال الأجوف: أيام ← يوم
    (re.compile("^أ(.)(.)ا(.)$"), lambda g: [g[0] + g[1] + g[2]]),                        # أفعال: أموال ← مول
    (re.compile("^مي(.)ا(.)$"), lambda g: ["و" + g[0] + g[1]]),                           # مفعال: ميراث ← ورث
    (re.compile("^مو(.)(.)$"), lambda g: ["و" + g[0] + g[1]]),                            # موعد ← وعد
    (re.compile("^(.)(.)اء$"), lambda g: [g[0] + g[1] + c for c in "ويء"]),              # فعال المهموز: سماء، دعاء
    (re.compile("^است(.)(.)اء$"), lambda g: [g[0] + g[1] + c for c in "وي"]),            # استفعال: استواء ← سوي
    (re.compile("^است(.)(.)ا(.)$"), lambda g: [g[0] + g[1] + g[2]]),                      # استفعال
    (re.compile("^[ام]ست(.)(.)$"), lambda g: [g[0] + g[1] + g[1]]),                       # استفعل المضعّف: استدلّ، مستحبّ
    (re.compile("^[ام]ست(.)(.)(.)$"), lambda g: [g[0] + g[1] + g[2]]),                    # استغفر، مستغفر
    (re.compile("^ا(.)ت(.)ا(.)$"), lambda g: [g[0] + g[1] + g[2]]),                       # افتعال
    (re.compile("^[اينت](.)ت(.)(.)$"), lambda g: [g[0] + g[1] + g[2]]),                   # افتعل: اشترى، يجتمع، ينتظر
    (re.compile("^(.)(.)و(.)$"), lambda g: [g[0] + g[1] + g[2]]),                         # فعول: وجوب، ديون، قبول
    (re.compile("^أ(.)(.)(.)$"), lambda g: [g[0] + g[1] + g[2]]),                         # أفعل: أوصى، أكرم، أعلم
    (re.compile("^أ(.)(.)[ةه]$"), lambda g: [g[0] + g[1] + g[1]]),                        # أفعلة المضعّف: أدلّة، أئمّة
]
_PRE = ("وبال", "وال", "فال", "بال", "كال", "لل", "ال", "وف", "وب", "فب", "ول", "فل", "وك", "و", "ف", "ب", "ل")
_SUF = ("ات", "ين", "ون", "وا", "ان", "ه", "ها", "هم", "ة")


def _bare(w: str) -> set:
    """صورُ الكلمة بلا سوابقها ولواحقها الشائعة (لقراءة الوزن)."""
    out = {w}
    for p in _PRE:
        if w.startswith(p) and len(w) - len(p) >= 3:
            out.add(w[len(p):])
    for x in list(out):
        for sfx in _SUF:
            if x.endswith(sfx) and len(x) - len(sfx) >= 3:
                out.add(x[:-len(sfx)])
    return out


def _patterns(w: str) -> set:
    out = set()
    for b in _bare(w.replace("آ", "ءا")):
        for rx, fn in _PATTERNS:
            m = rx.match(b)
            if m:
                for r in fn(m.groups()):
                    if len(r) == 3:
                        out.add(r)
                        if r[1] in "ءئ":                 # قائم ← قءم ← قوم
                            out |= {r[0] + c + r[2] for c in "وي"}
    return out


def _afta3al(w: str) -> set:
    """وزن افتعل من فاءٍ واويّة: اتّفق ← وفق، الاتّصال ← وصل، يتّقي ← وقي."""
    out = set()
    for pre in ("وال", "فال", "بال", "ال", "و", "ف", ""):
        if w.startswith(pre + "ات") and len(w) - len(pre) >= 4:
            rest = w[len(pre) + 2:]
            core = rest.replace("ا", "") if len(rest) > 2 else rest
            if len(core) >= 2:
                out.add("و" + core[:2])
    for pre in ("ي", "ت", "ن", "م"):                 # يتّقون، المتّقين
        for p2 in ("", "ال", "و", "ف"):
            if w.startswith(p2 + pre + "ت") and len(w) - len(p2) >= 4:
                rest = w[len(p2) + 2:]
                if len(rest) >= 2:
                    out.add("و" + rest[0] + ("ي" if rest[1] in "وي" else rest[1]))
    return out


_PREFIX_LETTER = {"ال", "وال", "فال", "بال", "كال", "لل", "ي", "وي", "في", "لي", "ت", "وت", "فت", "ن", "ون", "فن",
                  "م", "الم", "والم", "بالم", "ا", "وا", "فا", "و", "ف", "ب", "ك", "ل", "س", "وب", "فب", "ول", "فل",
                  "وس", "فس", "فلي", "ولي", "وف", "وك"}


def _without_pronoun(w: str):
    """الكلمةُ بلا ضميرٍ متّصلٍ في آخرها إن طالت بعده (يوافقه ← يوافق، موافقتهم ← موافقت)؛ وإلّا None."""
    core = re.sub("^[وفبك]?ال", "", w)
    for sfx in ("هما", "هم", "هن", "ها", "ه", "كم", "نا"):
        if core.endswith(sfx) and len(core) - len(sfx) >= 4:
            return w[:-len(sfx)]
    return None


def _subseq(a: str, b: str) -> bool:
    it = iter(b)
    return all(c in it for c in a)


def _guessed(w: str, r: str) -> bool:
    """جذرٌ اختاره Tashaphyne من بعيد، فلا يُحسب في التكرار: مضعّفٌ مخمَّن من جذعٍ ثنائيّ (سماء ← سمم)،
    أو أوّلُه حرفُ زيادة (الحج ← لحج، يدعو ← يدع، المصلين ← مصل)، أو آخرُه واوُ الجماعة (قالوا ← قلو)."""
    w = w.translate(_HAMZA)
    if len(r) == 3 and r[1] == r[2] and r[1] * 2 not in w:
        return True
    core = re.sub("^[وفبك]?ال", "", w) if len(w) > 4 else w
    if not _subseq("".join(c for c in r if c not in "ويءىا"), core):
        return True                                   # حروفُ الجذر الأصليّةُ ليست في الكلمة: الدين ← ولد
    i = w.find(r[0])
    if i >= 0 and w[:i + 1] in _PREFIX_LETTER and _subseq(r[1:].replace("ى", ""), w[i + 1:]):
        return True
    if r[-1] == "ه" and _without_pronoun(w):          # يوافقه ← فقه: الهاءُ ضمير
        return True
    if r[-1] == "ت" and w.endswith("ات") and len(re.sub("^[وفبك]?ال", "", w)) >= 4:
        return True                                   # الصفات ← صفت: التاءُ للجمع
    return r[-1] in "ويى" and w.endswith(("وا", "ون", "وه", "ين"))


def candidates(word: str) -> list:
    """مرشّحاتُ جذر الكلمة: [(الجذر، الوزن، مباشر؟)].
    والمباشرُ ما ظهرت حروفُه في الكلمة؛ وهو وحده يُحسب في تكرار الجذر في المكتبة. أمّا ما اشتُقّ بقواعد المعتلّ
    (قال ← قول وقيل) فيُرشَّح ولا يُحسب، وإلّا تساوى الجذران في كلّ كلمةٍ معتلّة فلم يُرجَّح بينهما."""
    st, isri = _tools()
    w = strip(word)
    if len(w) < 2:
        return []
    out = collections.OrderedDict()

    letters = w.translate(_HAMZA)

    def add(r: str, weight: float, direct: bool, sib: bool = True) -> None:
        r = _root_form(r)
        if not (3 <= len(r) <= 4 and all("ء" <= c <= "ي" or c == "ى" for c in r)):
            return
        if sib and len(r) == 3 and r[1] in "وي" and r[1] not in letters[1:]:
            # أجوفُ لم تظهر عينُه في الكلمة (باع، البائع): الواوُ والياءُ سواء، ولا يُحسب أيٌّ منهما في التكرار،
            # فيرجّح بينهما ما ظهرت عينُه في سائر الكلمات (يبيع، البيع)
            direct = False
            add(r[0] + ("ي" if r[1] == "و" else "و") + r[2], weight, False, False)
        old = out.get(r)
        out[r] = (max(old[0], weight) if old else weight, (old[1] if old else False) or direct)

    st.light_stem(w)                                  # يُعاد ضبطُ حال الكائن قبل كلّ كلمة (يحتفظ بحاله بين الكلمات)
    main = st.get_root()
    if main and _valid(main):
        r = _root_form(main)
        if _guessed(w, r):
            add(main, 0.6, False)
        else:
            add(main, 1.0, True)
    for a in st.get_affix_list():
        r = a.get("root") or ""
        if r and _valid(r):
            rr = _root_form(r)
            g = _guessed(w, rr)
            if g and "ال" in (a.get("prefix") or "") and len(rr) == 3 and rr[1] == rr[2]:
                add(r, 0.7, False)                    # الحج ← حجّ: المضعّفُ بعد أداة التعريف أرجحُ من «لحج»
            else:
                add(r, 0.35 if g else 0.8, not g)
        stem = a.get("stem") or ""
        if 2 <= len(stem) <= 3:
            for x in _weak(_root_form(stem) if len(stem) == 3 else stem):
                add(x, WEAK, False)
    try:
        ir = isri.stem(w)
    except Exception:
        ir = ""
    if ir:
        if len(ir) in (3, 4):
            ok = _valid(_root_form(ir)) and not _guessed(w, _root_form(ir))
            add(ir, 0.7 if ok else 0.5, ok)
        if len(ir) in (2, 3):
            for x in _weak(_root_form(ir)):
                add(x, WEAK, False)
    for x in _patterns(w):
        add(x, 0.95, True)
    for b in _bare(w):
        if b != w and len(b) == 3 and b[1] in "اوي":   # فقال ← قال ← قول وقيل
            for x in _weak(b):
                add(x, 0.5, False)
    for b in _bare(w) | {w}:
        if len(b) == 3 and b[2] in "ةه" and b[1] not in "اوي":   # المثالُ المحذوفُ الفاء: هبة ← وهب، دية ← ودى
            add("و" + b[:2], 0.6, False)
        if len(b) == 3 and b[2] in "ةه" and b[1] in "يو":        # الناقص: نية ← نوى
            add(b[0] + "وى", 0.6, False)
    sub = _without_pronoun(w)
    if sub:                                           # يوافقه ← يوافق: الهاءُ ضميرٌ لا من الجذر
        for r, wt, d in candidates(sub):
            add(r, wt * 0.95, d)
    if len(w) == 3 and not any(c in "اويىءأإآؤئة" for c in w) and _valid(w):
        add(w, 1.2, True)                             # كلمةٌ ثلاثيّةٌ مجرّدة هي جذرُ نفسها غالبًا: قلم، مقل، فقه
    m = re.match("^[وف]?[يتنا](..)$", w)
    if m and m.group(1)[1] not in "اوي":                # المثال: يصل ← وصل، يعد ← وعد، يقع ← وقع
        add("و" + m.group(1), 0.5, False)
    for x in _afta3al(w):
        add(x, 0.7, False)
    if main and not out:
        add(main, 0.3, True)
    return [(r, wt, d) for r, (wt, d) in out.items()]


# ───────────────────────── ملفّات البيانات ─────────────────────────

def _read_tsv(path: pathlib.Path) -> list:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return []
    return [line.split("\t") for line in lines if line.strip() and not line.startswith("#")]


def _load():
    global _data
    if _data is None:
        over = {}
        for cols in _read_tsv(OVERRIDE):
            if len(cols) >= 2:
                f, r = arabic.normalize(cols[0]), _root_form(strip(cols[1]).strip())
                if f and r:
                    over.setdefault(f, []).append(r)
        no = {arabic.normalize(c[0]) for c in _read_tsv(NO_ROOT) if c and c[0].strip()}
        _data = (over, no)
    return _data


def fingerprint() -> str:
    h = hashlib.sha1(VERSION.encode())
    for p in (OVERRIDE, NO_ROOT):
        try:
            h.update(p.read_bytes())
        except OSError:
            pass
    return "%s-%s-%s" % (VERSION, arabic.NORM_VERSION, h.hexdigest()[:8])


def _no_root(form: str) -> bool:
    _, no = _load()
    if form in no:
        return True
    for k in (1, 2):                                   # والشافعي، فمحمد، ولمالك
        if len(form) > k + 2 and all(ch in "وفبكل" for ch in form[:k]) and form[k:] in no:
            return True
    if form.startswith(("وال", "فال", "بال", "كال")) and form[1:] in no:
        return True
    return len(form) < 3


# ───────────────────────── البناء ─────────────────────────

def ensure(con) -> None:
    con.executescript(SCHEMA)


def ready(con) -> bool:
    import store
    return store.meta(con, "roots_version") == fingerprint()


def _scan(con, since: int = 0):
    """(لكلّ صيغةٍ مطبَّعة: عددُ ورودها، وأكثرُ صورها الخامّ ورودًا)، وآخرُ رقم صفحة."""
    count = collections.Counter()
    raws = collections.defaultdict(collections.Counter)
    last = since
    for pid, body, foot in con.execute("SELECT id, body, foot FROM pages WHERE id > ? ORDER BY id", (since,)):
        last = pid
        for text in (body, foot):
            if not text:
                continue
            for tok in _LETTERS.findall(strip(text)):
                f = arabic.normalize(tok)
                if not f or " " in f:
                    continue
                count[f] += 1
                raws[f][tok] += 1
    return count, {f: c.most_common(1)[0][0] for f, c in raws.items()}, last


_prior = None


def prior() -> collections.Counter:
    """تكرارُ الجذور في ألفاظ القرآن (data/QURANNODIC.txt، في البرنامج أصلًا): أساسٌ يُضاف إلى تكرارها في المكتبة،
    فلا يضعف الترجيحُ في مكتبةٍ صغيرة."""
    global _prior
    if _prior is None:
        _prior = collections.Counter()
        try:
            text = (DATA / "QURANNODIC.txt").read_bytes().decode("cp1256", errors="ignore")
        except OSError:
            text = ""
        seen = set()
        for tok in _LETTERS.findall(strip(text)):
            f = arabic.normalize(tok)
            if f in seen or _no_root(f):
                continue
            seen.add(f)
            for r, _w, direct in candidates(tok):
                if direct:
                    _prior[r] += 1
    return _prior


def choose(cands: list, score) -> list:
    """الجذرُ المرجَّح: وزنُ المرشّح في لوغاريتم تكراره مرشّحًا مباشرًا في كلمات المكتبة.
    (اللوغاريتم لئلّا يغلب جذرٌ كثيرُ الورود كلَّ كلمةٍ يُرشَّح لها من بعيد: الفقه ← وفق.)"""
    if not cands:
        return []
    ranked = sorted(cands, key=lambda c: (-c[1] * math.log(2 + score.get(c[0], 0)), -c[1]))
    return [ranked[0][0]]


def build(con, progress=None) -> int:
    """يبني جدول الجذور كلَّه من صفحات المكتبة. ويعيد عددَ الصيغ."""
    import store
    ensure(con)
    count, raw, last = _scan(con)
    over, _ = _load()
    cands = {}
    score = collections.Counter(prior())
    for i, f in enumerate(count):
        if f in over or _no_root(f):
            continue
        c = candidates(raw[f])
        cands[f] = c
        for r, _w, direct in c:
            if direct:
                score[r] += 1
        if progress and i % 20000 == 0:
            progress(i, len(count))
    con.execute("DELETE FROM roots")
    rows = []
    for f, n in count.items():
        if f in over:
            rows += [(f, r, n, "override") for r in over[f]]
        elif f in cands:
            rows += [(f, r, n, "auto") for r in choose(cands[f], score)]
    con.executemany("INSERT OR REPLACE INTO roots(form, root, n, src) VALUES (?, ?, ?, ?)", rows)
    store.set_meta(con, "roots_version", fingerprint())
    store.set_meta(con, "roots_last_page", last)
    con.commit()
    return len(rows)


def update(con) -> int:
    """ما جدّ من صيغٍ بعد آخر بناء (بعد كلّ قراءة)؛ وإن تغيّرت البصمةُ أُعيد البناءُ كلّه."""
    import store
    ensure(con)
    if not ready(con):
        return build(con)
    since = int(store.meta(con, "roots_last_page") or 0)
    count, raw, last = _scan(con, since)
    if not count:
        return 0
    over, _ = _load()
    score = collections.Counter(dict(con.execute("SELECT root, COUNT(*) FROM roots GROUP BY root").fetchall()))
    score.update(prior())
    rows, bump = [], []
    have = {r[0] for r in con.execute("SELECT DISTINCT form FROM roots")} if count else set()
    for f, n in count.items():
        if f in have:
            bump.append((n, f))
        elif f in over:
            rows += [(f, r, n, "override") for r in over[f]]
        elif not _no_root(f):
            rows += [(f, r, n, "auto") for r in choose(candidates(raw[f]), score)]
    con.executemany("UPDATE roots SET n = n + ? WHERE form = ?", bump)
    con.executemany("INSERT OR REPLACE INTO roots(form, root, n, src) VALUES (?, ?, ?, ?)", rows)
    store.set_meta(con, "roots_last_page", last)
    con.commit()
    return len(rows)


# ───────────────────────── البحث ─────────────────────────

def roots_of(con, word: str) -> list:
    """جذرُ كلمة السؤال: من الجدول إن كانت في المكتبة، وإلّا من مرشّحاتها مرجَّحةً بجذور المكتبة."""
    f = arabic.normalize(word)
    if not f or _no_root(f):
        return []
    over, _ = _load()
    if f in over:
        return over[f]
    rs = [r[0] for r in con.execute("SELECT root FROM roots WHERE form = ? ORDER BY n DESC", (f,))]
    if rs:
        return rs
    c = candidates(strip(word))
    if not c:
        return []
    q = "SELECT root, COUNT(*) FROM roots WHERE root IN (%s) GROUP BY root" % ",".join("?" * len(c))
    score = collections.Counter(dict(con.execute(q, [r for r, _, _ in c]).fetchall()))
    score.update({r: prior()[r] for r, _, _ in c})
    return choose(c, score)


def forms(con, word: str, limit: int = LIMIT) -> tuple:
    """(صيغُ الكلمة من جذرها في المكتبة مرتّبةً بالورود، وجذورُها، وهل قُطعت القائمة).
    وإن لم يكن لها جذر (أداةٌ أو علمٌ أو كلمةٌ غير معروفة) فالصيغُ فارغة."""
    rs = roots_of(con, word)
    if not rs:
        return [], [], False
    q = ("SELECT form, SUM(n) AS c FROM roots WHERE root IN (%s) GROUP BY form ORDER BY c DESC LIMIT ?"
         % ",".join("?" * len(rs)))
    out = [r[0] for r in con.execute(q, [*rs, limit + 1])]
    cut = len(out) > limit
    out = out[:limit]
    f = arabic.normalize(word)
    if f and f not in out:
        out.insert(0, f)
    return out, rs, cut


def spell(root: str) -> str:
    """الجذرُ للعرض: «ق و ل»، والناقصُ «ص ل و/ي»."""
    return " ".join(root).replace("ى", "و/ي")


def main() -> int:
    from common import setup_io
    import store
    setup_io()
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    con = store.connect()
    ensure(con)
    if not ready(con):
        print("يُبنى جدولُ الجذور…")
        build(con)
    for w in sys.argv[1:]:
        fs, rs, cut = forms(con, w)
        if not rs:
            print("%s: لا جذرَ له (أداةٌ أو علمٌ أو كلمةٌ غير معروفة)" % w)
            continue
        print("%s ← %s: %s%s" % (w, "، ".join(spell(r) for r in rs), "، ".join(fs[:60]),
                                  " …" if cut or len(fs) > 60 else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
