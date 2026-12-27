#!/usr/bin/env python3
"""«بُغية»: صفحةُ بحثٍ في المتصفّح يبحث بها المستخدم في كتبه بنفسه، بلا إنترنت.

  wajiha.py               يشغّل الخادمَ على جهازه (127.0.0.1:8777) ويفتح الصفحة؛ فإن كان يعمل فتحها فقط
  wajiha.py --no-open     بلا فتح المتصفّح (للفحص)

لا تبحث الصفحةُ بنفسها: كلُّ طلبٍ يُمرَّر إلى أدوات المحرّك (bahth · nass · sura · mustalah · maktaba · tadqiq)
بمخرجها --json، فالنتائجُ هي نتائجُها بحروفها. وبياناتُ المستخدم كلُّها في مجلّدٍ خاصّ به (common.DATA).
ويُغلق الخادمُ نفسه إذا أُغلقت الصفحة كلُّها بضع دقائق.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bahth  # noqa: E402
import common  # noqa: E402
import tkinter_dialog  # noqa: E402

HOST, PORT = "127.0.0.1", int(os.environ.get("BUGHYA_PORT") or 8777)   # والمنفذُ يُغيَّر للتجربة
GROUPS = common.GROUPS
IDLE = 300            # ثوانٍ بلا صفحةٍ مفتوحة ثمّ يُغلق الخادم
_last_ping = [time.time()]
_lock = threading.Lock()
NOWIN = 0x08000000 if common.IS_WIN else 0   # CREATE_NO_WINDOW: لا تظهر نافذةُ طرفيّةٍ مع كلّ بحث
# حدُّ «قراءة هذه الصفحة ضعيفة» فوق نصّ الصفحة: نسبةُ الكلمات المعلَّمة من كلّها، وأقلُّ عددٍ منها.
# قيس على سبع صفحاتٍ من صفحات المرجع (tests/results/marks-*.json): الجيّدةُ عُلّم فيها ٢–٥٪، والرديئةُ ١١–٢٨٪.
# فهو تقريبيّ، ويُغيَّر هنا متى أُعيد القياس على صفحاتٍ أكثر.
WEAK_SHARE = 0.08
WEAK_MIN = 3


def run(tool: str, *args, timeout: int = 180) -> tuple:
    """تشغيلُ أداةٍ من أدوات المحرّك: (المخرج، رمز الخروج)."""
    env = dict(__import__("os").environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    p = subprocess.run(common.tool_cmd(tool, *args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env, cwd=str(common.APP),
                       creationflags=NOWIN)
    return p.stdout, p.returncode


def run_json(tool: str, *args):
    out, code = run(tool, *args)
    try:
        return json.loads(out)
    except ValueError:
        msg = out.strip().splitlines()[-1].lstrip("✗ ").strip() if out.strip() else "تعذّر تشغيلُ الأداة."
        return {"error": msg}


# ───────────────────────── البحث ─────────────────────────

def search_args(q: dict) -> list:
    """خياراتُ bahth.py من طلب الصفحة. والمجموعةُ (ألفاظٌ عدّة) تُجمع صيغةً واحدة: كلُّ لفظٍ بسوابقه، بينها OR."""
    mode = q.get("mode", "phrase")
    text = q.get("q", "").strip()
    rasm, exact = q.get("rasm") == "1", q.get("exact") == "1"
    if mode == "group":
        terms = [t.strip() for t in text.split("\n") if t.strip()]
        parts = []
        for t in terms:
            toks = bahth.query_tokens(t)
            if toks:
                parts.append(bahth.build("phrase", toks, exact, rasm)[0])
        args = ["--query", " OR ".join(parts) or '""']
    elif mode == "phrase":
        args = [text]
    else:
        args = ["--" + mode, text]
    if mode == "near":
        args += ["--dist", q.get("dist", "10")]
    if exact and mode in ("phrase", "words", "any"):
        args.append("--exact")
    if rasm:
        args.append("--rasm")
    if q.get("layer") in ("body", "foot"):
        args += ["--layer", q["layer"]]
    if q.get("fann"):
        args += ["--fann", q["fann"]]
    return args


def api_search(q: dict) -> dict:
    if not q.get("q", "").strip():
        return {"error": "اكتب ما تبحث عنه."}
    base = search_args(q)
    res_args = base + ["--json", "--limit", q.get("limit", "30"), "--offset", q.get("offset", "0"),
                       "--order", q.get("order", "rank")]
    if q.get("facet") == "only":       # قائمةُ الكتب للبحث كلّه (بلا حصر): طلبٌ مستقلّ، فلا تنتظرها النتائج
        f = run_json("bahth.py", *(base + ["--json", "--facet"]))
        return f if "error" in f else {"facet": f["books"]}
    if q.get("books"):
        res_args += ["--book", q["books"]]
    return run_json("bahth.py", *res_args)


def api_image(q: dict) -> dict:
    args = [q["b"], q["n"]]
    if q.get("mark"):
        args += ["--mark", q["mark"], "--full"]
    out, code = run("sura.py", *args)
    last = out.strip().splitlines()[-1] if out.strip() else ""
    if code != 0 or ": " not in last:
        return {"error": last.lstrip("✗ ").strip() or "لا صورةَ لهذه الصفحة."}
    path = pathlib.Path(last.rsplit(": ", 1)[1].strip())
    return {"url": "/img/" + urllib.parse.quote(path.name) + "?t=%d" % time.time()}


def api_ayat(q: dict):
    """الآياتُ في الصفحة، في متنها وحاشيتها كلٌّ على حدة، ولا يتغيّر نصُّ الكتاب."""
    import ayat
    import store
    con = store.connect(readonly=True)
    try:
        p = store.page(con, int(q["b"]), int(q["n"]))
    finally:
        con.close()
    if p is None:
        return []
    out = []
    for layer, text in (("متن", p["body"]), ("حاشية", p["foot"])):
        for x in ayat.find(text):
            x["layer"] = layer
            out.append(x)
    return out


def _align(text: str, ws: list, doubt: bool) -> list:
    """كلماتُ النصّ المعروض (أسطرًا) وموضعُ كلٍّ في الصورة من كلمات القراءة الآليّة، وهل هي مشكوكٌ فيها."""
    import difflib
    import arabic
    import lexicon
    lines = [l.split() for l in (text or "").split("\n")]
    flat = [t for l in lines for t in l]
    norm = lambda t: arabic.normalize(t) or t
    boxes = [None] * len(flat)
    sm = difflib.SequenceMatcher(None, [norm(t) for t in flat], [norm(w[0]) for w in ws], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                boxes[i1 + k] = ws[j1 + k][1:]
    # 1 لا يعرفها القاموس، 2 يعرفها وهي غريبةٌ بين جارتيها ولها بديلٌ في النقط يناسبهما (lexicon.marks)
    alts = [None] * len(flat)
    mk = lexicon.marks(flat, alts=alts) if doubt else [0] * len(flat)
    has = lambda t: any("ء" <= ch <= "ي" for ch in t)
    out, k = [], 0
    for l in lines:
        row = []
        for t in l:
            w = {"t": t, "b": boxes[k], "d": bool(mk[k]), "c": mk[k] == 2}
            if alts[k]:
                # اقتراحُ القاموس، والجارةُ التي ورد معها البديلُ في كتب المستخدم (لا عددَ: الفهرسُ لا يحفظه)
                side = alts[k][2]
                j = k - 1 if side == "قبل" else k + 1
                while 0 <= j < len(flat) and not has(flat[j]):
                    j += -1 if side == "قبل" else 1
                w["a"] = lexicon.suggest(t, alts[k])
                if 0 <= j < len(flat):
                    w["with"], w["side"] = flat[j], side
            row.append(w)
            k += 1
        out.append(row)
    return out


def _fixes(p, res: dict) -> None:
    """تصحيحاتُ المستخدم (tashih) فوق كلمات الصفحة: لا يتغيّر نصُّ الكتاب، ويُعرض التصحيحُ معلَّمًا بأنّه منه."""
    import store
    import tashih
    con = store.connect(readonly=True)
    try:
        b = store.book(con, p["book_id"])
    finally:
        con.close()
    rows = tashih.page(b, p["n"]) if b is not None else []
    res["stale"] = sum(tashih.apply([w for l in res.get(key) or [] for w in l], rows, key) for key in ("body", "foot"))


def _repaired(book_id: int) -> bool:
    import store
    con = store.connect(readonly=True)
    try:
        r = con.execute("SELECT hints FROM books WHERE id = ?", (book_id,)).fetchone()
    finally:
        con.close()
    try:
        return bool(r and r[0] and json.loads(r[0]).get("glyphmap"))
    except ValueError:
        return False


def api_words(q: dict):
    """الصفحةُ المقروءة آليًّا كلماتٍ بمواضعها في الصورة، مع تعليم ما لا يعرفه القاموس."""
    import lexicon
    import store
    con = store.connect(readonly=True)
    try:
        p = store.page(con, int(q["b"]), int(q["n"]))
        boxes = store.boxes_of(p) if p is not None else []
    finally:
        con.close()
    if p is None:
        return {"words": False}
    if p["method"] != "ocr":
        # صفحةٌ من ملفّ وورد أُعيد بناءُ نصّه من خطّه المضمَّن (readers/glyphmap.py): نصُّها قد يخطئ في البناء
        # («المكرب» لـ«المركب»)، فيُعلَّم فيها المشكوك فيه كالمقروءة آليًّا، بلا مواضعَ في الصورة
        if p["method"] != "text" or not _repaired(int(q["b"])):
            return {"words": False}
        doubt = lexicon.ready()
        res = {"words": True, "lexicon": doubt, "text": True}
        for key in ("body", "foot"):
            res[key] = _align(p[key], [], doubt)
        _fixes(p, res)
        return res
    if not any(bx.get("ws") for bx in boxes):     # قُرئ بإصدارٍ قبل حفظ مواضع الكلمات
        return {"words": False, "old": True}
    doubt = lexicon.ready()
    res = {"words": True, "lexicon": doubt}
    for key, lay in (("body", "b"), ("foot", "f")):
        ws = [w for bx in boxes if bx.get("l") == lay for w in (bx.get("ws") or [])]
        res[key] = _align(p[key], ws, doubt)
    _fixes(p, res)
    if any(bx.get("m") for bx in boxes):        # في هامش الصفحة كلامٌ فُصل عن المتن (readers/layout.split_margin)
        res["margin"] = "الحاشية والهامش" if any(bx.get("l") == "f" and not bx.get("m") for bx in boxes) else "الهامش"
    return res


def api_fix(body: dict) -> dict:
    """يحفظ تصحيحَ كلمةٍ (أو أنّها صحيحة) في ملفّ التصحيحات، أو يلغيه (undo). نصُّ الكتاب في المخزن لا يُمسّ."""
    import store
    import tashih
    try:
        b, n, idx = int(body["b"]), int(body["n"]), int(body["i"])
    except (KeyError, TypeError, ValueError):
        return {"error": "طلبٌ ناقص."}
    layer = body.get("layer")
    con = store.connect(readonly=True)
    try:
        book, pg = store.book(con, b), store.page(con, b, n)
    finally:
        con.close()
    if book is None or pg is None:
        return {"error": "لا صفحةَ بهذا الرقم."}
    if body.get("undo"):
        return tashih.remove(book, n, layer, idx)
    words = (pg[layer] or "").split() if layer in ("body", "foot") else []
    orig = str(body.get("orig") or "")
    if orig not in words:              # الكلمةُ كما قُرئت يجب أن تكون في نصّ الصفحة نفسه
        return {"error": "الكلمةُ ليست في نصّ هذه الصفحة؛ أعد فتح الصفحة."}
    try:
        return tashih.save(book, n, layer, idx, orig, body.get("kind") or "fix", body.get("fixed"))
    except ValueError as e:
        return {"error": str(e)}


def api_groups_get(q: dict):
    return common.read_json(GROUPS, []) or []


def api_groups_set(body: dict):
    groups = body.get("groups")
    if not isinstance(groups, list):
        return {"error": "صيغةٌ غير صحيحة."}
    clean = []
    for g in groups:
        name = str(g.get("name", "")).strip()
        terms = [str(t).strip() for t in g.get("terms", []) if str(t).strip()]
        if name and terms:
            clean.append({"name": name, "terms": terms})
    with _lock:
        common.write_json(GROUPS, clean)
    return clean


def api_coverage(q: dict):
    import store
    con = store.connect(readonly=True)
    try:
        return bahth.coverage(con)
    finally:
        con.close()


def api_books(q: dict):
    rows = run_json("maktaba.py", "books", "--json")
    if isinstance(rows, dict):
        return rows
    import raff
    import store
    grp = raff.groups(rows)
    split = set(raff.split_ids())
    st = _stand()
    keep = ("id", "title", "author", "death", "fann", "series", "volume", "unit", "state", "kind", "pages", "done_pages",
            "ocr_pages", "hints", "btype", "btype_auto", "reader", "read_by")
    return [dict({k: r.get(k) for k in keep}, unclear=store.unclear_title(r), grp=grp.get(r["id"]), split=r["id"] in split,
                 stand=st.get(r.get("fingerprint") or "path:" + (r.get("path") or "")),
                 cover=pathlib.Path(r.get("path") or "").suffix.lower() in (".pdf", ".epub", ".png", ".jpg", ".jpeg",
                                                                            ".tif", ".tiff", ".bmp", ".webp"))
            for r in rows]


def api_shelf_split(body: dict) -> dict:
    """يفصل ملفّاتٍ جُمعت في بطاقةٍ واحدة في «كتبي»، أو يعيد جمعَها. للعرض وحده."""
    import raff
    try:
        ids = [int(i) for i in body.get("ids") or []]
    except (TypeError, ValueError):
        return {"error": "رقمُ الكتاب غير صحيح."}
    if not ids:
        return {"error": "لم تُحدَّد كتب."}
    if not body.get("on"):          # الجمعُ يعيد أجزاءَ الكتاب كلَّها، لا الجزءَ الذي طُلب منه وحده
        rows = run_json("maktaba.py", "books", "--json")
        g = raff.groups(rows, keep_split=False) if isinstance(rows, list) else {}
        keys = {g[i][0] for i in ids if i in g}
        ids += [i for i, v in g.items() if v[0] in keys]
    with _lock:
        raff.set_split(ids, bool(body.get("on")))
    return {"ok": True}


def api_book_set(body: dict) -> dict:
    """تسجيلُ عنوان الكتاب ومؤلّفه ووفاته كما يكتبها المستخدم (من صفحة عنوانه)."""
    try:
        b = int(body.get("b"))
    except (TypeError, ValueError):
        return {"error": "رقمُ الكتاب غير صحيح."}
    args = []
    for key in ("title", "author", "death"):
        v = str(body.get(key) or "").strip()
        if v:
            args += ["--" + key, v]
    if not args:
        return {"error": "اكتب العنوانَ على الأقلّ."}
    out, code = run("maktaba.py", "set", b, *args)
    return {"ok": code == 0, "text": out.strip()} if code == 0 else {"error": out.strip().lstrip("✗ ") or "تعذّر الحفظ."}


# ───────────────────────── أصنافُ الكتب ─────────────────────────
# صنفٌ واحدٌ لكلّ كتاب، يختاره الباحث بنفسه (لا اقتراحَ من البرنامج)، ويُحفظ في خانة «الفنّ».
# والقائمةُ يزيد عليها المستخدم، وتُحفظ في categories.json.

CATS_FILE = common.DATA / "categories.json"
DEFAULT_CATS = ["العقيدة", "الفِرق والردود", "الكلام والمنطق", "التفسير وعلوم القرآن", "الحديث وعلومه",
                "شروح الحديث", "الفقه", "أصول الفقه والقواعد", "السيرة والتاريخ والتراجم", "اللغة والأدب",
                "الرقائق والآداب", "رسائل وبحوث جامعيّة", "كتاباتي", "أخرى"]


def cats() -> list:
    c = common.read_json(CATS_FILE, None)
    return c if isinstance(c, list) and c else list(DEFAULT_CATS)


def api_cats_get(q: dict):
    return cats()


def api_cats_set(body: dict):
    clean = []
    for c in body.get("cats", []):
        c = str(c).strip()
        if c and c not in clean and len(c) <= 40:
            clean.append(c)
    if not clean:
        return {"error": "القائمةُ فارغة."}
    with _lock:
        common.write_json(CATS_FILE, clean)
    return clean


def api_book_cat(body: dict) -> dict:
    """صنفُ الكتاب (أو حذفُه بقيمةٍ فارغة)."""
    try:
        b = int(body.get("b"))
    except (TypeError, ValueError):
        return {"error": "رقمُ الكتاب غير صحيح."}
    c = str(body.get("fann") or "").strip()
    if c and c not in cats():
        return {"error": "صنفٌ غير موجود في القائمة."}
    out, code = run("maktaba.py", "set", b, "--fann", c)
    return {"ok": True} if code == 0 else {"error": out.strip().lstrip("✗ ") or "تعذّر الحفظ."}


# ───────────────────────── أغلفةُ الكتب ─────────────────────────
# صورةٌ صغيرة من أوّل صفحةٍ ليست بيضاء (أو من الصفحة التي اختارها المستخدم)، تُصنع مرّةً وتُحفظ.
# الملفُّ الأصليّ لا يُكتب فيه شيء.

COVERS = common.DATA / "covers"
COVER_CHOICE = COVERS / "choice.json"
_cover_lock = threading.Lock()


def cover_png(bid: int):
    import store
    con = store.connect(readonly=True)
    try:
        b = store.book(con, bid)
    finally:
        con.close()
    if b is None or b["state"] == "missing":
        return None
    path = pathlib.Path(b["path"])
    if path.suffix.lower() not in (".pdf", ".epub", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"):
        return None
    if not path.is_file():
        return None
    chosen = (common.read_json(COVER_CHOICE, {}) or {}).get(str(bid))
    st = path.stat()
    f = COVERS / ("%d_%s_%d.png" % (bid, chosen or "a", int(st.st_mtime)))
    if f.is_file():
        return f.read_bytes()
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    with _cover_lock:
        COVERS.mkdir(parents=True, exist_ok=True)
        for old in COVERS.glob("%d_*.png" % bid):
            old.unlink(missing_ok=True)
        doc = fitz.open(path)
        try:
            if not len(doc):
                return None
            if chosen and 1 <= int(chosen) <= len(doc):
                k = int(chosen) - 1
            else:
                k = 0
                for i in range(min(len(doc), 4)):          # أوّلُ صفحةٍ ليست بيضاء
                    sm = doc[i].get_pixmap(matrix=fitz.Matrix(0.05, 0.05), colorspace=fitz.csGRAY)
                    if sum(1 for v in sm.samples if v < 200) / max(1, len(sm.samples)) > 0.01:
                        k = i
                        break
            pg = doc[k]
            z = 360 / max(1, pg.rect.width)               # عرضٌ ثابتٌ صغير
            pg.get_pixmap(matrix=fitz.Matrix(z, z)).save(f)
        finally:
            doc.close()
    return f.read_bytes()


def api_uninstall(body: dict) -> dict:
    """إزالةُ البرنامج: يُشغَّل مُزيلُ التنصيب ثمّ يُغلق البرنامجُ نفسه، ليقدر المزيلُ على حذف ملفّاته.
    والكتبُ المقروءة والإعدادات (في مجلّد البيانات) لا يمسّها المزيل."""
    if not getattr(sys, "frozen", False):
        return {"error": "الإزالةُ متاحةٌ في البرنامج المنصَّب وحده."}
    unins = sorted(pathlib.Path(sys.executable).parent.glob("unins*.exe"))
    if not unins:
        return {"error": "لم أجد مُزيلَ التنصيب في مجلّد البرنامج. أزِله من إعدادات ويندوز ← التطبيقات."}
    import murajaa
    murajaa.halt()
    subprocess.Popen([str(unins[-1])], close_fds=True)
    threading.Timer(1.5, lambda: os._exit(0)).start()
    return {"ok": True}


def api_cover_set(body: dict) -> dict:
    """اجعل هذه الصفحة غلافَ الكتاب (أو «تلقائيّ» بلا صفحة)."""
    try:
        b = int(body.get("b"))
        n = int(body["n"]) if body.get("n") else None
    except (TypeError, ValueError):
        return {"error": "رقمٌ غير صحيح."}
    with _cover_lock:
        ch = common.read_json(COVER_CHOICE, {}) or {}
        if n:
            ch[str(b)] = n
        else:
            ch.pop(str(b), None)
        COVERS.mkdir(parents=True, exist_ok=True)
        common.write_json(COVER_CHOICE, ch)
        for old in COVERS.glob("%d_*.png" % b):
            old.unlink(missing_ok=True)
    return {"ok": True}


# ───────────────────────── الكتب والقراءة والتدقيق ─────────────────────────

_book_ext = []
_ocr_cache = [0.0, None]
_run_cache = [0.0, False]
JOBS = {}


def book_exts() -> set:
    if not _book_ext:
        from readers import KINDS
        _book_ext.append(set(KINDS))
    return _book_ext[0]


def safe_rel(rel: str) -> pathlib.Path:
    parts = []
    for x in rel.replace("\\", "/").split("/"):
        x = re.sub(r'[<>:"|?*\x00-\x1f]', "_", x).strip().strip(".")
        if x:
            parts.append(x[:150])
    if not parts:
        raise ValueError("اسمُ الملفّ فارغ")
    return pathlib.Path(*parts)


def save_upload(handler, base: pathlib.Path, rel: str, allowed) -> dict:
    n = int(handler.headers.get("Content-Length") or 0)
    p = safe_rel(rel)
    if p.suffix.lower() not in allowed:
        left = n
        while left > 0:                       # يُستهلك الجسمُ ولا يُحفظ
            left -= len(handler.rfile.read(min(1 << 20, left)) or b"0")
        return {"skipped": True}
    dest = base / p
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    left = n
    with tmp.open("wb") as f:
        while left > 0:
            chunk = handler.rfile.read(min(1 << 20, left))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    tmp.replace(dest)
    return {"ok": True, "size": n}


def api_btype(body: dict) -> dict:
    t = str(body.get("t", ""))
    if t not in ("modern_print", "old_print", "lithograph", "manuscript", "auto"):
        return {"error": "نوعٌ غير معروف."}
    out, code = run("maktaba.py", "set", int(body["b"]), "--btype", t)
    return {"ok": code == 0, "text": out.strip()}


def api_reader_state(q: dict) -> dict:
    """أحاضرٌ قارئُ «ورقة» على هذا الجهاز؟ (بلا تحميله)"""
    from readers import waraqa_ocr
    why = waraqa_ocr.missing()
    return {"ok": not why, "reason": why}


def api_reader(body: dict) -> dict:
    """اختيارُ قارئ الكتاب المصوَّر، ثمّ إعادةُ قراءته به من أوّله في الخلفيّة."""
    import maktaba
    r = str(body.get("r", ""))
    try:
        b = int(body.get("b"))
    except (TypeError, ValueError):
        return {"error": "رقمُ الكتاب غير صحيح."}
    if r not in maktaba.READERS:
        return {"error": "قارئٌ غير معروف."}
    if r == "waraqa":
        st = api_reader_state({})
        if not st["ok"]:
            return {"error": st["reason"]}
    if maktaba.running():          # تُوقَف القراءةُ الجارية بعد صفحتها، ويُقرأ هذا الكتاب أوّلًا، ثمّ تُستأنف من حيث بلغت
        run("maktaba.py", "stop")
        end = time.time() + 120         # بعد الإيقاف يُبنى القاموس، وقد يبلغ دقيقةً في المكتبة الكبيرة
        while maktaba.running() and time.time() < end:
            time.sleep(0.5)
        if maktaba.running():
            return {"error": "القراءة جارية الآن ولم تتوقّف بعد: أعد الاختيار بعد قليل."}
    run("maktaba.py", "first", b, *[i for i in maktaba.first_ids() if i != b])
    out, code = run("maktaba.py", "set", b, "--reader", r)
    if code != 0:
        return {"error": out.strip().lstrip("✗ ") or "تعذّر الحفظ."}
    return api_reread_book({"b": b})


def api_progress(q: dict) -> dict:
    import maktaba
    import store
    pr = common.read_json(common.PROGRESS, {}) or {}
    if time.time() - _run_cache[0] > 2:
        _run_cache[0], _run_cache[1] = time.time(), maktaba.running() is not None
    live = _run_cache[1]
    con = store.connect(readonly=True)
    try:
        c = maktaba.counts(con)
        scanned = con.execute("SELECT COUNT(*) FROM books WHERE state != 'missing' AND ocr_pages = 0 AND "
                              "(state = 'empty' OR (scanned_guess = 1 AND weak_pages > 0))").fetchone()[0]
        errors = [{"title": r["title"], "error": r["error"], "state": r["state"]} for r in con.execute(
            "SELECT title, error, state FROM books WHERE state IN ('error', 'unsupported') ORDER BY id LIMIT 30")]
        pages = con.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        # الكتبُ التي تنتظر دورها، بترتيب القراءة نفسه (maktaba.update): المقدَّمةُ أوّلًا، ثمّ النصّيُّ قبل المصوَّر، فالأصغر
        cur = pr.get("current_id") if live else None
        first = maktaba.first_ids()
        queue = [r for r in con.execute("SELECT id, title FROM books WHERE state IN ('pending', 'reading') "
                                        "ORDER BY state = 'reading' DESC, scanned_guess, size") if r["id"] != cur]
        queue.sort(key=lambda r: first.index(r["id"]) if r["id"] in first else len(first))
    finally:
        con.close()
    return {"books_total": c["books_total"], "books_done": c["books_done"], "pending": c["pending"], "pages": pages,
            "waiting": [r["title"] for r in queue[:5]], "waiting_n": len(queue),
            "running": live, "scanned_unread": scanned, "errors": errors,
            "sources": [str(x) for x in common.sources() if str(x) != str(common.BOOKS)],
            "task": pr.get("task") if live else None,
            "current_title": pr.get("current_title") if live else None,
            "current_page": pr.get("current_page") if live else None,
            "current_pages": pr.get("current_pages") if live else None,
            "current_method": pr.get("current_method") if live else None,
            "error": pr.get("error")}


def api_ocr(q: dict) -> dict:
    if _ocr_cache[1] is None or q.get("fresh") == "1" or time.time() - _ocr_cache[0] > 60:
        _ocr_cache[1] = run_json("maktaba.py", "ocr", "--json")
        _ocr_cache[0] = time.time()
    return _ocr_cache[1]


def api_pick_folder(body: dict) -> dict:
    path = tkinter_dialog.pick_folder()
    if not path:
        return {"cancelled": True}
    out, code = run("maktaba.py", "sources", "add", path)
    if code != 0:
        return {"error": out.strip().splitlines()[-1].lstrip("✗ ").strip() if out.strip() else "تعذّرت إضافةُ المجلّد."}
    return {"ok": True, "path": path}


def api_update(body: dict) -> dict:
    return {"text": run("maktaba.py", "update", "--detach")[0].strip()}


def api_reread_scanned(body: dict) -> dict:
    ocr = api_ocr({"fresh": "1"})
    if not ocr.get("ok"):
        return {"error": "القراءةُ الآليّة ما زالت غير متاحة: " + (ocr.get("reason") or "")}
    out, code = run("maktaba.py", "reread", "--scanned")
    if code != 0:
        return {"error": out.strip().splitlines()[-1].lstrip("✗ ").strip() if out.strip() else "تعذّر."}
    run("maktaba.py", "update", "--detach")
    return {"text": out.strip()}


def api_reread_book(body: dict) -> dict:
    """أعد قراءةَ كتابٍ واحدٍ من أوّله (قُرئ بإصدارٍ أقدم)، ثمّ ابدأ القراءة في الخلفيّة."""
    out, code = run("maktaba.py", "reread", str(int(body.get("b"))))
    if code != 0:
        return {"error": out.strip().splitlines()[-1].lstrip("✗ ").strip() if out.strip() else "تعذّر."}
    run("maktaba.py", "update", "--detach")
    return {"text": out.strip()}


def api_stop(body: dict) -> dict:
    return {"text": run("maktaba.py", "stop")[0].strip()}


# ───────────────────────── النسخةُ الاحتياطيّة ─────────────────────────

BACKUP_JOB = {"state": "idle"}


def api_backup_state(q: dict) -> dict:
    import nuskha
    st = nuskha.state()
    st["job"] = BACKUP_JOB.get("state")
    return st


def _drive(p) -> str:
    return os.path.splitdrive(os.path.abspath(str(p)))[0].upper()


def api_backup_make(body: dict) -> dict:
    import nuskha
    if BACKUP_JOB.get("state") == "running":
        return {"error": "تُصنع نسخةٌ الآن، فانتظر حتى تكتمل."}
    dest = tkinter_dialog.pick_save(nuskha.default_name())
    if not dest:
        return {"cancelled": True}
    if not dest.lower().endswith(".zip"):
        dest += ".zip"
    same = common.IS_WIN and _drive(dest) == _drive(common.DATA) and "google" not in dest.lower() \
        and "onedrive" not in dest.lower()
    BACKUP_JOB.clear()
    BACKUP_JOB.update({"state": "running", "done": 0, "total": 1, "path": dest, "same_drive": same})

    def work():
        try:
            r = nuskha.make(pathlib.Path(dest), bool(body.get("with_books")),
                            progress=lambda d, t: BACKUP_JOB.update(done=d, total=t))
            BACKUP_JOB.update(state="done", result=r)
        except Exception as e:
            BACKUP_JOB.update(state="error", error="تعذّر صنعُ النسخة: %s" % e)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "path": dest, "same_drive": same}


def api_backup_job(q: dict) -> dict:
    return dict(BACKUP_JOB)


def api_backup_snooze(body: dict) -> dict:
    import nuskha
    nuskha.snooze()
    return {"ok": True}


def api_backup_pick(body: dict) -> dict:
    """يختار المستخدمُ ملفَّ النسخة، فيُعرض عليه ما فيه قبل أن يُسترجع."""
    import nuskha
    path = tkinter_dialog.pick_open()
    if not path:
        return {"cancelled": True}
    try:
        man = nuskha.read_manifest(pathlib.Path(path))
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True, "path": path, "manifest": man}


def api_backup_restore(body: dict) -> dict:
    import maktaba
    import nuskha
    path = pathlib.Path(str(body.get("path", "")))
    if not path.is_file():
        return {"error": "لم أجد ملفَّ النسخة."}
    import murajaa
    murajaa.halt()
    if maktaba.running():                       # القراءةُ الجارية تكتب في المخزن: تُوقف أوّلًا
        run("maktaba.py", "stop")
        for _ in range(120):
            if not maktaba.running():
                break
            time.sleep(0.5)
        else:
            return {"error": "القراءةُ ما زالت جارية ولم تتوقّف. انتظر قليلًا ثمّ أعد المحاولة."}
    try:
        r = nuskha.restore(path)
    except ValueError as e:
        return {"error": str(e)}
    _ocr_cache[1] = None
    miss = nuskha.missing_sources()
    out = {"ok": True, "missing_sources": miss, "with_books": r["manifest"].get("with_books"),
           "created": r["manifest"].get("created")}
    if not miss:                                # الكتبُ في مواضعها نفسها (الجهاز نفسه): يُفحص ويُستأنف
        out["relink"] = nuskha.relink("")
        run("maktaba.py", "update", "--detach")
    return out


def api_backup_relink(body: dict) -> dict:
    """«أين كتبك الآن؟»: يختار المجلّد، فتُعرف الكتبُ ببصمتها، ثمّ تُستأنف القراءة لما بقي."""
    import nuskha
    folder = ""
    if not body.get("skip"):
        folder = tkinter_dialog.pick_folder("أين كتبك الآن؟")
        if not folder:
            return {"cancelled": True}
    try:
        r = nuskha.relink(folder)
    except ValueError as e:
        return {"error": str(e)}
    run("maktaba.py", "update", "--detach")
    return r


def _vnum(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def api_update_check(q: dict) -> dict:
    """آخرُ إصدارٍ منشورٍ في صفحة الإصدارات، وهل هو أحدثُ من هذا. لا يُنزَّل شيءٌ ولا يُنصَّب."""
    req = urllib.request.Request(common.RELEASES_API, headers={
        "User-Agent": "Bughya/" + common.VERSION, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"ok": False, "reason": "لم يُنشر إصدارٌ بعد."}
        return {"ok": False, "reason": "تعذّر السؤالُ عن التحديث (%s)." % e.code}
    except Exception:
        return {"ok": False, "reason": "تعذّر الاتّصال بالإنترنت."}
    latest = (rel.get("tag_name") or "").lstrip("vV")
    exe = [a.get("browser_download_url") for a in rel.get("assets") or [] if (a.get("name") or "").lower().endswith(".exe")]
    url = exe[0] if exe else rel.get("html_url")
    UPD["rel"] = rel
    return {"ok": True, "current": common.VERSION, "latest": latest, "newer": _vnum(latest) > _vnum(common.VERSION),
            "url": url if (url or "").startswith("https://github.com/") else None,
            "news": _news(rel.get("body") or ""), "self": bool(common.FROZEN and _setup_asset(rel))}


# ─────────── التحديثُ الذاتيّ: تنزيلُ ملفّ التنصيب، ومطابقةُ بصمته، ثمّ تنصيبُه صامتًا وإعادةُ فتح البرنامج ───────────

UPD = {"state": "idle", "rel": None}
UPD_PREFIX = "https://github.com/omar209520-bot/bughya/releases/download/"


def _news(body: str) -> list:
    """عناوينُ ما جدّ من ملاحظات الإصدار (أقسامُ «###»)، دون قسم التثبيت."""
    heads = [re.sub(r"[*`#]", "", m).strip() for m in re.findall(r"^###\s*(.+)$", body, re.M)]
    return [h for h in heads if h and "التثبيت" not in h and "التنصيب" not in h][:5]


def _setup_asset(rel: dict):
    """ملفُّ التنصيب ورابطُه ورابطُ ملفّ البصمات، ولا تُقبل إلّا من صفحة إصدارات «بُغية»."""
    assets = {(a.get("name") or ""): a.get("browser_download_url") or "" for a in rel.get("assets") or []}
    setup = [n for n in assets if re.fullmatch(r"Bughya-Setup-[\d.]+\.exe", n)]
    sums = assets.get("SHA256SUMS.txt", "")
    if not setup or not assets[setup[0]].startswith(UPD_PREFIX) or not sums.startswith(UPD_PREFIX):
        return None
    return setup[0], assets[setup[0]], sums


def _fetch(url: str, timeout: int = 30):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Bughya/" + common.VERSION}),
                                  timeout=timeout)


def _download_update(rel: dict) -> None:
    import hashlib
    try:
        name, url, sums_url = _setup_asset(rel)
        with _fetch(sums_url) as r:
            sums = r.read().decode("utf-8", "replace")
        want = next((ln.split()[0].lower() for ln in sums.splitlines()
                     if len(ln.split()) >= 2 and ln.split()[-1].lstrip("*") == name), None)
        if not want:
            raise RuntimeError("لم أجد بصمةَ الملفّ في صفحة الإصدار، فلم أنزّله.")
        d = common.DATA / "update"
        d.mkdir(parents=True, exist_ok=True)
        for old in list(d.glob("*.exe")) + list(d.glob("*.part")):
            try:
                old.unlink()
            except OSError:
                pass
        tmp, h, got = d / (name + ".part"), hashlib.sha256(), 0
        with _fetch(url, timeout=60) as r, tmp.open("wb") as f:
            UPD.update(total=int(r.headers.get("Content-Length") or 0))
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                UPD.update(got=got)
        if h.hexdigest() != want:
            tmp.unlink()
            raise RuntimeError("بصمةُ الملفّ المنزَّل لا تطابق بصمتَه في صفحة الإصدار، فلم أنصّبه. أعد المحاولة لاحقًا.")
        exe = d / name
        tmp.replace(exe)
        UPD.update(state="ready", path=str(exe))
    except Exception as e:
        UPD.update(state="error", reason=str(e) if isinstance(e, RuntimeError) else "تعذّر التنزيل: %s" % e)


def api_selfupdate_start(body: dict) -> dict:
    """يبدأ تنزيلَ ملفّ التنصيب في الخلفيّة (من آخر إصدارٍ سُئل عنه)."""
    rel = UPD.get("rel")
    if not rel or not _setup_asset(rel):
        return {"error": "تحقّق من وجود التحديث أوّلًا."}
    if UPD["state"] != "downloading":
        UPD.update(state="downloading", got=0, total=0, reason="", path="")
        threading.Thread(target=_download_update, args=(rel,), daemon=True).start()
    return {"ok": True}


def api_selfupdate_job(q: dict) -> dict:
    return {k: UPD.get(k) for k in ("state", "got", "total", "reason")}


def api_selfupdate_install(body: dict) -> dict:
    """يوقف القراءةَ الجارية بعد صفحتها، ثمّ يشغّل التنصيبَ صامتًا ويُغلق البرنامج؛ والتنصيبُ يفتحه من جديد.
    والبياناتُ (الكتب المقروءة والمسوّدات والإعدادات) في مجلّد البيانات، فلا يمسّها التنصيب."""
    if not common.FROZEN:
        return {"error": "التحديثُ الذاتيّ في البرنامج المنصَّب وحده."}
    exe = pathlib.Path(UPD.get("path") or "")
    if UPD["state"] != "ready" or not exe.is_file():
        return {"error": "لم يكتمل تنزيلُ التحديث."}
    import maktaba
    import murajaa
    murajaa.halt()
    if maktaba.running():
        run("maktaba.py", "stop")
        for _ in range(40):                      # تُتمّ القراءةُ صفحتها ثمّ تقف (ننتظرها إلى عشرين ثانية)
            if not maktaba.running():
                break
            time.sleep(0.5)
    subprocess.Popen([str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH"],
                     close_fds=True, cwd=str(exe.parent), creationflags=0x00000008 | 0x00000200)  # DETACHED · NEW_GROUP
    UPD["state"] = "installing"
    threading.Timer(1.5, lambda: os._exit(0)).start()
    return {"ok": True}


def api_open_update(body: dict) -> dict:
    """يفتح رابطَ التحديث في المتصفّح، ولا يقبل إلّا روابط github.com (من صفحة الإصدارات)."""
    url = str(body.get("url") or "")
    if not url.startswith("https://github.com/omar209520-bot/bughya/"):
        return {"error": "رابطٌ غيرُ مقبول."}
    webbrowser.open(url)
    return {"ok": True}


def _wasla(name: str, *a) -> dict:
    import wasla
    return getattr(wasla, name)(*a)


def api_open_settings(body: dict) -> dict:
    try:
        os.startfile("ms-settings:regionlanguage")
        return {"ok": True}
    except Exception as e:
        return {"error": "تعذّر فتحُ الإعدادات: %s" % e}


def api_tadqiq_start(body: dict) -> dict:
    name = safe_rel(str(body.get("file", ""))).name
    src = common.INBOX / name
    if not src.is_file() or src.suffix.lower() != ".docx":
        return {"error": "لم أجد ملفّ وورد (docx) بهذا الاسم."}
    jid = uuid.uuid4().hex[:10]
    jf = common.INBOX / (".job-%s.json" % jid)
    common.write_json(jf, {"state": "running", "done": 0, "total": 0})
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    subprocess.Popen(common.tool_cmd("tadqiq", src, "--job", jf), cwd=str(common.APP), env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NOWIN)
    JOBS[jid] = jf
    return {"id": jid}


def api_tadqiq_job(q: dict) -> dict:
    jf = JOBS.get(q.get("id", ""))
    if jf is None:
        return {"error": "لا عملَ بهذا الرقم."}
    st = common.read_json(jf, {}) or {}
    if st.get("state") == "done":
        st["result"] = common.read_json(pathlib.Path(st["json"]), {}) or {}
    return st


def api_tadqiq_xlsx(q: dict) -> dict:
    jf = JOBS.get(q.get("id", ""))
    st = common.read_json(jf, {}) if jf else None
    if not st or st.get("state") != "done":
        return {"error": "لم يكتمل التدقيقُ بعد."}
    out, code = run("tadqiq.py", "x.docx", "--xlsx-from", st["json"])
    path = pathlib.Path(out.strip().splitlines()[-1]) if out.strip() else None
    if code != 0 or path is None or not path.is_file():
        return {"error": "تعذّر إنشاءُ ملفّ إكسل."}
    downloads = pathlib.Path.home() / "Downloads"
    downloads.mkdir(exist_ok=True)
    dest = downloads / path.name
    n = 1
    while dest.exists():
        n += 1
        dest = downloads / ("%s (%d)%s" % (path.stem, n, path.suffix))
    dest.write_bytes(path.read_bytes())
    try:
        os.startfile(str(dest))
    except OSError:
        pass
    return {"name": dest.name, "path": str(dest)}


def api_excl_get(q: dict):
    import store
    import tadqiq
    con = store.connect(readonly=True)
    try:
        own = tadqiq.excluded(con)
        rows = con.execute("SELECT id, title, series, volume FROM books WHERE state != 'missing' "
                           "ORDER BY COALESCE(series, title), volume, id").fetchall()
        return [{"id": r["id"], "title": (r["series"] or r["title"] or "") + (" ج%d" % r["volume"] if r["volume"] else ""),
                 "own": r["id"] in own} for r in rows]
    finally:
        con.close()


def api_excl_set(body: dict):
    import store
    ids = {int(x) for x in body.get("ids", [])}
    con = store.connect(readonly=True)
    try:
        titles = {r["id"]: r["title"] for r in con.execute("SELECT id, title FROM books")}
    finally:
        con.close()
    with _lock:
        common.write_json(common.EXCLUSIONS, {
            "شرح": "كتاباتُك أنت في المكتبة (بحوثُك وفصولُك ومسوّداتُها): لا يعدّها المدقّق مصدرًا.",
            "books": {str(i): titles.get(i, "") for i in sorted(ids) if i in titles}})
    return {"ok": True, "n": len(ids)}


# ───────────────────────── المسوّدة ─────────────────────────

def _stand(body: dict = None):
    """موضعُ الوقوف في كلّ كتاب (mawaqif.json): بصمةُ الكتاب ← رقمُ الصفحة، وآخرُها قراءةً آخرُها في الملفّ."""
    import store
    import tashih
    path = common.DATA / "mawaqif.json"
    d = common.read_json(path, None)
    d = d if isinstance(d, dict) else {}
    if body is None:
        return d
    con = store.connect(readonly=True)
    try:
        b = store.book(con, int(body["b"]))
    finally:
        con.close()
    n = int(body["n"])
    if b is None or n < 1:
        return {"error": "لا كتابَ بهذا الرقم."}
    with _lock:
        k = tashih.key_of(b)
        d.pop(k, None)
        if n > 1:
            d[k] = n
        common.write_json(path, dict(list(d.items())[-2000:]))
    return {"ok": True}


def api_murajaa(q: dict) -> dict:
    import murajaa
    return murajaa.state()


def api_murajaa_set(body: dict) -> dict:
    import murajaa
    return murajaa.switch(bool(body.get("on")))


def _fawaid(name: str):
    def call(body: dict):
        import fawaid
        return getattr(fawaid, name)(body)
    return call


def api_fawaid(q: dict) -> dict:
    import fawaid
    return fawaid.view()


def api_fawaid_docx(body: dict) -> dict:
    import fawaid
    r = fawaid.docx(body)
    if r.get("path"):
        try:
            os.startfile(r["path"])
        except (OSError, AttributeError):
            pass
    return r


def api_drafts_get(q: dict):
    import musawwada
    return musawwada.load()


def api_drafts_set(body: dict):
    import musawwada
    with _lock:
        return musawwada.save(body)


def api_draft_check(body: dict):
    import musawwada
    it = body.get("item") or {}
    if not it.get("b") or not it.get("n") or not str(it.get("text") or "").strip():
        return {"error": "نقلٌ بلا كتابٍ أو صفحةٍ أو نصّ."}
    return musawwada.check(it)


def _draft(body: dict):
    import musawwada
    d = next((x for x in musawwada.load()["drafts"] if x["id"] == body.get("id")), None)
    if d is None or not (d.get("items") or any(p.get("c") for p in d.get("body") or [])):
        return None
    return d


def api_draft_docx(body: dict) -> dict:
    import musawwada
    d = _draft(body)
    if d is None:
        return {"error": "المسوّدةُ فارغة."}
    path = musawwada.out_path(d["name"], ".docx")
    path.write_bytes(musawwada.docx_bytes(d))
    try:
        os.startfile(str(path))
    except (OSError, AttributeError):
        pass
    return {"name": path.name, "path": str(path)}


def api_draft_pdf(body: dict) -> dict:
    """PDF من صفحة طباعة المسوّدة (تبنيها الصفحة نفسُها) بمتصفّح إدج في الخفاء، بلا وورد؛
    والحواشي في آخرها. وإن لم يوجد إدج طبعت الصفحةُ بنافذة الطباعة."""
    import musawwada
    d = _draft(body)
    if d is None:
        return {"error": "المسوّدةُ فارغة."}
    html = str(body.get("html") or "")
    if not html.startswith("<!doctype html>") or len(html) > 20_000_000:
        return {"error": "صفحةُ الطباعة غيرُ صالحة."}
    pdf = musawwada.out_path(d["name"], ".pdf")
    if not musawwada.html_pdf(html, pdf):
        return {"fallback": True}
    try:
        os.startfile(str(pdf))
    except (OSError, AttributeError):
        pass
    return {"name": pdf.name, "path": str(pdf)}


GET = {
    "/api/ayat": api_ayat,
    "/api/words": api_words,
    "/api/progress": api_progress,
    "/api/reader-state": api_reader_state,
    "/api/ocr": api_ocr,
    "/api/tadqiq/job": api_tadqiq_job,
    "/api/tadqiq/xlsx": api_tadqiq_xlsx,
    "/api/exclusions": api_excl_get,
    "/api/search": api_search,
    "/api/page": lambda q: run_json("nass.py", q["b"], q["n"], "--json"),
    "/api/toc": lambda q: run_json("nass.py", q["b"], "--toc", "--json"),
    "/api/image": api_image,
    "/api/jiwar": lambda q: run_json("mustalah.py", "jiwar", q["q"], "--top", q.get("top", "25"), "--json"),
    "/api/measure": lambda q: run_json("mustalah.py", "measure", *[t for t in q["q"].split("\n") if t.strip()], "--json"),
    "/api/status": lambda q: {"text": run("maktaba.py", "status")[0].strip()},
    "/api/books": api_books,
    "/api/update-check": api_update_check,
    "/api/selfupdate/job": api_selfupdate_job,
    "/api/coverage": api_coverage,
    "/api/groups": api_groups_get,
    "/api/cats": api_cats_get,
    "/api/drafts": api_drafts_get,
    "/api/fawaid": api_fawaid,
    "/api/wasla": lambda q: _wasla("info"),
    "/api/murajaa": api_murajaa,
    "/api/backup/state": api_backup_state,
    "/api/backup/job": api_backup_job,
}
POST = {
    "/api/backup/make": api_backup_make,
    "/api/backup/snooze": api_backup_snooze,
    "/api/backup/pick": api_backup_pick,
    "/api/backup/restore": api_backup_restore,
    "/api/backup/relink": api_backup_relink,
    "/api/update": api_update,
    "/api/groups": api_groups_set,
    "/api/pick-folder": api_pick_folder,
    "/api/btype": api_btype,
    "/api/reader": api_reader,
    "/api/book-set": api_book_set,
    "/api/book-cat": api_book_cat,
    "/api/cats": api_cats_set,
    "/api/shelf-split": api_shelf_split,
    "/api/cover-set": api_cover_set,
    "/api/uninstall": api_uninstall,
    "/api/reread-scanned": api_reread_scanned,
    "/api/reread-book": api_reread_book,
    "/api/stop": api_stop,
    "/api/open-settings": api_open_settings,
    "/api/open-update": api_open_update,
    "/api/selfupdate/start": api_selfupdate_start,
    "/api/selfupdate/install": api_selfupdate_install,
    "/api/tadqiq/start": api_tadqiq_start,
    "/api/exclusions": api_excl_set,
    "/api/drafts": api_drafts_set,
    "/api/draft/check": api_draft_check,
    "/api/draft/docx": api_draft_docx,
    "/api/draft/pdf": api_draft_pdf,
    "/api/fix": api_fix,
    "/api/stand": _stand,
    "/api/wasla/open": lambda b: _wasla("open_", b),
    "/api/wasla/save": lambda b: _wasla("save", b),
    "/api/murajaa": api_murajaa_set,
    "/api/fawaid/save": _fawaid("save"),
    "/api/fawaid/remove": _fawaid("remove"),
    "/api/fawaid/restore": _fawaid("restore"),
    "/api/fawaid/names": _fawaid("names"),
    "/api/fawaid/docx": api_fawaid_docx,
}


# ───────────────────────── الخادم ─────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, data: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _local(self) -> bool:
        """لا تُقبل الطلباتُ إلّا من الصفحة نفسها: يُرفض ما جاء من موقعٍ آخر في المتصفّح."""
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        ok_hosts = ("%s:%d" % (HOST, PORT), "localhost:%d" % PORT)
        return host in ok_hosts and (origin is None or origin in ("http://" + h for h in ok_hosts))

    def do_GET(self):
        if not self._local():
            return self._send(403, b"", "text/plain")
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        _last_ping[0] = time.time()
        if u.path in ("/", "/index.html"):
            ver = common.ar(common.VERSION).replace(".", "٫")
            page = PAGE.replace("__VER__", ver).replace("__WEAK_SHARE__", repr(WEAK_SHARE)).replace(
                "__WEAK_MIN__", str(WEAK_MIN))
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        if u.path.startswith("/font/"):     # خطُّ الرقعة لاسم البرنامج (رخصة SIL OFL، معه في data/fonts)
            f = common.APP_DATA / "fonts" / pathlib.Path(u.path).name
            if f.suffix == ".ttf" and f.is_file():
                return self._send(200, f.read_bytes(), "font/ttf")
        if u.path == "/icon.png":
            return self._send(200, (common.APP_DATA / "bughya.png").read_bytes(), "image/png")
        if u.path == "/api/ping":
            return self._json({"ok": True})
        if u.path.startswith("/img/"):
            name = pathlib.Path(urllib.parse.unquote(u.path[5:])).name
            f = common.IMAGES / name
            if f.suffix.lower() == ".png" and f.is_file():
                return self._send(200, f.read_bytes(), "image/png")
            return self._send(404, b"", "text/plain")
        if u.path.startswith("/cover/"):      # غلافُ الكتاب من صفحته
            try:
                data = cover_png(int(pathlib.Path(u.path).stem))
            except Exception:
                data = None
            if data:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return
            return self._send(404, b"", "text/plain")
        if u.path.startswith("/dl/"):
            name = pathlib.Path(urllib.parse.unquote(u.path[4:])).name
            f = common.OUTPUTS / name
            if f.suffix.lower() == ".xlsx" and f.is_file():
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            return self._send(404, b"", "text/plain")
        fn = GET.get(u.path)
        if fn is None:
            return self._send(404, b"", "text/plain")
        try:
            self._json(fn(q))
        except Exception as e:  # يُعرض للمستخدم في الصفحة بدل أن يسكت الخادم
            self._json({"error": "خطأ: %s" % e})

    def do_PUT(self):
        if not self._local():
            return self._send(403, b"", "text/plain")
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        _last_ping[0] = time.time()
        try:
            if u.path == "/api/upload":
                self._json(save_upload(self, common.BOOKS, q.get("rel", ""), book_exts()))
            elif u.path == "/api/tadqiq/upload":
                self._json(save_upload(self, common.INBOX, pathlib.Path(q.get("rel", "")).name, {".docx"}))
            else:
                self._send(404, b"", "text/plain")
        except Exception as e:
            self._json({"error": "خطأ: %s" % e})

    def do_POST(self):
        if not self._local():
            return self._send(403, b"", "text/plain")
        fn = POST.get(urllib.parse.urlsplit(self.path).path)
        if fn is None:
            return self._send(404, b"", "text/plain")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            self._json(fn(body))
        except Exception as e:
            self._json({"error": "خطأ: %s" % e})


def already_running() -> bool:
    try:
        with urllib.request.urlopen("http://%s:%d/api/ping" % (HOST, PORT), timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def watchdog(srv) -> None:
    while True:
        time.sleep(30)
        if time.time() - _last_ping[0] > IDLE:
            srv.shutdown()
            return


def start_server():
    """يشغّل الخادم في خيطٍ مستقلّ ويعيده."""
    import store
    store.connect().close()          # يُنشأ المخزنُ فارغًا أوّلَ مرّة، فتعمل الصفحةُ قبل أن يُضاف كتاب
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    common.resume_reading(first_delay=5)
    import murajaa
    murajaa.watch()
    return srv


def close_splash(*_):
    """شاشةُ البداية (في البرنامج المبنيّ وحده) تُغلق حين تظهر النافذة."""
    try:
        import pyi_splash
        pyi_splash.close()
    except Exception:
        pass


def run_app() -> int:
    """البرنامجُ في نافذته الخاصّة: إغلاقُها يُغلق البرنامج. وقراءةُ الكتب الجارية عمليّةٌ مستقلّة فتُكمل.
    فإن تعذّرت النافذة (مكوّن العرض في ويندوز غير موجود) فُتحت الصفحة في المتصفّح."""
    url = "http://%s:%d/" % (HOST, PORT)
    srv = None if already_running() else start_server()
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        win = webview.create_window(os.environ.get("BUGHYA_TITLE") or "بُغية", url, width=1280, height=840, min_size=(820, 560), text_select=True)
        win.events.shown += close_splash
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(common.DATA / "window"))
        if srv:
            srv.shutdown()
        return 0
    except Exception as e:
        try:
            common.DATA.mkdir(parents=True, exist_ok=True)
            with (common.DATA / "window-error.txt").open("a", encoding="utf-8") as f:
                f.write(common.now() + " " + repr(e) + "\n")
        except OSError:
            pass
    close_splash()
    webbrowser.open(url)
    if srv:
        threading.Thread(target=watchdog, args=(srv,), daemon=True).start()
        threading.Event().wait()
    return 0


def main() -> int:
    common.setup_io()
    ap = argparse.ArgumentParser(prog="wajiha.py", description="«بُغية»")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    url = "http://%s:%d/" % (HOST, PORT)
    if already_running():
        if not a.no_open:
            webbrowser.open(url)
        return 0
    import store
    store.connect().close()          # يُنشأ المخزنُ فارغًا أوّلَ مرّة، فتعمل الصفحةُ قبل أن يُضاف كتاب
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    threading.Thread(target=watchdog, args=(srv,), daemon=True).start()
    common.resume_reading(first_delay=5)
    import murajaa
    murajaa.watch()
    if not a.no_open:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    print("«بُغية» تعمل على " + url)
    srv.serve_forever()
    return 0


# ───────────────────────── الصفحة ─────────────────────────

PAGE = r"""<!doctype html>
<html lang="ar" dir="rtl"><head><script>try{var t=localStorage.getItem("bughya-theme");if(t=="light"||t=="dark")document.documentElement.dataset.theme=t}catch(e){}</script><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>بُغية</title>
<style>
/* الأخضر والذهبي المألوفان في البرامج الإسلامية، وحمرة العناوين في المخطوط للعزو */
:root{--bg:#fbf8f1;--card:#fffdf8;--ink:#1f2a24;--mute:#5a665d;--line:#e5dcc6;--acc:#173b2e;--acc2:#e9f0e6;--rail:#173b2e;--railink:#f1e9cf;--gold:#b8892b;--goldt:#7d5a12;--edge:#d5c8a8;--sel:#e3ecdf;--mark:#f4e3a8;--rub:#9b2c2c;--foot:#5c4a8a;--ocr:#855414;--err:#a8201a;
--rescol:#f6f1e4;--imgcol:#efe9da;--doubt:#c9621a;--fixed:#1e5a36;--weak:#fbecd9;
--fa:#bfe3c4;--fb:#f7e08a;--fc:#f6c9b4;--fd:#cfd9f3;
--text:"Traditional Arabic","Arabic Typesetting","Amiri",serif;--ui:"Dubai","Segoe UI",Tahoma,sans-serif}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--goldt:#e0b75c;--edge:#46604f;--sel:#2b4438;--bg:#12201a;--card:#1a2b23;--ink:#e8e6da;--mute:#a9b3a6;--line:#33453a;--acc:#9fd3b8;--acc2:#1f332a;--rail:#0a2c21;--mark:#6d5716;--rub:#eb9186;--foot:#c2b1ec;--ocr:#e3b071;--err:#f2b8b5;--rescol:#16271f;--imgcol:#0f1c16;--doubt:#eb9a5c;--fixed:#7fcf9f;--weak:#3a2a17}}
:root[data-theme="dark"]{--goldt:#e0b75c;--edge:#46604f;--sel:#2b4438;--bg:#12201a;--card:#1a2b23;--ink:#e8e6da;--mute:#a9b3a6;--line:#33453a;--acc:#9fd3b8;--acc2:#1f332a;--rail:#0a2c21;--mark:#6d5716;--rub:#eb9186;--foot:#c2b1ec;--ocr:#e3b071;--err:#f2b8b5;--rescol:#16271f;--imgcol:#0f1c16;--doubt:#eb9a5c;--fixed:#7fcf9f;--weak:#3a2a17}
*{box-sizing:border-box}
html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 var(--ui);display:grid;grid-template-columns:84px minmax(0,1fr);grid-auto-rows:max-content;min-height:calc(100vh / var(--z,1))}
body>*{grid-column:2}
body>script{display:none}
button,input,select,textarea{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--gold);outline-offset:2px}
header{grid-column:1;grid-row:1/span 40;background:var(--rail);color:var(--railink);padding:14px 0 10px;display:flex;flex-direction:column;align-items:center;position:sticky;top:0;height:calc(100vh / var(--z,1));overflow:auto}
@font-face{font-family:BRuqaa;src:url(/font/ArefRuqaa-Bold.ttf) format('truetype');font-display:swap}
header .lg{width:60px;height:60px;display:block;margin:0 0 18px;border-radius:12px}
.ptl{font:700 34px/1.25 BRuqaa,var(--text);margin:0 0 14px;color:var(--ink)}
svg.i{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex:none;vertical-align:-4px}
header nav{display:flex;flex-direction:column;gap:6px;width:100%;padding:0 8px}
header nav button{background:none;border:0;color:var(--railink);padding:8px 2px 6px;font-size:13px;line-height:1.4;cursor:pointer;border-radius:10px;display:flex;flex-direction:column;align-items:center;gap:3px;position:relative}
header nav button svg.i{width:23px;height:23px}
header nav button:hover{background:#ffffff14}
header nav button.on{background:#ffffff1f;color:#fff;box-shadow:inset 0 -2px 0 var(--gold)}header nav button.on svg.i{--nf:#ffffff38;color:#f0cf7a}
.wl{border-radius:8px}.wl .tag{font:400 13px var(--ui);color:var(--mute);border:1px solid var(--line);border-radius:20px;padding:1px 10px;margin-inline-start:8px;background:none}
.wl .prv{background:var(--acc2);border-radius:8px;padding:8px 12px;font-size:14px;margin-top:10px}.wl .row{display:flex;gap:10px;align-items:center;margin-top:12px;flex-wrap:wrap}
.wl ol{list-style:arabic-indic;margin:12px 0;padding-inline-start:26px;font-size:15px;line-height:2}.wl .ask{border:1px dashed var(--line);border-radius:8px;padding:8px 12px;font-size:15px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}.wl .ask .btn2{margin-inline-start:auto}
.wl .wlm{font-size:14px;line-height:1.9;margin-top:10px}.wl details{margin-top:10px;font-size:14px}.wl summary{cursor:pointer;color:var(--acc)}.wl .lnk{font-size:14px;margin-inline-start:auto}
header .cl{display:flex;flex-direction:column;align-items:center;gap:2px;background:none;border:1px solid #ffffff33;border-radius:10px;color:var(--railink);font:12px/1.4 var(--ui);padding:7px 6px;margin:auto 0 10px;width:70px;cursor:pointer}
header .cl[hidden]{display:none}header .cl svg.i{width:20px;height:20px}header .cl:hover{background:#ffffff14}header .cl.on{background:#ffffff1f;color:#fff;border-color:var(--gold)}header .cl:not([hidden])~.zm{margin-top:0}
header .zm{display:flex;flex-wrap:wrap;justify-content:center;gap:4px;padding:0 6px;margin-top:auto}
header .zm button{background:none;color:var(--railink);border:1px solid #ffffff40;border-radius:6px;padding:0 6px;font-size:12px;line-height:1.7;cursor:pointer}
.panel{display:none;min-width:0}.panel.on{display:block}
.bar{padding:26px 34px 14px}
.row{display:flex;gap:10px;flex-wrap:wrap}
.bar input[type=text]{flex:1;min-width:220px;font:26px/1.5 var(--text);padding:8px 16px;border:1px solid var(--line);border-bottom:2px solid var(--acc);border-radius:3px;background:var(--card)}
.btn{background:var(--acc);color:#fff;border:0;border-radius:3px;padding:6px 22px;cursor:pointer;font-weight:600}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .btn{color:#10192a}}
:root[data-theme="dark"] .btn{color:#10192a}
.btn2{border:1px solid var(--line);color:var(--acc);background:var(--card);border-radius:3px;padding:2px 11px;font-size:14px;cursor:pointer}
.btn2:hover{border-color:var(--acc)}
.btn2:disabled{opacity:.4;cursor:default}
details.more{margin-top:8px;font-size:14px;color:var(--mute)}
details.more summary{cursor:pointer;width:max-content}
.opts{display:flex;gap:16px;flex-wrap:wrap;margin-top:8px;align-items:center}
.opts select,.opts input[type=number]{font-size:14px;background:var(--card);border:1px solid var(--line);border-radius:3px}
.help{font-size:14px;color:var(--mute);margin-top:4px}
/* شاشةُ البحث والقراءة: النتائج ← نصُّ الصفحة ← صورتُها، بلا تنقّل */
#p-search.on{display:flex;flex-direction:column;height:calc(100vh / var(--z,1) - var(--bh,0px))}
.sbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:12px 22px;border-bottom:1px solid var(--line);background:var(--card)}
.sbar form{display:flex;gap:10px;flex:1 1 380px;min-width:0}
.sbar input[type=text]{flex:1;min-width:0;font:22px/1.4 var(--text);padding:6px 16px;border:1.5px solid var(--gold);border-radius:8px;background:var(--bg)}
.sbar .btn{border-radius:8px;padding:6px 24px}
.sbar .cov{font-size:13px;color:var(--mute)}
.dd{position:relative}.ddp{display:none;position:absolute;top:calc(100% + 4px);inset-inline-start:0;z-index:6;background:var(--card);border:1px solid var(--gold);border-radius:8px;box-shadow:0 6px 18px #0002;padding:10px 14px;width:max-content;max-width:min(440px,86vw)}
.dd.on>.ddp{display:block}
.ddgo{border-top:1px solid var(--line);margin:10px -14px -4px;padding:4px 0 0}
.ddgo button{display:block;width:100%;text-align:right;background:none;border:0;color:var(--acc);padding:6px 14px;font:14px var(--ui);cursor:pointer}
.ddgo button:hover{background:var(--acc2)}
.ddp .opts{flex-direction:column;align-items:flex-start;gap:8px;margin:0}
.btn3{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:8px;padding:5px 12px;font-size:14px;cursor:pointer;white-space:nowrap}
.btn3:hover{border-color:var(--gold)}.btn3:disabled{opacity:.4;cursor:default}
.btn3.gold{background:var(--gold);border-color:var(--gold);color:#fff;font-weight:600}
main.rd{flex:1;min-height:0;display:grid;grid-template-columns:260px minmax(0,1fr) minmax(0,1fr);padding:0;gap:0}
main.rd.noimg{grid-template-columns:260px minmax(0,1fr) 46px}main.rd.nopage{grid-template-columns:260px minmax(0,1fr) 0}
main.rd>*{min-width:0;min-height:0;overflow:auto}
#rescol{background:var(--rescol);border-inline-end:1px solid var(--line);padding:14px 12px 24px}
#rhead{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:0 0 10px;font-weight:600;font-size:15px}
#rhead .ddp{min-width:230px;max-height:60vh;overflow:auto;font-weight:400}
#pvcol{padding:16px 26px 34px}
#imgcol{background:var(--imgcol);border-inline-start:1px solid var(--line);padding:14px 16px 24px}
.chd{display:flex;align-items:center;gap:8px;margin-bottom:10px}.chd b{flex:1;font:600 15px var(--ui)}
.ibtn{width:34px;height:34px;display:inline-flex;align-items:center;justify-content:center;border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:8px;cursor:pointer;padding:0}
.ibtn:hover{border-color:var(--gold)}
main.rd.noimg #imgcol{padding:14px 5px}main.rd.noimg #imgcol .chd b,main.rd.noimg #imgcol .zbtn,main.rd.noimg #pvimgw{display:none}
main.rd.nopage #imgcol{display:none}
/* تصفّحُ الكتاب وحده: الصفحةُ وصورتُها بعرض الشاشة */
#p-search.read .sbar,#p-search.read #rescol,#p-search.read #rtabs [data-tab=res]{display:none}
#p-search.read main.rd{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}#p-search.read main.rd.noimg{grid-template-columns:minmax(0,1fr) 46px}
#p-search.read main.rd.nopage{grid-template-columns:minmax(0,1fr)}#p-search.read main.rd.nopage #pvwrap{max-width:60em;margin:0 auto}
#p-search.read #pvcol{padding-inline:34px}
/* قبل أوّل بحث: شاشةٌ واحدةٌ بلا أعمدة، فيها الإرشاد وما ينفع (آخرُ ما بُحث عنه، والمجموعات، والمكتبة) */
main.rd.start,main.rd.start.nopage{display:block}main.rd.start #rescol,main.rd.start #imgcol,main.rd.start #pvempty{display:none}
#pvstart{display:none;max-width:780px;margin:0 auto;padding:26px 6px}main.rd.start #pvstart{display:block}
body:has(main.rd.start) #rtabs{display:none}
#pvstart .lead{font-size:15px;color:var(--mute);line-height:1.8;margin-bottom:18px}
#pvstart .sbox{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin-bottom:12px}
#pvstart .sbox h3{font:600 15px var(--ui);margin:0 0 8px}
#pvstart .chip{font:17px/1.6 var(--text);margin:3px;padding:2px 14px}#pvstart .chip:hover{border-color:var(--gold)}
.tabs{display:none}
aside h3{font-size:14px;font-weight:600;margin:0 0 6px}
.bk{display:flex;gap:6px;font-size:14px;line-height:1.5;padding:5px 0;cursor:pointer}
.bk .t{flex:1}.bk .c{color:var(--acc);font-weight:600}
.summary{color:var(--mute);font-size:14px;margin-bottom:12px}
.card{background:var(--card);border:1px solid var(--line);border-inline-start:4px solid var(--gold);border-radius:6px;padding:12px 18px 14px;margin-bottom:12px}
.cite{font:700 21px/1.5 var(--text);color:var(--acc)}
.bid{color:var(--mute);font:400 13px var(--ui);margin-inline-start:8px}
.nw{white-space:nowrap}
.ct{cursor:pointer}.ct:hover{text-decoration:underline;text-underline-offset:5px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:-8px 0 20px}
.chip{border:1px solid var(--line);border-radius:16px;padding:2px 12px;cursor:pointer;color:var(--ink);background:none;font:14px var(--ui)}
.chip.on{background:var(--gold);color:#1b1b12;border-color:var(--gold)}.chip i{font-style:normal;opacity:.7;margin-inline-start:5px}
.vol select.cat{margin-top:3px;width:100%;font-size:12px;padding:1px 4px;border:1px solid var(--line);border-radius:3px;background:var(--card);color:var(--ink)}
.vol select.cat.none{color:var(--mute);border-style:dashed}
.vol .newcat{display:flex;gap:4px;margin-top:6px}.vol .newcat input{flex:1;min-width:0;font-size:13px;padding:1px 6px;border:1px solid var(--line);border-radius:3px;background:var(--bg);color:var(--ink)}
.cover.img{padding:0;background:#f4f1ea}
.cover.img img{width:100%;height:100%;object-fit:cover;object-position:top;display:block}
.fname{opacity:.55;font-weight:400}.nt{font:400 13px var(--ui);color:var(--ocr);white-space:nowrap}.nt .lnk{color:var(--ocr)}
.tag{display:inline-block;font-size:12px;border:1px solid var(--line);border-radius:3px;padding:0 7px;margin:2px 0 0 6px;color:var(--mute)}
.tag.foot{color:var(--foot);border-color:var(--foot)}.tag.ocr{color:var(--ocr);border-color:var(--ocr)}
.sn{margin:6px 0 10px;overflow-wrap:anywhere;font:22px/1.85 var(--text);max-width:44em}
mark{background:var(--mark);color:inherit;padding:0 2px;border-radius:2px}
.nl{display:block;height:0}
.acts{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.err{color:var(--err)}.muted{color:var(--mute)}
.wait{color:var(--mute);padding:34px 0;font-size:15px}
.rc{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px 9px;margin-bottom:8px;cursor:pointer}
.rc:hover{border-color:var(--gold)}.rc.cur{border:1.5px solid var(--gold);padding:7.5px 11.5px 8.5px}
.rc .sn{font:18px/1.75 var(--text);margin:0 0 4px;max-width:none;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}
/* الفوائد: تظليلٌ لا يمسّ النصّ (Highlight)، وشريطُ التحديد، وبطاقةُ الفائدة، وصفحةُ الكنّاش */
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--fa:#2c5a37;--fb:#6b5a14;--fc:#6e3a28;--fd:#37477a}}
:root[data-theme="dark"]{--fa:#2c5a37;--fb:#6b5a14;--fc:#6e3a28;--fd:#37477a}
::highlight(fav-a){background-color:var(--fa)}::highlight(fav-b){background-color:var(--fb)}::highlight(fav-c){background-color:var(--fc)}::highlight(fav-d){background-color:var(--fd)}
.dot{width:14px;height:14px;border-radius:50%;display:inline-block;border:1px solid #0003;flex:none}
#selbar{display:none;position:fixed;z-index:30;align-items:center;gap:2px;background:var(--rail);color:var(--railink);border-radius:10px;padding:5px 6px;box-shadow:0 8px 22px #0005;font:14px/1.5 var(--ui);white-space:nowrap}
#selbar.on{display:flex;flex-wrap:wrap;max-width:calc(100vw / var(--z,1) - 16px)}
#selbar button{display:flex;align-items:center;gap:6px;background:none;border:0;color:inherit;padding:4px 9px;border-radius:7px;cursor:pointer}
#selbar button:hover,#selbar button.on{background:#ffffff24}#selbar hr{width:1px;height:20px;background:#ffffff40;margin:0 4px;border:0}
#selbar svg.i{width:17px;height:17px}
#favcard{display:none;position:fixed;z-index:29;top:70px;inset-inline-end:22px;width:350px;max-width:calc(100vw / var(--z,1) - 32px);max-height:calc(100vh / var(--z,1) - 90px);overflow:auto;background:var(--card);border:1px solid var(--gold);border-radius:10px;padding:14px 16px;font-size:14px;box-shadow:0 10px 30px #0003}
#favcard h3{margin:0 0 8px;font:600 16px var(--ui)}
#favcard .q{font:18px/1.75 var(--text);border-inline-start:4px solid var(--c);padding-inline-start:10px;margin-bottom:6px;max-height:190px;overflow:auto}
#favcard label{display:block;color:var(--mute);font-size:13px;margin:10px 0 3px}
#favcard textarea,#favcard input{width:100%;border:1px solid var(--line);border-radius:8px;background:var(--bg);padding:7px 11px;font-size:15px;color:var(--ink)}
.fcols{display:flex;gap:4px;flex-wrap:wrap}.fcols button{display:flex;align-items:center;gap:6px;background:none;border:1px solid var(--line);border-radius:8px;padding:3px 9px;cursor:pointer;font-size:13px}.fcols button.on{border-color:var(--gold);background:var(--sel)}
.fsrc{font:600 13px/1.6 var(--ui);color:var(--rub);display:flex;gap:4px 12px;flex-wrap:wrap;align-items:center}.fsrc span.ok{color:var(--fixed);font-weight:400}.fsrc span.bad{color:var(--ocr);font-weight:400}
.kn{display:grid;grid-template-columns:230px minmax(0,1fr);gap:22px 26px;padding:22px 34px}
.khd{display:flex;align-items:center;gap:14px;grid-column:1/-1;flex-wrap:wrap}.khd .ptl{margin:0}.khd .bfind{margin-inline-start:auto;max-width:430px;border:1px solid var(--line);border-radius:10px;background:var(--card)}
.fth h3{font:600 14px var(--ui);color:var(--mute);margin:0 0 6px}.fth h3:not(:first-child){margin-top:20px}
.fth button.f{display:flex;align-items:center;gap:8px;width:100%;text-align:right;background:none;border:0;padding:6px 10px;border-radius:8px;font-size:15px;cursor:pointer;overflow-wrap:anywhere}
.fth button.f:hover{background:var(--acc2)}.fth button.f.on{background:var(--sel);font-weight:600}.fth button.f b{margin-inline-start:auto;font-weight:400;color:var(--mute);font-size:13px}
.fth .lnk{font-size:13px;padding:4px 10px;display:inline-block}.fth input{width:100%;font-size:14px;padding:3px 9px;border:1px solid var(--line);border-radius:6px;background:var(--card);margin-bottom:4px}
.fcrd{background:var(--card);border:1px solid var(--line);border-inline-start:6px solid var(--c);border-radius:10px;padding:14px 18px 12px;margin-bottom:14px}
.fcrd .q{font:21px/1.85 var(--text);overflow-wrap:anywhere}.fcrd .fsrc{margin:4px 0 8px}
.fmy{background:var(--acc2);border-radius:8px;padding:7px 12px;font-size:15px;margin-bottom:10px;white-space:pre-wrap}.fmy b{color:var(--mute);font-weight:400;font-size:13px;margin-inline-end:8px}
.fact{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.fact .tp{margin-inline-end:auto;color:var(--mute);font-size:13px}
/* ألوانُ الورق: للنصّ وحده، وتغلب مظهرَ البرنامج */
#pvcol[data-paper=white],#pvcol[data-paper=sepia],#pvcol[data-paper=gray]{--ink:#1c1c1a;--mute:#5a5a52;--acc:#173b2e;--acc2:#0000000d;--line:#00000024;--mark:#f4e3a8;--rub:#9b2c2c;--foot:#5c4a8a;--ocr:#855414;--doubt:#c9621a;--fixed:#1e5a36;--weak:#fbecd9;--sel:#0000000f;--fa:#bfe3c4;--fb:#f7e08a;--fc:#f6c9b4;--fd:#cfd9f3;background:var(--bg);color:var(--ink)}
#pvcol[data-paper=white]{--bg:#fff;--card:#fff}#pvcol[data-paper=sepia]{--bg:#f3e6cb;--card:#fbf4e3}#pvcol[data-paper=gray]{--bg:#e4e5e1;--card:#f4f5f2}
#pvcol[data-paper=dark]{--bg:#151817;--card:#1f2422;--ink:#d9d7cc;--mute:#a2a89f;--acc:#9fd3b8;--acc2:#1f2b26;--line:#38403b;--mark:#6d5716;--rub:#eb9186;--foot:#c2b1ec;--ocr:#e3b071;--doubt:#eb9a5c;--fixed:#7fcf9f;--weak:#3a2a17;--sel:#2b4438;--fa:#2c5a37;--fb:#6b5a14;--fc:#6e3a28;--fd:#37477a;background:var(--bg);color:var(--ink)}
.papr{display:flex;align-items:center;gap:8px;padding:8px 14px;font-size:14px}.papr span{margin-inline-end:auto}#pvmore .ddp .papr button{width:24px;height:24px;border-radius:50%;border:1px solid var(--edge);padding:0;flex:none}#pvmore .ddp .papr button.on{outline:2px solid var(--gold);outline-offset:1px}
/* صفحتان متقابلتان */
#spread{display:none;grid-template-columns:1fr 1fr;gap:0;align-items:start}#spread figure{margin:0;cursor:pointer;min-width:0}#spread img{width:100%;display:block}#spread figure:first-child{box-shadow:inset 8px 0 10px -8px #0003}
#spread figcaption{text-align:center;color:var(--mute);font-size:13px;padding:4px}
main.rd.two #spread{display:grid}main.rd.two #imgcol,main.rd.two #pvhead,main.rd.two #pvweak,main.rd.two #pvnote,main.rd.two #pvbody,main.rd.two .pvacts,main.rd.two #pvfoot,main.rd.two #pvayat,main.rd.two #pvcatch,main.rd.two #wcard{display:none!important}
#p-search.read main.rd.two{grid-template-columns:minmax(0,1fr)}
.rc .rcite{font:600 13px/1.6 var(--ui);color:var(--rub);overflow-wrap:anywhere}
.rc .tag{font-size:11px;margin:2px 4px 0 0;padding:0 6px}
.rmore{width:100%;margin-top:4px}
.pvempty{color:var(--mute);padding:48px 6px;font-size:15px;text-align:center}
.pvtop{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:12px}
#pvcite{font:700 21px/1.4 var(--text);color:var(--ink);flex:1 1 220px;min-width:0}
#pvcite .nw{font:400 13px var(--ui);color:var(--mute)}
.pnav{display:flex;align-items:center;gap:8px}
.pnav .pos{font-size:14px;color:var(--mute);white-space:nowrap;display:flex;align-items:center;gap:4px}
#pvgo{width:3.6em;font-size:14px;padding:0 4px;border:1px solid transparent;border-radius:6px;background:none;text-align:center;color:var(--ink)}
#pvgo:hover,#pvgo:focus{border-color:var(--line);background:var(--card)}
#pvgo::-webkit-inner-spin-button{display:none}
#pvmore .ddp{inset-inline-start:auto;inset-inline-end:0;min-width:210px;padding:4px 0}
#pvmore .ddp button{display:flex;align-items:center;gap:8px;width:100%;text-align:right;background:none;border:0;color:var(--ink);padding:7px 14px;font:14px var(--ui);cursor:pointer}
#pvmore .ddp button:hover{background:var(--acc2)}#pvmore .ddp button:disabled{opacity:.4;cursor:default}
#pvtocw .ddp{max-height:60vh;overflow:auto;min-width:240px;font-size:14px;line-height:1.5}
#pvtoc div{padding:3px 6px;cursor:pointer;border-radius:4px}#pvtoc div:hover{background:var(--acc2)}#pvtoc div.cur{background:var(--mark)}
.weak{display:flex;align-items:center;gap:10px;background:var(--weak);border:1px solid var(--doubt);border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:14px;line-height:1.6}
.weak>span{flex:1}.weak svg.i{color:var(--doubt)}
#pv .txt{font:23px/2 var(--text);white-space:pre-wrap;overflow-wrap:anywhere}
.pvacts{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 4px}
#pv .foot{border-top:1px solid var(--line);margin-top:18px;padding-top:8px;font:19px/1.8 var(--text);color:var(--foot);white-space:pre-wrap}
#pv .foot b{font:600 13px var(--ui)}
#pv .head{font-size:14px;color:var(--mute)}
#pvimgw img{width:100%;border:1px solid var(--line);display:block;background:#fff}
#pvimgw .imgwrap{position:relative;width:calc(100% * var(--iz,1))}
#pv .wbox{position:absolute;pointer-events:none;border-radius:2px}
#pv .wbox.dqb{border:1.5px dashed var(--doubt)}
#pv .wbox.curb{border:2.5px solid var(--doubt);background:#c9621a26}
#pv .wd{cursor:pointer;border-radius:2px}#pv .wd:hover{background:var(--acc2)}
#pv .wd.dq{text-decoration:underline wavy var(--doubt);text-underline-offset:6px}
#pv .wd.on{background:var(--mark);outline:1.5px solid var(--doubt)}
#pv .wd.fx{text-decoration:underline solid var(--fixed) 2px;text-underline-offset:7px}
#wcard{border:1.5px solid var(--doubt);border-radius:10px;background:var(--card);padding:12px 16px 10px;margin:10px 0 4px;font-size:14px}
.wtop{display:flex;align-items:flex-start;gap:10px}.wtop b{font:700 22px/1.4 var(--text);color:var(--doubt);white-space:nowrap}
.wtop .wwhy{flex:1;padding-top:4px;line-height:1.6}.wtop .ibtn{width:28px;height:28px;font-size:13px}
.wrow{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px}
.wclip{display:inline-flex;border:1px solid var(--line);border-radius:6px;padding:3px;background:#fff;min-height:30px;min-width:60px;align-items:center;justify-content:center}
.wclip canvas{display:block;max-width:100%}
.wsug{font:700 20px/1.3 var(--text);border:1.5px solid var(--fixed);color:var(--fixed);background:var(--acc2);border-radius:8px;padding:3px 16px;cursor:pointer}
.wfix input{flex:1 1 180px;min-width:0;font:20px/1.4 var(--text);padding:5px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
.wfix .btn{border-radius:8px;padding:6px 20px}
.wfoot{margin-top:10px;font-size:12.5px;line-height:1.7;color:var(--mute)}
.tag.fixt{color:var(--fixed);border-color:var(--fixed)}
#pvayat h3{font:600 15px var(--ui);margin:18px 0 2px;padding-top:12px;border-top:1px solid var(--line)}
.ayb{padding:9px 0;border-bottom:1px solid var(--line)}
.ay{margin:4px 0}.aytxt{font:22px/1.9 var(--text)}.ay b{font-size:13px;color:var(--rub);white-space:nowrap}
.note{font-size:13px;color:var(--ocr);margin-top:6px}
.wrap{padding:26px 34px 34px;max-width:1240px}
.box2{background:var(--card);border:1px solid var(--line);border-radius:3px;padding:12px 18px;margin-bottom:16px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}
table{border-collapse:collapse;width:100%;font-size:15px}
td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:right;vertical-align:top}
th{color:var(--mute);font-weight:400;font-size:13px}
td.n{color:var(--acc);font-weight:600;white-space:nowrap}
.lnk{color:var(--acc);cursor:pointer;text-decoration:underline dotted}
pre{white-space:pre-wrap;font:inherit;margin:0}
.banner{padding:12px 34px;background:#fbf0cd;color:#4f3d05;border-bottom:1px solid #e3cd86;font-size:15px}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .banner{background:#3a3217;color:#f1dc9a;border-color:#6b5b22}}
:root[data-theme="dark"] .banner{background:#3a3217;color:#f1dc9a;border-color:#6b5b22}
.banner ol{margin:4px 0;padding-inline-start:22px}
.prog{height:8px;background:var(--line);overflow:hidden;margin:6px 0}.prog>i{display:block;height:100%;background:var(--gold);width:0}
#wlc{background:none;border:0;padding:0}
#wlc h2{font:700 42px/1.3 var(--text);margin:0}
#dz{border:1px solid var(--acc);outline:1px solid var(--acc);outline-offset:-7px;border-radius:2px;padding:48px 24px;text-align:center;background:var(--acc2);font:700 34px/1.4 var(--text);margin:16px 0}
#dz.over{background:var(--mark)}
#dz small{display:block;font:400 15px/1.7 var(--ui);color:var(--mute);margin-top:6px}
#dz .acts{font:16px var(--ui)}
.v{display:inline-block;border-radius:3px;padding:0 8px;font-size:14px;white-space:nowrap}
.v-ok{background:#c9ecd0;color:#123f1b}.v-warn{background:#f8e7a4;color:#4f3d05}.v-alt{background:#f9dcc9;color:#6c2d00}.v-bad{background:#f3c0ae;color:#6c1800}.v-gray{background:#e3e6ea;color:#333}
header .ver{display:flex;flex-direction:column;align-items:center;padding:10px 4px 0;font-size:12px;line-height:1.5;color:#c9d6c9;text-align:center}
header .ver button{background:none;border:0;color:#e9e2c8;font:12px var(--ui);cursor:pointer;padding:2px 4px;text-decoration:underline dotted;text-underline-offset:3px}
#about{display:none;position:fixed;inset:0;background:#0a1a14cc;z-index:6;align-items:center;justify-content:center;padding:16px;grid-column:auto}
#about.on{display:flex}
.dlg{display:none;position:fixed;inset:0;background:#0a1a14cc;z-index:8;align-items:center;justify-content:center;padding:16px;grid-column:auto}
.dlg.on{display:flex}
.dlg .abox{background:var(--card);border:1px solid var(--gold);border-radius:3px;padding:18px 24px;width:100%;max-width:560px;max-height:88vh;overflow:auto;font-size:15px;line-height:1.8}
.dlg h3{margin:0 0 8px}.dlg ul,.dlg ol{margin:4px 0 10px;padding-inline-start:22px}.dlg .warn{color:var(--err)}
#bkbox .bkl{margin:6px 0 10px}#bkprog{height:6px;background:var(--line);border-radius:3px;overflow:hidden;margin:8px 0;display:none}#bkprog i{display:block;height:100%;width:0;background:var(--acc)}
#ren{display:none;position:fixed;inset:0;background:#0a1a14cc;z-index:7;align-items:center;justify-content:center;padding:16px;grid-column:auto}
#ren.on{display:flex}
#ren .abox{background:var(--card);border:1px solid var(--gold);border-radius:3px;padding:18px 22px;width:100%;max-width:520px}
#ren .fl{display:block;font-size:14px;color:var(--mute);margin-top:8px}
#ren .fl input{display:block;width:100%;box-sizing:border-box;margin-top:3px;font:19px var(--text);padding:5px 10px;border:1px solid var(--line);border-radius:3px;background:var(--bg);color:var(--ink)}
#about .abox{background:var(--card);border:1px solid var(--gold);border-radius:3px;padding:20px 24px;width:100%;max-width:440px}
#about .ahd{display:flex;align-items:center;gap:12px;margin-bottom:10px}
#about .t1{font:700 32px/1.2 var(--text)}#about .t2{font:700 24px/1.5 var(--text)}
#about .asec{padding:10px 0;border-top:1px solid var(--line);font-size:14px}
#cmenu{position:fixed;z-index:20;display:none;background:var(--card);border:1px solid var(--gold);border-radius:4px;box-shadow:0 4px 14px #0003;padding:4px 0;min-width:170px;grid-column:auto}
#cmenu button{display:block;width:100%;text-align:right;background:none;border:0;color:var(--ink);padding:7px 16px;font:15px var(--ui);cursor:pointer}
#cmenu button:hover{background:var(--acc2)}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#0b3d2e;color:#fff;padding:5px 20px;border-radius:3px;display:none;z-index:9;font-size:15px;grid-column:auto}
/* رفّ الكتب: الغلافُ أخضر لما قُرئ من نصّ ملفّه، وبنّيّ لما قُرئ آليًّا فيقابَل بالصورة، ورماديّ لما لم يُقرأ */
.shelf{display:grid;grid-template-columns:repeat(auto-fill,minmax(148px,1fr));gap:30px 24px;align-items:start}
.vol{min-width:0;position:relative}
.bhead{display:flex;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:18px}.bhead .ptl{margin:0;padding-inline-start:7px}.bhead #bcount{font-size:16px;padding-top:8px}.bacts{margin-inline-start:auto;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
/* إطارُ الكلمة: واحدٌ للأزرار والأصناف */
.bq,.bacts .gold,.ctabs>button,.ctabs .cmore{display:inline-flex;align-items:center;justify-content:center;gap:9px;height:42px;padding:0 17px;border:1px solid var(--edge);border-radius:10px;background:var(--card);color:var(--ink);font-size:16px;font-weight:400;line-height:1;white-space:nowrap;cursor:pointer}
.bq:hover,.ctabs>button:hover,.ctabs .cmore:hover{border-color:var(--gold)}.bacts .gold{background:var(--gold);border-color:var(--gold);color:#fff;font-weight:500;padding:0 22px}.bacts .gold:hover{filter:brightness(1.08)}
.btool{display:flex;align-items:stretch;border:1px solid var(--line);border-radius:10px;background:var(--card)}.btool:focus-within{border-color:var(--gold)}
.bfind{flex:1;min-width:0;display:flex;align-items:center;gap:10px;padding-inline:14px;color:var(--mute)}.bfind input{flex:1;min-width:0;border:0;outline:0;background:none;color:var(--ink);padding:11px 0;font:17px/1.6 var(--ui)}.bfind input::placeholder{color:var(--mute);opacity:1}
.bsrt{display:flex;align-items:center;gap:6px;border-inline-start:1px solid var(--line);padding:0 7px}.bsrt button{height:38px;background:none;border:1px solid transparent;border-radius:8px;color:var(--mute);font-size:16px;line-height:1;padding:0 17px;cursor:pointer}.bsrt button:hover{color:var(--ink);border-color:var(--edge)}.bsrt button.on{background:var(--sel);border-color:var(--gold);color:var(--ink);font-weight:500}
.ctabs{display:flex;align-items:center;gap:10px;margin:14px 0 28px}.ctabs:empty{height:0;margin:0 0 24px}
.ctabs>button,.ctabs .cmore{flex:none}.ctabs i{font-style:normal;font-size:14px;color:var(--mute)}
.ctabs>.on,.ctabs .cmore.on{background:var(--sel);border-color:var(--gold);font-weight:500}.ctabs>.on i,.ctabs .cmore.on i{font-weight:400;color:var(--goldt)}.ctabs svg.ch{width:15px;height:15px;stroke-width:2}
.cmw{position:relative;margin-inline-start:auto;display:flex}.cmw .cmore{max-width:290px;overflow:hidden;text-overflow:ellipsis}.cmp{display:none;position:absolute;top:calc(100% + 6px);inset-inline-end:0;z-index:8;min-width:230px;background:var(--card);border:1px solid var(--line);border-radius:10px;box-shadow:0 10px 28px #0005;padding:6px}.cmw.open .cmp{display:block}
.cmp button{display:flex;align-items:center;gap:11px;width:100%;background:none;border:0;border-radius:6px;color:var(--ink);padding:6px 12px;font-size:16px;cursor:pointer;text-align:start}.cmp button span{flex:1}.cmp button:hover,.cmp button.on{background:var(--sel)}
@media (max-width:620px){.bsrt button{padding:6px 9px}}
.vol .nm{font:500 16px/1.55 var(--ui);height:3.1em;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;margin-top:10px;overflow-wrap:anywhere}
.vol .nm.q{font-weight:400;color:var(--mute)}
.vol .by{font-size:14px;line-height:1.6;color:var(--mute);height:1.6em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.vol .ft{display:flex;gap:6px;align-items:center;font-size:14px;color:var(--mute);margin-top:3px}.vol .ft>span{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.vol .ft em{font-style:normal;color:var(--ocr)}
.vol .ft button{background:none;border:0;border-radius:6px;color:var(--mute);cursor:pointer;padding:1px 5px;line-height:1}.vol .ft button:hover,.vol .ft button[aria-expanded=true]{background:var(--acc2);color:var(--ink)}
.vol .cover{transition:transform .15s}.vol .cover:hover{border-color:var(--gold);transform:translateY(-3px)}
.vol.hit .cover{outline:2px solid var(--gold);outline-offset:3px}
@media (prefers-reduced-motion:reduce){.vol .cover{transition:none}.vol .cover:hover{transform:none}}
@media (hover:hover){.vol .ft button{opacity:0}.vol:hover .ft button,.vol:focus-within .ft button,.vol .ft button[aria-expanded=true]{opacity:1}}
.vol.many>.cover{box-shadow:-4px -4px 0 -1px var(--bg),-4px -4px 0 0 var(--line),-8px -8px 0 -1px var(--bg),-8px -8px 0 0 var(--line)}
.vn{position:absolute;top:9px;inset-inline-start:9px;background:#0b3d2e;color:#fff;border-radius:10px;font-size:12.5px;padding:1px 10px;z-index:1;pointer-events:none}
.shsec{grid-column:1/-1;border-bottom:1px solid var(--line);padding-bottom:6px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}.shsec b{font:700 20px/1.5 var(--text)}
.bkm{position:absolute;top:calc(100% + 4px);inset-inline-end:0;z-index:7;width:236px;background:var(--card);border:1px solid var(--gold);border-radius:8px;box-shadow:0 8px 22px #0004;padding:10px 12px;font-size:13px}
.bkm label{display:block;color:var(--mute);margin-top:8px;font-size:12.5px}.bkm .go{display:block;width:100%;text-align:right;background:none;border:0;border-radius:5px;padding:5px 6px;font:14.5px var(--ui);cursor:pointer}.bkm .go:hover{background:var(--acc2)}
.bkm .inf{border-top:1px solid var(--line);margin-top:10px;padding-top:8px;color:var(--mute);line-height:1.6}
.cover{aspect-ratio:3/4;overflow:hidden;background:#0b3d2e;color:#f4efe0;padding:9px;position:relative;border:1px solid var(--line);border-radius:6px;cursor:pointer;display:block;width:100%;text-align:center;font:inherit}
.cover.ocr{background:#6b4418}.cover.wait{background:#7d8794}.cover.bad{background:#7a2b26}
.cover>span{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;height:100%;border:1px solid #c9a13fb0;outline:1px solid #c9a13f60;outline-offset:-5px;padding:12px 9px;overflow:hidden}
.cover b{font:700 18px/1.55 var(--text);display:-webkit-box;-webkit-line-clamp:5;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.cover i{font:400 16px/1.3 var(--text);opacity:.85}
.vol .meta{font-size:13px;color:var(--mute);margin-top:7px;line-height:1.5;overflow-wrap:anywhere}
.vol .acts{margin-top:7px;font-size:13px;gap:10px}
.vol .prog{margin:5px 0 0}
.vol select.bt{margin-top:3px;width:100%;font-size:12px;padding:1px 4px;border:1px solid var(--line);border-radius:3px;background:var(--card)}
.oldnote{font-size:13px;color:var(--ocr);border:1px solid var(--ocr);border-radius:3px;padding:6px 10px;margin:8px 0}
.catch{font-size:13px;color:var(--mute);margin-top:10px;padding-top:6px;border-top:1px dashed var(--line)}
.dtop{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.dtop select{font-size:15px;padding:3px 8px;border:1px solid var(--line);border-radius:3px;background:var(--card);max-width:320px}
.dmw{position:relative}.dmenu{display:none;position:absolute;top:100%;inset-inline-start:0;z-index:6;background:var(--card);border:1px solid var(--gold);border-radius:4px;padding:4px 0;min-width:150px;box-shadow:0 4px 14px #0003}
.dmenu.on{display:block}.dmenu button{display:block;width:100%;text-align:right;background:none;border:0;color:var(--ink);padding:6px 14px;font:15px var(--ui);cursor:pointer}.dmenu button:hover{background:var(--acc2)}
.dinl{display:flex;gap:8px;align-items:center;margin-bottom:12px}.dinl input{flex:1;max-width:420px;font:19px var(--text);padding:3px 10px;border:1px solid var(--line);border-radius:3px;background:var(--card)}
:root{--qt:#efe4c4;--qty:#fae3b8;--qtyl:#ba7517;--qtr:#f9d6d3;--qtrl:#a32d2d;--qta:#d8efe4}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--qt:#3a3420;--qty:#4a3a12;--qtyl:#e3b071;--qtr:#4d2220;--qtrl:#f2b8b5;--qta:#173a2e}}
:root[data-theme="dark"]{--qt:#3a3420;--qty:#4a3a12;--qtyl:#e3b071;--qtr:#4d2220;--qtrl:#f2b8b5;--qta:#173a2e}
.dpaper{background:var(--card);border:1px solid var(--line);border-radius:4px;padding:26px 38px 18px;max-width:56em;position:relative}
#ded{font:22px/2 var(--text);min-height:46vh;outline:none;white-space:pre-wrap;overflow-wrap:anywhere;text-align:justify}
#ded p{margin:0 0 6px}#ded h2{font:700 25px/1.6 var(--text);color:var(--acc);margin:14px 0 6px}
#dhint{position:absolute;top:30px;inset-inline:38px;font:19px/1.8 var(--text);pointer-events:none}
.qt{background:var(--qt);border-radius:3px;padding:0 3px;cursor:pointer;-webkit-box-decoration-break:clone;box-decoration-break:clone}
.qt.st-y{background:var(--qty);box-shadow:inset 0 -2px 0 var(--qtyl)}.qt.st-r{background:var(--qtr);box-shadow:inset 0 -2px 0 var(--qtrl)}.qt.aya{background:var(--qta)}
.qt.sel{outline:2px solid var(--gold)}
.qt sup{font:600 12px var(--ui);color:var(--acc);margin-inline-start:2px}
#dfn{border-top:1px solid var(--line);margin-top:18px;padding-top:6px;font:17px/1.7 var(--text);color:var(--mute)}#dfn:empty{display:none}
#dfn div{cursor:pointer}#dfn div:hover{color:var(--acc)}
.dleg{display:flex;gap:14px;flex-wrap:wrap;font-size:13px;color:var(--mute);margin-top:8px}.dleg i{display:inline-block;width:18px;height:12px;border-radius:2px;vertical-align:-1px;margin-inline-end:4px}
#dqt{display:none;position:fixed;z-index:8;background:var(--card);border:1px solid var(--gold);border-radius:4px;box-shadow:0 4px 14px #0003;padding:8px 12px;max-width:480px;font-size:14px;grid-column:auto}
#dqt .c{font:700 17px/1.5 var(--text);color:var(--acc)}#dqt .v{margin:2px 0 6px}#dqt .acts{margin-top:6px}
#dqe{display:none;position:fixed;inset:0;background:#0a1a14cc;z-index:7;align-items:center;justify-content:center;padding:16px;grid-column:auto}#dqe.on{display:flex}
#dqe .abox{background:var(--card);border:1px solid var(--gold);border-radius:3px;padding:18px 22px;width:100%;max-width:640px}
#dqe textarea{width:100%;box-sizing:border-box;font:21px/1.8 var(--text);margin:8px 0;padding:6px 10px;border:1px solid var(--line);border-radius:3px;background:var(--bg);color:var(--ink)}
#nvd i{font-style:normal;font-size:11px;line-height:1.5;background:var(--gold);color:#1b1b12;border-radius:9px;padding:0 5px;position:absolute;top:2px;inset-inline-end:4px}
/* أضيقُ من نحو ١٢٠٠: الصورةُ تحت النصّ، والنتائجُ في عمودها */
@media(max-width:1200px){
 #p-search.read main.rd,#p-search.read main.rd.noimg,#p-search.read main.rd.nopage{grid-template-columns:minmax(0,1fr)}#p-search.read #imgcol{grid-column:1}
 main.rd,main.rd.noimg,main.rd.nopage{grid-template-columns:240px minmax(0,1fr);grid-template-rows:max-content max-content;overflow:auto;align-content:start}
 main.rd>*{overflow:visible}
 #rescol{grid-row:1/span 2;position:sticky;top:0;align-self:start;height:calc(100vh / var(--z,1) - 72px);overflow:auto!important}
 #imgcol{grid-column:2;border-inline-start:0;border-top:1px solid var(--line)}
 main.rd.noimg #imgcol{padding:8px 16px}main.rd.noimg #imgcol .chd{margin:0}main.rd.noimg #imgcol .chd b{display:block}}
/* عرضُ الجوّال: الشريطُ أعلى الشاشة، والأعمدةُ الثلاثة يُختار أحدُها */
@media(max-width:860px){body{display:block}
 header{position:static;height:auto;flex-direction:row;flex-wrap:wrap;align-items:center;padding:6px 8px;gap:4px}
 header .lg{width:40px;height:40px;margin:0 4px}
 header nav{flex-direction:row;width:auto;flex:1;padding:0;gap:2px}header nav button{flex:1;padding:4px 2px;font-size:12px}
 header .cl{width:auto;margin:0;flex-direction:row;padding:3px 7px;gap:4px}header .cl svg.i{width:16px;height:16px}
 header .zm{margin:0;padding:0}header .ver{flex-direction:row;gap:6px;padding:0 4px}
 #p-search.on{height:auto;position:static}.sbar{padding:10px 16px}.sbar form{flex-basis:100%}
 main.rd,main.rd.noimg,main.rd.nopage{display:block;overflow:visible}
 .tabs{display:flex;margin:10px 16px 0;border:1px solid var(--line);border-radius:8px;overflow:hidden}
 .tabs button{flex:1;background:var(--card);border:0;color:var(--ink);padding:6px 4px;font:14px var(--ui);cursor:pointer}.tabs button.on{background:var(--rail);color:#fff}
 #rescol{position:static;height:auto;border:0;background:none;padding:12px 16px}#pvcol{padding:12px 16px 28px}#imgcol{border:0;padding:12px 16px}
 main.rd[data-tab=res] #pvcol,main.rd[data-tab=res] #imgcol,main.rd[data-tab=txt] #rescol,main.rd[data-tab=txt] #imgcol,main.rd[data-tab=img] #rescol,main.rd[data-tab=img] #pvcol{display:none}
 main.rd.noimg #pvimgw{display:block}main.rd.noimg #imgcol .zbtn{display:inline-flex}#imgfold{display:none}
 #pv .txt{font-size:21px}
 .kn{display:block;padding:16px}.khd{margin-bottom:14px}.fth{margin-bottom:16px}
 .wrap{padding-inline:16px}.cols{grid-template-columns:1fr}.banner{padding-inline:16px}.shelf{grid-template-columns:repeat(auto-fill,minmax(130px,1fr))}}
</style></head><body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
<symbol id="i-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5" style="fill:var(--nf,none)"/><path d="M16 16l4.5 4.5"/></symbol>
<symbol id="i-books" viewBox="0 0 24 24"><rect x="3" y="4" width="4.5" height="14.5" rx="1" style="fill:var(--nf,none)"/><rect x="9" y="4" width="4.5" height="14.5" rx="1" style="fill:var(--nf,none)"/><path d="M15.3 5.4l3.6-1 3 12.9-3.6 1z" style="fill:var(--nf,none)"/><path d="M3 8h4.5M9 8h4.5M2.5 21.3h19"/></symbol>
<symbol id="i-audit" viewBox="0 0 24 24"><path d="M7.5 3.5l-4 4 4 4M13 3.5l-4 4 4 4"/><path d="M11 17.3l3.2 3.2 6.3-7"/></symbol>
<symbol id="i-draft" viewBox="0 0 24 24"><path d="M19 12.5V19a1.5 1.5 0 01-1.5 1.5h-12A1.5 1.5 0 014 19V6.5A1.5 1.5 0 015.5 5H12" style="fill:var(--nf,none)"/><path d="M9.5 14.5l.8-3.4 7.5-7.5a1.8 1.8 0 012.6 2.6l-7.5 7.5z"/></symbol>
<symbol id="i-fav" viewBox="0 0 24 24"><path d="M6 4h12v16l-6-4.5L6 20z" style="fill:var(--nf,none)"/></symbol>
<symbol id="i-pen" viewBox="0 0 24 24"><path d="M5 19l1-4L16 5l3 3L9 18z"/><path d="M4 21h9"/></symbol>
<symbol id="i-two" viewBox="0 0 24 24"><path d="M12 6c-2-1.5-5-2-8.5-2v14c3.500 0 6.500.5 8.500 2 2-1.500 5-2 8.500-2V4C17 4 14 4.500 12 6zM12 6v14"/></symbol>
<symbol id="i-copy" viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/></symbol>
<symbol id="i-warn" viewBox="0 0 24 24"><path d="M12 4l9 16H3z"/><path d="M12 10v4.5"/><path d="M12 17.3h.01"/></symbol>
<symbol id="i-image" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="2"/><circle cx="9.5" cy="9.5" r="1.6"/><path d="M20 15.5L15.5 11 6 20"/></symbol>
<symbol id="i-toc" viewBox="0 0 24 24"><path d="M9 6.5h11M9 12h11M9 17.5h11"/><path d="M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01"/></symbol>
<symbol id="i-scan" viewBox="0 0 24 24"><path d="M4 8.5V6a2 2 0 012-2h2.5M15.5 4H18a2 2 0 012 2v2.5M20 15.5V18a2 2 0 01-2 2h-2.5M8.5 20H6a2 2 0 01-2-2v-2.5"/><path d="M4 12h16"/></symbol>
<symbol id="i-doc" viewBox="0 0 24 24"><path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4"/><path d="M9.5 12h6M9.5 15h6M9.5 18h4"/></symbol>
<symbol id="i-zin" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/><path d="M11 8.5v5M8.5 11h5"/></symbol>
<symbol id="i-zout" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/><path d="M8.5 11h5"/></symbol>
<symbol id="i-chev" viewBox="0 0 24 24"><path d="M6 9.5l6 6 6-6"/></symbol>
<symbol id="i-prev" viewBox="0 0 24 24"><path d="M9.5 6l6 6-6 6"/></symbol>
<symbol id="i-next" viewBox="0 0 24 24"><path d="M14.5 6l-6 6 6 6"/></symbol>
<symbol id="i-more" viewBox="0 0 24 24"><path d="M5.5 12h.01M12 12h.01M18.5 12h.01" stroke-width="3"/></symbol>
<symbol id="i-fold" viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/><path d="M20 4v16"/></symbol>
<symbol id="i-link" viewBox="0 0 24 24"><path d="M4 5h16v11h-9l-4 4v-4H4z"/><path d="M8.5 9h7M8.5 12h4"/></symbol>
<symbol id="i-unfold" viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/><path d="M4 4v16"/></symbol>
</defs></svg>
<header><img class="lg" src="/icon.png" alt="بُغية">
<nav><button data-p="search" class="on"><svg class="i"><use href="#i-search"/></svg>بحث</button><button data-p="books"><svg class="i"><use href="#i-books"/></svg>كتبي</button><button data-p="fawaid"><svg class="i"><use href="#i-fav"/></svg>الفوائد</button><button data-p="audit"><svg class="i"><use href="#i-audit"/></svg>المدقّق</button><button data-p="draft" id="nvd"><svg class="i"><use href="#i-draft"/></svg>المسودة<i id="dcount" style="display:none"></i></button></nav>
<button type="button" class="cl" id="clb" hidden><svg class="i"><use href="#i-link"/></svg>اربط بـClaude</button>
<span class="zm"><button type="button" id="zdn" title="تصغير الخطّ">أ−</button><button type="button" id="zup" title="تكبير الخطّ">أ+</button><button type="button" id="thm" title="المظهر: تلقائيّ (كويندوز) ← نهاريّ ← ليليّ">تلقائي</button></span><script>(function(){var k="bughya-zoom",z=1.1;try{var v=parseFloat(localStorage.getItem(k));if(v)z=v}catch(e){}function set(v){z=Math.min(2.2,Math.max(0.8,Math.round(v*100)/100));document.documentElement.style.zoom=z;document.documentElement.style.setProperty('--z',z);try{localStorage.setItem(k,z)}catch(e){}}set(z);document.getElementById("zup").onclick=function(){set(z+0.1)};document.getElementById("zdn").onclick=function(){set(z-0.1)}})()</script><div class="ver"><span>__VER__</span><button type="button" id="abt" title="عن البرنامج">عن البرنامج</button></div></header>
<div id="about" role="dialog" aria-modal="true" aria-label="عن البرنامج"><div class="abox">
<div class="ahd"><img src="/icon.png" alt="" width="52" height="52"><div><div class="t1">بُغية</div><div class="muted">الإصدار __VER__</div></div></div>
<div class="asec"><span class="muted">تطوير</span><br><span class="t2" dir="ltr">Omar Elmnfi</span></div>
<div class="asec">«بُغية» قارئٌ لكتبك على جهازك: تبحث فيها وتنقل منها بعزوٍ كامل، وتتحقّق من إحالات ما تكتبه.</div>
<div class="asec"><button class="btn2" id="updchk">تحقّق من وجود تحديث</button> <span id="updres" class="muted"></span></div>
<div class="asec" id="abwl" style="display:none">وصلة Claude (اختيارية): <span class="lnk" id="abwlb">افتح صفحتها</span></div>
<div class="asec"><button class="btn2" id="unins">إزالة البرنامج من جهازك</button>
<div id="uninsq" style="display:none;margin-top:8px">تُزال «بُغية» من جهازك، وتبقى كتبُك المقروءة وإعداداتُك محفوظةً إن نصّبتها ثانية.<br>
<button class="btn" id="uninsy">نعم، أزِلها</button> <button class="btn2" id="uninsn">إلغاء</button></div></div>
<div class="asec muted">الأصل: مبنيٌّ على «هديّة وَتَد» من «وَتَد الوقفيّة للمساندة الأكاديميّة والتعليم».<br>خطُّ الاسم: الرقعة (Aref Ruqaa) برخصة SIL OFL.<br>قارئُ الكتب القديمة: «ورقة» من iEasyBooks، برخصة Apache-2.0.</div>
<div style="text-align:left;margin-top:8px"><button class="btn" id="abtx">إغلاق</button></div></div></div>
<div class="banner" id="updbar" style="display:none"></div>
<div class="banner" id="bkbar" style="display:none">مضى شهرٌ على آخر نسخةٍ احتياطيّة. <button class="btn2" id="bkbarmk">اصنعها الآن</button> <span class="lnk" id="bkbarno">لاحقًا</span></div>
<div class="dlg" id="bkhelp" role="dialog" aria-modal="true" aria-label="أين أحفظ النسخة؟"><div class="abox">
<h3>احفظ نسختك في مكانٍ آمن</h3>
<p><b>النسخة تحفظ:</b> مسوّداتك، وتصحيحاتك، وعناوين كتبك وتصنيفاتها، والنصّ المقروء من كتبك (فلا تحتاج إلى قراءتها من جديد).<br>
<b>ولا تحفظ:</b> ملفّات الكتب نفسها، إلّا إن اخترت ذلك. فاحفظ مجلّد كتبك أيضًا.</p>
<p class="warn"><b>لا تحفظ النسخة على القرص C نفسه</b>، فإن تعطّل الجهاز أو هُيِّئ من جديد ضاعت معه.</p>
<b>أين تحفظها؟</b>
<ul><li><b>ذاكرةٌ محمولة أو قرصٌ خارجيّ:</b> الأسهل والأسرع.</li>
<li><b>Google Drive:</b> يلزمه حساب Gmail، ومساحته المجانيّة ١٥ غيغابايت.
<ul><li>نزّل برنامج «Google Drive للكمبيوتر» من موقع قوقل وادخل بحسابك.</li>
<li>سيظهر لك قرصٌ جديد اسمه Google Drive، فاختره موضعًا للنسخة، فتُرفع وحدها.</li>
<li>أو ارفعها يدويًّا: افتح drive.google.com ← «جديد» ← «تحميل ملف».</li></ul></li>
<li><b>OneDrive:</b> إن كان مفعّلًا في ويندوز عندك، اختر مجلّده بالطريقة نفسها.</li></ul>
<b>بعد تهيئة الجهاز، أو عند الانتقال إلى جهازٍ آخر:</b>
<ol><li><b>انسخ كتبك</b> إلى الجهاز الجديد من الذاكرة المحمولة أو من Google Drive، وضعها في أيّ مجلّدٍ تريد.</li>
<li><b>نصّب «بُغية»</b> على الجهاز الجديد.</li>
<li>افتحه واضغط <b>«استرجع من نسخة»</b>، ثمّ اختر ملفّ النسخة.</li>
<li>سيسألك البرنامج: <b>«أين كتبك الآن؟»</b>، فدُلّه على مجلّدها. فيتعرّف على كلّ كتاب ولو تغيّر موضعه أو اسم الجهاز، وتعود إليك مسوّداتك وتصحيحاتك والنصّ المقروء كما كانت، دون قراءة الكتب من جديد.</li></ol>
<p><b>للانتقال إلى جهازٍ آخر:</b> اصنع نسخةً جديدة قبل الانتقال مباشرة، لتنقل آخر ما عملت.<br>
<b>ننصحك</b> بنسخةٍ جديدة كلّ شهر، أو بعد كلّ عملٍ كبير في مسوّداتك.</p>
<p class="muted">البرنامج لا يرفع شيئًا إلى الإنترنت بنفسه، فأنت من يختار مكان الحفظ.</p>
<div style="text-align:left"><button class="btn" id="bkhelpx">إغلاق</button></div></div></div>
<div class="dlg" id="bkrest" role="dialog" aria-modal="true" aria-label="استرجاعُ نسخة"><div class="abox"><div id="bkrbody"></div></div></div>
<div class="banner" id="ocrbar" style="display:none"></div>
<div class="banner" id="progbar" style="display:none;background:var(--acc2);color:var(--ink);border-color:var(--line)"></div>

<!-- ═════ أضف كتبًا ═════ -->
<section class="panel" id="p-welcome"><div class="wrap">
<div class="box2" id="wlc"><h2 style="margin:0">أهلًا بك في «بُغية»</h2>
<div class="help" style="font-size:16px">«بُغية» قارئٌ لكتبك على جهازك: تبحث فيها وتنقل منها بعزوٍ كامل، وتتحقّق من إحالات ما تكتبه. لا إنترنتَ ولا حسابَ؛ وكتبُك لا تغادر جهازك.</div></div>
<div class="box2" style="text-align:center">عندك نسخةٌ احتياطيّة من جهازٍ سابق؟ <span class="lnk" id="wrest">استرجعها</span></div>
<div id="dz">اسحب كتبَك أو مجلّدَ كتبك إلى هنا<small>بي دي إف (نصّيٌّ أو مصوَّر) · وورد · نصوص · صفحات ويب · كتب إلكترونيّة (epub) · صور</small>
<div class="acts" style="justify-content:center;margin-top:14px"><button class="btn" id="pickdir">اختر مجلّدًا من جهازك</button><button class="btn2" id="pickfiles">أو اختر ملفّات</button></div>
<input type="file" id="fileinp" multiple style="display:none"></div>
<div class="box2"><b>ما الفرق؟</b><div class="help">«اختر مجلّدًا» تقرأ بُغية الكتبَ من مكانها دون نسخ. والسحبُ يحفظ نسخةً من الكتب في مجلّد بيانات بُغية.</div><div id="upinfo" class="muted"></div><div id="srclist" class="muted"></div></div>
</div></section>

<!-- ═════ مدقّق الإحالات ═════ -->
<section class="panel" id="p-audit"><div class="wrap">
<div class="box2"><b>مدقّقُ الإحالات</b><div class="help">اسحب ملفًّا ممّا كتبتَ، بحثًا أو فصلًا أو مقالًا (ملفَّ وورد .docx) فيستخرج كلَّ نقلٍ بحاشيته، ويبحث عنه في كتبك المقروءة، ويحكم عليه. لا يكتب في ملفّك شيئًا.</div></div>
<div id="adz" style="border:3px dashed var(--acc);border-radius:16px;padding:26px;text-align:center;background:var(--acc2);font-size:19px;margin-bottom:12px">اسحب ملفَّ وورد هنا<small style="display:block;font-size:14px;color:var(--mute)">أو <span class="lnk" id="apick">اختره من جهازك</span></small><input type="file" id="ainp" accept=".docx" style="display:none"></div>
<div id="aprog"></div><div id="ares"></div>
<div class="box2"><b>كتاباتي (لا تُعدّ مصدرًا)</b><div class="help">إن كانت في مكتبتك كتاباتُك أنت (بحوثُك أو فصولُك) فعلّمها هنا، حتى لا يجد المدقّقُ نقلًا في كلامك أنت فيحسبه موجودًا في مصدره.</div>
<div class="acts"><button class="btn2" id="exopen">عدّل القائمة</button></div><div id="exbox" style="display:none"><input type="text" id="exf" placeholder="صفِّ بالعنوان…" style="width:100%;padding:4px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg);margin:6px 0"><div id="exlist" style="max-height:300px;overflow:auto"></div><div class="acts"><button class="btn" id="exsave">احفظ</button></div></div></div>
</div></section>

<!-- ═════ البحث ═════ -->
<section class="panel on" id="p-search">
<div class="sbar"><form id="sf"><input type="text" id="q" placeholder="ابحث في كتبك" autofocus><button class="btn">ابحث</button></form>
<span class="dd" id="optw"><button type="button" class="btn3" id="optb" aria-haspopup="true"><span id="optl">عبارةٌ متتالية</span> ▾</button><div class="ddp"><div class="opts">
<label>نوع البحث <select id="mode"><option value="phrase">عبارةٌ متتالية</option><option value="words">كلماتٌ مجتمعة في الصفحة</option><option value="any">أيُّ كلمةٍ منها</option><option value="near">كلمتان متقاربتان</option><option value="query">صيغةُ المتمرّس</option></select></label>
<label id="distw" style="display:none">بينهما <input type="number" id="dist" value="10" min="1" max="60" style="width:52px"> كلمة فأقلّ</label>
<label>في صنف <select id="fann"><option value="">كلّ الأصناف</option></select></label>
<label>في <select id="layer"><option value="all">المتن والحاشية</option><option value="body">المتن وحده</option><option value="foot">الحاشية وحدها</option></select></label>
<label title="لا يبحث عن: والصلاة، بالصلاة، للصلاة…"><input type="checkbox" id="exact"> بلا سوابق</label>
<label title="يجد الكلمة وإن أخطأت القراءةُ الآليّة في نقاطها"><input type="checkbox" id="rasm"> تسامحٌ مع أخطاء النقاط</label>
<label>الترتيب <select id="order"><option value="rank">الأقرب صلة</option><option value="book">بالكتاب والصفحة</option></select></label>
</div>
<div class="help" id="mhelp"></div>
<div class="ddgo"><button type="button" data-go="jiwar">ألفاظٌ مجاورة</button><button type="button" data-go="groups">مجموعات الألفاظ</button></div></div></span>
<span class="cov" id="cov"></span></div>
<div class="tabs" id="rtabs"><button type="button" data-tab="res" class="on">النتائج</button><button type="button" data-tab="txt">النصّ</button><button type="button" data-tab="img">الصورة</button></div>
<main class="rd nopage start" id="pv" data-tab="res">
<aside id="rescol"><div id="rhead"><span id="rsum"></span><span class="dd" id="facetw" style="display:none"><button type="button" class="btn3" id="facetb"></button><div class="ddp" id="facet"></div></span></div><section id="results"><div class="wait">اكتب ما تبحث عنه ثمّ «ابحث».<br><span style="font-size:14px">البحثُ بالكلمة وسوابقها (و، ف، ب، ك، ل، ال) لا بالجذر؛ والنجمةُ في صيغة المتمرّس بادئة: <b>صلا*</b></span></div></section></aside>
<section id="pvcol"><div class="pvempty" id="pvempty">اختر نتيجةً لتقرأ صفحتها هنا، وصورتُها بجانبها.</div><div id="pvstart"></div>
<div id="pvwrap" style="display:none">
<div class="pvtop"><button type="button" class="btn3" id="pvback" style="display:none"><svg class="i"><use href="#i-prev"/></svg><span>رجوع</span></button><div id="pvcite"></div>
<div class="pnav"><button type="button" class="btn3" id="pvprev" title="السهم الأيمن"><svg class="i"><use href="#i-prev"/></svg>السابقة</button>
<span class="pos"><input type="number" id="pvgo" min="1" title="اكتب رقمَ صفحةٍ ثمّ Enter"><span id="pvtot"></span></span>
<button type="button" class="btn3" id="pvnext" title="السهم الأيسر">التالية<svg class="i"><use href="#i-next"/></svg></button></div>
<button type="button" class="btn3" id="pvsearch2" style="display:none"><svg class="i"><use href="#i-search"/></svg>ابحث في هذا الكتاب</button>
<button type="button" class="btn3" id="pvfav" style="display:none"><svg class="i"><use href="#i-fav"/></svg><span></span></button>
<span class="dd" id="pvtocw" style="display:none"><button type="button" class="ibtn" id="pvtocb" title="الفهرس" aria-label="الفهرس"><svg class="i"><use href="#i-toc"/></svg></button><div class="ddp" id="pvtoc"></div></span>
<span class="dd" id="pvmore"><button type="button" class="ibtn" id="pvmoreb" title="المزيد" aria-label="المزيد"><svg class="i"><use href="#i-more"/></svg></button><div class="ddp">
<button type="button" id="pvsearch"><svg class="i"><use href="#i-search"/></svg>ابحث في هذا الكتاب</button>
<button type="button" id="pvflow" title="العرضُ وحده يتغيّر، لا نصُّ الكتاب"></button>
<button type="button" id="pvtwo"></button>
<div class="papr"><span>لون الورق</span><button type="button" data-paper="" title="كلون البرنامج" style="background:linear-gradient(135deg,#fbf8f1 50%,#12201a 50%)"></button><button type="button" data-paper="white" title="أبيض" style="background:#fff"></button><button type="button" data-paper="sepia" title="أصفر" style="background:#f3e6cb"></button><button type="button" data-paper="gray" title="رماديّ" style="background:#e4e5e1"></button><button type="button" data-paper="dark" title="داكن" style="background:#151817"></button></div>
<button type="button" id="pvcover"><svg class="i"><use href="#i-image"/></svg>اجعلها غلاف الكتاب</button>
<button type="button" id="pvren"><svg class="i"><use href="#i-doc"/></svg>بيانات الكتاب</button></div></span></div>
<div id="spread"></div><div class="head" id="pvhead"></div><div id="pvweak"></div><div class="note" id="pvnote"></div><div class="txt" id="pvbody"></div>
<div class="pvacts"><button type="button" class="btn3 gold" id="pvadd">+ أضف الصفحة إلى المسودة</button><button type="button" class="btn3" id="pvcopy"><svg class="i"><use href="#i-copy"/></svg><span>انسخ الصفحة بالعزو</span></button><span id="pvmeth" class="tag"></span></div>
<div id="wcard" style="display:none" role="dialog" aria-label="الكلمة وتصحيحها"></div>
<div class="foot" id="pvfoot"></div><div id="pvayat"></div></div></section>
<aside id="imgcol"><div class="chd"><b>صورة الصفحة</b><button type="button" class="ibtn zbtn" id="zimgout" title="صغّر الصورة" aria-label="صغّر الصورة"><svg class="i"><use href="#i-zout"/></svg></button><button type="button" class="ibtn zbtn" id="zimgin" title="كبّر الصورة" aria-label="كبّر الصورة"><svg class="i"><use href="#i-zin"/></svg></button><button type="button" class="ibtn" id="imgfold" title="اطوِ الصورة فيتّسع النصّ" aria-label="اطوِ الصورة"><svg class="i"><use href="#i-fold"/></svg></button></div>
<div id="pvimgw"></div></aside>
</main>
</section>

<!-- ═════ الفوائد ═════ -->
<section class="panel" id="p-fawaid"><div class="kn">
<div class="khd"><h1 class="ptl">الفوائد</h1><span class="muted" id="fvn"></span><label class="bfind"><svg class="i" aria-hidden="true"><use href="#i-search"/></svg><input type="text" id="fvq" placeholder="ابحث في فوائدك وتعليقاتك" aria-label="ابحث في فوائدك وتعليقاتك"></label><button type="button" class="btn3" id="fvdocx">صدّر إلى وورد</button></div>
<div class="fth" id="fvth"></div><div><div class="banner" id="fvundo" style="display:none;margin-bottom:12px"></div><div id="fvl"></div></div></div></section>
<div id="selbar" role="toolbar" aria-label="ما يُفعل بالمحدَّد"></div><div id="favcard" role="dialog" aria-label="الفائدة"></div>

<!-- ═════ المسوّدة ═════ -->
<section class="panel" id="p-draft"><div class="wrap">
<div class="dtop"><select id="dsel" aria-label="المسودة"></select><span class="dmw"><button class="btn2" id="dmore" aria-label="خيارات المسودة" title="مسودة جديدة · أعد التسمية · احذف">⋯</button><div id="dmenu" class="dmenu"><button type="button" id="dnew">مسودة جديدة</button><button type="button" id="dren">أعد التسمية</button><button type="button" id="ddel">احذف المسودة</button></div></span>
<button class="btn2" id="dfh" title="اجعل الفقرة التي فيها المؤشّر عنوانًا">عنوان</button><button class="btn2" id="dfp" title="اجعلها نصًّا عاديًّا">نصّ</button>
<span style="flex:1"></span><button class="btn" id="ddocx">وورد</button><button class="btn2" id="dpdf">PDF</button><button class="btn2" id="dprint">طباعة</button></div>
<div class="dinl" id="dnamebox" style="display:none"><input type="text" id="dnamei" placeholder="اسمُ المسودة، مثل: المبحث الأول"><button class="btn" id="dnameok">احفظ</button><button class="btn2" id="dnamex">إلغاء</button></div>
<div class="banner" id="ddelq" style="display:none;margin-bottom:12px"></div>
<div class="banner" id="dundo" style="display:none;margin-bottom:12px"></div>
<div class="dpaper"><div id="dhint" class="muted" style="display:none">اكتب هنا كلامك كما تكتب في وورد. ولتضع نقلًا: اجعل المؤشّر حيث تريده، ثمّ اضغط «+ أضف إلى المسودة» تحت نتيجةٍ في البحث، أو بعد تحديد نصٍّ في عارض الصفحة؛ فيدخل النقلُ في موضع المؤشّر، وعزوُه في الحواشي.</div>
<div id="ded" contenteditable="true" spellcheck="false" role="textbox" aria-multiline="true" aria-label="نصّ المسودة"></div>
<div id="dfn"></div></div>
<div class="dleg"><span><i style="background:var(--qt)"></i>نقلٌ مطابقٌ لصفحته</span><span><i style="background:var(--qty);box-shadow:inset 0 -2px 0 var(--qtyl)"></i>لم يُقابَل بالصورة</span><span><i style="background:var(--qtr);box-shadow:inset 0 -2px 0 var(--qtrl)"></i>لا يطابق نصَّ الصفحة</span><span><i style="background:var(--qta)"></i>آية</span><span>· اضغط النقلَ لترى عزوه وتعدّله أو تحذفه</span></div>
</div></section>
<div id="dqt" role="dialog" aria-label="النقل"></div>
<div id="dqe" role="dialog" aria-modal="true" aria-label="تعديل النقل"><div class="abox"><b style="font:700 21px var(--text)">تعديلُ النقل</b>
<div class="help">قصِّر النقلَ أو صحّحه من صورة الصفحة؛ ثمّ يُقابَل بالصفحة من جديد ويظهر حكمُه.</div>
<textarea id="dqet" rows="7"></textarea><div class="acts"><button class="btn" id="dqeok">احفظ</button><button class="btn2" id="dqex">إلغاء</button></div></div></div>
<iframe id="dpf" title="طباعة المسودة" style="position:absolute;width:0;height:0;border:0;left:-9999px"></iframe>

<!-- ═════ ألفاظٌ مجاورة ═════ -->
<section class="panel" id="p-jiwar"><div class="wrap">
<div class="box2"><form id="jf" class="row"><input type="text" id="jq" placeholder="لفظٌ تعرفه، مثل: خبر الآحاد" style="flex:1;font-size:19px;padding:6px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg)"><button class="btn">ابحث</button></form>
<div class="help">تعرض أكثرَ الكلمات التي تسبق اللفظَ وتليه في كتبك، فيظهر المصطلحُ المركّب والعباراتُ التي يُعبَّر بها عن المسألة. اضغط عبارةً لتبحث بها، أو «+» لتضيفها إلى مجموعة.</div></div>
<div id="jres"></div></div></section>

<!-- ═════ مجموعاتي ═════ -->
<section class="panel" id="p-groups"><div class="wrap">
<div class="box2"><b>مجموعاتُ الألفاظ</b><div class="help">اجمع الألفاظ التي يُعبَّر بها عن مسألةٍ واحدة (مثل: خبر الآحاد · خبر الواحد · أخبار الآحاد)، ثمّ ابحث بها كلّها دفعةً واحدة، كلُّ لفظٍ مع سوابقه. وتُحفظ على جهازك في ملفّ «مجموعات-الألفاظ.json».</div></div>
<div class="box2"><div class="row"><input type="text" id="gname" placeholder="اسمُ المجموعة" style="flex:1;padding:4px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg)"></div>
<textarea id="gterms" rows="4" placeholder="لفظٌ في كلّ سطر" style="width:100%;margin-top:6px;padding:4px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg)"></textarea>
<div class="acts"><button class="btn" id="gsave">احفظ المجموعة</button><button class="btn2" id="gmeasure">كم مرّةً ورد كلُّ لفظ؟</button><button class="btn2" id="gclear">مجموعةٌ جديدة</button></div>
<div id="gm"></div></div>
<div id="glist"></div></div></section>

<!-- ═════ الكتب ═════ -->
<section class="panel" id="p-books"><div class="wrap">
<div class="bhead"><span class="muted" id="bcount"></span><span class="bacts"><button type="button" class="bq" data-go="status">حال المكتبة</button><button type="button" class="bq" id="gobk">النسخة الاحتياطية</button><button type="button" class="btn3 gold" data-go="welcome">أضف كتباً</button></span></div>
<div class="btool"><label class="bfind"><svg class="i" aria-hidden="true"><use href="#i-search"/></svg><input type="text" id="bf" placeholder="ابحث بعنوان الكتاب أو مؤلفه" aria-label="ابحث عن كتاب بعنوانه أو مؤلّفه"></label><div class="bsrt" id="bsort" role="group" aria-label="ترتيب الكتب"><button type="button" data-o="name">أبجدي</button><button type="button" data-o="new">الأحدث</button></div></div>
<div class="ctabs" id="bchips"></div>
<div class="shelf" id="btab"></div></div></section>

<!-- ═════ حالُ المكتبة ═════ -->
<section class="panel" id="p-wasla"><div class="wrap"><div class="box2 wl">
<b>اربط بُغية بـClaude</b><span class="tag">اختياري</span>
<div class="help">إن كان عندك تطبيق Claude على هذا الجهاز، فاسأله بلغتك فيبحث في كتبك ويجيبك بالعزو. والوصلة تقرأ مكتبتك ولا تغيّر فيها شيئًا.</div>
<div class="prv">كتبك تبقى على جهازك، لكن المقاطع التي يقرؤها Claude ليجيبك تُرسل إليه.</div>
<div class="row" id="wl1"><button class="btn" id="wlgo">ركّب الوصلة</button><button class="btn2" id="wlwhy">ما فائدتها؟</button></div>
<div id="wlwt" class="wlm" style="display:none">تسأل Claude مثلًا: «اجمع ما في كتبي عن حدوث العالم»، فيبحث في مكتبتك، ويقرأ الصفحات، ويقابل كل نقل بصفحته، ويفتح لك صورتها. والحكم على ما يجمعه لك أنت: فقد يخطئ في الفهم والاختيار.</div>
<div id="wl2" style="display:none">
<ol><li>أغلق تطبيق Claude تمامًا: من أيقونته بجوار الساعة، اختر <b>Quit</b>.</li><li>اضغط <b>«افتح الوصلة في Claude»</b>، فتظهر لك نافذة التركيب.</li><li>اضغط فيها <b>Install</b>، ثم ابدأ محادثة جديدة.</li></ol>
<div class="ask"><span>جرّبها بهذا السؤال: <span id="wlq">ابحث في مكتبتي في بُغية عن «حدوث العالم»، واذكر العزو.</span></span><button class="btn2" id="wlcp">انسخ السؤال</button></div>
<div class="row"><button class="btn" id="wlopen">افتح الوصلة في Claude</button><button class="btn2" id="wlsave">احفظ ملف الوصلة</button></div>
<div id="wlmsg" class="wlm" style="display:none"></div>
<details><summary>لم تظهر نافذة التركيب؟</summary><div class="wlm">احفظ ملف الوصلة، ثم افتح إعدادات Claude <span dir="ltr">(Settings)</span>، واختر <b>Desktop app</b>، ثم <b>Manage</b> بجانب <b>Extensions</b>، ثم <b>Advanced settings</b>، ثم <b>Install Extension</b>، واختر الملف من التنزيلات. وإن كان حسابك تابعًا لمؤسسة فقد يلزمك إذن المشرف عليه.</div></details>
<details><summary>كيف أزيلها؟</summary><div class="wlm">من الموضع نفسه في إعدادات Claude <span dir="ltr">(Extensions)</span>: افتح «بُغية» وأزلها. ولا يتغير بذلك شيء في بُغية ولا في كتبك.</div></details></div>
<div class="row"><span class="lnk" id="wlhide">أخفِ الزر من القائمة</span></div></div></div></section>

<section class="panel" id="p-status"><div class="wrap">
<div class="box2"><pre id="stext">…</pre></div>
<div class="box2"><button class="btn" id="upd">حدّث المكتبة</button> <button class="btn2" id="stopb">أوقف القراءة</button>
<div class="help">يقرأ ما جدّ من الكتب في مجلّداتك، ويُكمل ما لم تكتمل قراءتُه، في الخلفيّة. والبحثُ يعمل فيما قُرئ ريثما تكتمل. والكتبُ المصوَّرة تأخذ وقتًا.</div>
<pre id="utext" class="muted"></pre></div>
<div class="box2" id="mrbox" style="display:none"><b>مراجعة الكتب المصوَّرة بقارئ «ورقة»</b>
<div class="help">يقرأ قارئ ويندوز كتبك المصوَّرة سريعًا فتبحث فيها، ثمّ يعيد «ورقة» قراءتها صفحةً صفحة وأنت بعيدٌ عن الجهاز، ولا يبدّل نصّ الصفحة إلّا إن كانت قراءته أرجح. يعمل والبرنامج مفتوح والجهاز موصولٌ بالكهرباء، ويقف حين تعود إلى الفأرة أو لوحة المفاتيح. ولا يمسّ صفحةً لك فيها تصحيحٌ أو فائدة.</div>
<div id="mrtext" class="muted" style="margin:6px 0"></div><button class="btn2" id="mrsw"></button></div>
<div class="box2" id="bkbox"><b>النسخة الاحتياطيّة</b>
<div class="bkl muted" id="bklast">…</div>
<button class="btn" id="bkmk">اصنع نسخةً احتياطيّة</button> <button class="btn2" id="bkrs">استرجع من نسخة</button>
<label id="bkbl" style="display:none;margin-top:8px;font-size:14px"><input type="checkbox" id="bkbooks"> ومعها الكتبُ التي سحبتَها إلى البرنامج (<span id="bkbsz"></span>)</label>
<div id="bkprog"><i></i></div><div id="bktext" class="help"></div>
<div class="help"><span class="lnk" id="bkhelpo">أين أحفظها؟</span></div></div></div></section>

<div id="ren" role="dialog" aria-modal="true" aria-label="بيانات الكتاب"><div class="abox">
<b style="font:700 22px var(--text)">بياناتُ الكتاب</b> <span class="muted" id="renid"></span>
<div class="help">اكتبها من صفحة عنوان الكتاب. وتظهر في النتائج والعزو بدل اسم الملفّ، ولا يتغيّر الملفّ نفسه.</div>
<div class="acts" style="margin:4px 0 8px"><button class="btn2" id="renimg">افتح الكتاب لترى صفحة عنوانه</button></div>
<label class="fl">العنوان<input type="text" id="rent"></label>
<label class="fl">المؤلّف <span class="muted">(اختياريّ)</span><input type="text" id="rena"></label>
<label class="fl">سنةُ الوفاة <span class="muted">(اختياريّ)</span><input type="text" id="rend" placeholder="مثل: ٧٢٨ هـ"></label>
<div class="acts" style="justify-content:flex-start;margin-top:10px"><button class="btn" id="rensave">احفظ</button><button class="btn2" id="renx">إلغاء</button></div></div></div>
<div id="toast"></div><div id="cmenu" role="menu"></div>

<script>
const $=s=>document.querySelector(s), AR=n=>String(n).replace(/\d/g,d=>'٠١٢٣٤٥٦٧٨٩'[d]);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function toast(t){const e=$('#toast');e.textContent=t;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>e.style.display='none',1600)}
async function api(path,params,post){
  const url=path+(params?'?'+new URLSearchParams(params):'');
  const r=await fetch(url,post?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(post)}:{});
  return r.json();
}
async function copy(t){try{await navigator.clipboard.writeText(t)}catch(e){const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();document.execCommand('copy');a.remove()}toast('نُسخ ✓')}
setInterval(()=>fetch('/api/ping').catch(()=>{}),20000);

// ── التبويبات
document.querySelectorAll('header nav button').forEach(b=>b.onclick=()=>show(b.dataset.p));
document.querySelectorAll('[data-go]').forEach(b=>b.onclick=()=>{document.querySelectorAll('.dd.on').forEach(x=>x.classList.remove('on'));show(b.dataset.go)});
// أشرطةُ التنبيه فوق الشاشات (التحديث، القراءة الآليّة، تقدّمُ القراءة) تأخذ من ارتفاع شاشة البحث، فلا يخرج أسفلُ أعمدتها عن النافذة
(function(){const bars=['#updbar','#ocrbar','#progbar'].map(s=>$(s)).filter(Boolean);
  const fit=()=>document.documentElement.style.setProperty('--bh',bars.reduce((h,b)=>h+b.offsetHeight,0)+'px');
  if(window.ResizeObserver){const ro=new ResizeObserver(fit);bars.forEach(b=>ro.observe(b))}fit()})();
// الشاشاتُ التي ليس لها قسمٌ في الشريط تُعلِّم القسمَ الذي تُفتح منه
const NAVOF={fawaid:'fawaid',welcome:'books',status:'books',jiwar:'search',groups:'search'};
function show(p){
  if(p!='books'&&!BKAT&&$('#p-books').classList.contains('on'))BKAT={y:scrollY};
  if(p=='search'&&READ)leaveRead();$('#clb').classList.toggle('on',p=='wasla');
  document.querySelectorAll('header nav button').forEach(x=>x.classList.toggle('on',x.dataset.p==(NAVOF[p]||p)));
  document.querySelectorAll('.panel').forEach(x=>x.classList.toggle('on',x.id=='p-'+p));
  closeBar();closeFav();if(p=='books')loadBooks(); if(p=='fawaid')loadFav().then(drawFavs); if(p=='status'){loadStatus();loadBackup();loadMr()}if(p=='groups')loadGroups(); if(p=='welcome')loadSources(); if(p=='draft')loadDrafts();
}

// ── البحث
const HELP={phrase:'العبارةُ كما تكتبها، كلماتُها متتالية، ومع سوابق أوّل كلمة (والصلاة، بالصلاة…).',
 words:'كلُّ الكلمات في صفحةٍ واحدة بأيّ ترتيب، ومع سوابقها.',any:'أيُّ كلمةٍ منها، ومع سوابقها.',
 near:'كلمتان (أو أكثر) بينهما عددُ الكلمات الذي تحدّده فأقلّ، بلا سوابق.',
 query:'للمتمرّس: AND و OR و NOT و NEAR، والنجمةُ بادئة (صلا*)، والعبارةُ بين علامتي تنصيص. مثل: "خبر الواحد" AND العقيده',
 group:'مجموعةُ ألفاظ: كلُّ لفظٍ مع سوابقه، وأيُّها ورد.'};
const S={q:'',mode:'phrase',books:new Set(),offset:0,facet:[],total:0,params:null,results:[]};
$('#mode').onchange=()=>{$('#distw').style.display=$('#mode').value=='near'?'':'none';$('#mhelp').textContent=HELP[$('#mode').value];
  $('#optl').textContent=$('#mode').selectedOptions[0].textContent};
$('#mhelp').textContent=HELP.phrase;
// القوائمُ المنسدلة (خيارات البحث، الكتب، الفهرس، المزيد): تُفتح بزرّها، وتُغلق بالضغط خارجها أو بـEsc
document.querySelectorAll('.dd>button').forEach(b=>b.onclick=e=>{e.stopPropagation();const d=b.parentElement,on=!d.classList.contains('on');
  document.querySelectorAll('.dd.on').forEach(x=>x.classList.remove('on'));d.classList.toggle('on',on);if(on)fitDD(d)});
// القائمةُ تُفتح من جهة زرّها؛ فإن خرجت عن النافذة فُتحت من الجهة الأخرى، وإلّا ضاقت
function fitDD(d){const p=d.querySelector('.ddp'),e=document.documentElement,k=d.closest('#pvcol'),K=k&&k.getBoundingClientRect();p.style.insetInlineStart=p.style.insetInlineEnd=p.style.maxWidth='';
  const out=()=>{const r=p.getBoundingClientRect();return e.scrollWidth>e.clientWidth||r.left<0||K&&(r.right>K.right||r.left<K.left)};
  if(!out())return;
  p.style.insetInlineStart='auto';p.style.insetInlineEnd='0';
  if(!out())return;
  p.style.insetInlineStart='0';p.style.insetInlineEnd='';p.style.maxWidth=Math.max(200,d.getBoundingClientRect().right-8)+'px'}
document.addEventListener('click',e=>{if(!e.target.closest('.ddp'))document.querySelectorAll('.dd.on').forEach(x=>x.classList.remove('on'))});
document.addEventListener('keydown',e=>{if(e.key=='Escape')document.querySelectorAll('.dd.on').forEach(x=>x.classList.remove('on'))});
document.querySelectorAll('#pvmore .ddp button').forEach(b=>b.addEventListener('click',()=>$('#pvmore').classList.remove('on')));
$('#sf').onsubmit=e=>{e.preventDefault();S.books.clear();newSearch($('#q').value,$('#mode').value)};
['layer','exact','rasm','order','fann'].forEach(id=>$('#'+id).onchange=()=>{if(S.q)newSearch(S.q,S.mode,true)});
function newSearch(q,mode,keepBooks){
  if(FROM&&!S.books.has(FROM.b))FROM=null;
  q=q.trim(); if(!q)return; S.q=q;S.mode=mode;S.offset=0;S.results=[]; if(!keepBooks)S.books.clear();
  $('#pv').classList.remove('start');if(mode!='group')remember(q,mode);
  S.params={q,mode,dist:$('#dist').value,layer:$('#layer').value,exact:$('#exact').checked?1:0,rasm:$('#rasm').checked?1:0,order:$('#order').value,fann:$('#fann').value};
  run(true);
}
let GEN=0;
async function run(withFacet){
  const res=$('#results'),g=++GEN;
  if(S.offset==0)res.innerHTML='<div class="wait">يبحث…</div>';
  if(withFacet)loadFacet(g);   // قائمةُ الكتب تُحصى وحدها، والنتائجُ لا تنتظرها
  const p=Object.assign({},S.params,{offset:S.offset,limit:30,books:[...S.books].join(',')});
  const r=await api('/api/search',p);
  if(g!=GEN)return;            // بحثٌ أحدثُ منه بدأ
  if(r.error){res.innerHTML='<div class="wait err">'+esc(r.error)+'</div>';return}
  if(r.coverage)setCov(r.coverage);
  const first=S.offset==0;
  S.total=r.pages;S.bookN=r.books;S.results=S.results.concat(r.results);
  drawResults();
  if(first&&S.results.length){const x=S.results[0];openPage(x.book_id,x.n,true,true)}   // أوّلُ نتيجةٍ تُفتح وحدها، فلا يبقى عمودُ النصّ فارغًا
}
// آخرُ ما بُحث عنه: على هذا الجهاز وحده (في المتصفّح)، ويُضغط فيُبحث به ثانية
function recent(){try{return JSON.parse(localStorage.getItem('bughya-recent')||'[]')}catch(e){return []}}
function remember(q,mode){try{const a=recent().filter(x=>!(x.q==q&&x.mode==mode));a.unshift({q,mode});localStorage.setItem('bughya-recent',JSON.stringify(a.slice(0,10)))}catch(e){}}
async function drawStart(){
  const w=$('#pvstart'),rec=recent();let gs=[];try{gs=await api('/api/groups')}catch(e){}
  w.innerHTML='<div class="lead">اكتب ما تبحث عنه ثمّ «ابحث». البحثُ بالكلمة وسوابقها (و، ف، ب، ك، ل، ال) لا بالجذر؛ والنجمةُ في صيغة المتمرّس بادئة: <b>صلا*</b></div>'+
    (rec.length?'<div class="sbox"><h3>آخرُ ما بحثتَ عنه</h3>'+rec.map((x,i)=>'<button type="button" class="chip" data-rq="'+i+'">'+esc(x.q)+'</button>').join('')+'</div>':'')+
    (Array.isArray(gs)&&gs.length?'<div class="sbox"><h3>مجموعاتُ ألفاظك</h3>'+gs.map((g,i)=>'<button type="button" class="chip" data-rg="'+i+'" title="'+esc(g.terms.join(' · '))+'">'+esc(g.name)+' <i>'+AR(g.terms.length)+'</i></button>').join('')+'</div>':'')+
    '<div class="sbox"><h3>مكتبتُك</h3><span id="stcov" class="muted"></span> <button type="button" class="btn2" data-go2="books">كتبي</button></div>';
  if(COV)$('#stcov').textContent=$('#cov').textContent;else api('/api/coverage').then(c=>{if(!c.error){setCov(c);$('#stcov').textContent=$('#cov').textContent}});
  w.querySelectorAll('[data-rq]').forEach(b=>b.onclick=()=>{const x=rec[+b.dataset.rq];$('#q').value=x.q;$('#mode').value=x.mode;$('#mode').onchange();newSearch(x.q,x.mode)});
  w.querySelectorAll('[data-rg]').forEach(b=>b.onclick=()=>{const g=gs[+b.dataset.rg];$('#q').value='مجموعة: '+g.name;$('#mhelp').textContent=HELP.group+' ('+g.terms.join(' · ')+')';newSearch(g.terms.join('\n'),'group')});
  w.querySelectorAll('[data-go2]').forEach(b=>b.onclick=()=>show(b.dataset.go2));
}
drawStart();
let FGEN=0;
async function loadFacet(g){
  const fg=++FGEN;
  $('#facetw').style.display='';$('#facetb').textContent='الكتب تُحصى…';
  $('#facet').innerHTML='<div class="muted" style="font-size:14px">الكتبُ التي ورد فيها تُحصى…</div>';
  const r=await api('/api/search',Object.assign({},S.params,{facet:'only'}));
  if(fg!=FGEN)return;
  if(r.error){$('#facetb').textContent='الكتب ▾';$('#facet').innerHTML='<div class="muted err" style="font-size:14px">'+esc(r.error)+'</div>';return}
  S.facet=r.facet||[];drawFacet();
}
// قائمةُ الكتب التي ورد فيها ما يُبحث عنه: زرٌّ في رأس النتائج («في ٤ كتب ▾») يفتحها، فيُحصر البحثُ فيما يُختار منها
function drawFacet(){
  const f=$('#facet'),n=S.facet.length;
  $('#facetb').textContent=(S.books.size?'في '+AR(S.books.size)+' من '+AR(n):'في '+AR(n))+' '+(n==1?'كتاب':n==2?'كتابين':n<=10?'كتب':'كتابًا')+' ▾';
  if(!n){f.innerHTML='<div class="muted">—</div>';return}
  f.innerHTML='<div class="acts" style="margin-bottom:4px"><b style="flex:1;font-size:14px">احصر البحث في:</b><button class="btn2" id="fall">كلُّها</button></div>'+
   S.facet.map(b=>'<label class="bk"><input type="checkbox" data-b="'+b.book_id+'" '+(S.books.has(b.book_id)?'checked':'')+'> <span class="t">'+
   (b.unclear?'<span class="fname">'+esc(b.title)+'</span>':esc(b.title))+(b.volume?' ج'+AR(b.volume):'')+
   (b.unclear?'<br>'+noTitle(b.book_id):'')+
   (b.author?'<br><span class="muted" style="font-size:12px">'+esc(b.author)+(b.death?' (ت '+esc(b.death)+')':'')+'</span>':'')+
   '</span><span class="c" title="مواضع">'+AR(b.occurrences||b.pages)+'</span></label>').join('');
  f.querySelectorAll('input[data-b]').forEach(c=>c.onchange=()=>{const id=+c.dataset.b;c.checked?S.books.add(id):S.books.delete(id);S.offset=0;S.results=[];drawFacet();run(false)});
  $('#fall').onclick=()=>{S.books.clear();drawFacet();S.offset=0;S.results=[];run(false)};
}
function snipHTML(s){return esc(s).replace(/【/g,'<mark>').replace(/】/g,'</mark>').replace(/ ⏎ /g,' ')}
// بطاقةُ النتيجة أسطرٌ قليلة: يُختصر ما قبل أوّل موضعٍ ليظهر اللفظُ فيها. والفاصلُ بجانب الرقم «،» لا «·»: النقطةُ بين الأرقام العربيّة تُقرأ صفرًا
function snipCut(s){const i=s.indexOf('【');if(i<70)return s;const k=s.indexOf(' ',i-55);return '… '+s.slice(k>0&&k<i?k+1:i)}
function plain(s){return s.replace(/[【】]/g,'').replace(/ ⏎ /g,' ').replace(/^… | …$/g,'')}
function citeFull(x){return x.cite+'، رقم الكتاب '+AR(x.book_id)}
// العنوانُ يلتفّ إن طال، وما بعده (الجزء والصفحة) لا ينكسر بين سطرين
// كتابٌ اسمُه اسمُ ملفٍّ لا يدلّ عليه: يظهر الاسمُ باهتًا، وبعده ما يُفعل
function noTitle(id){return '<span class="nt">بلا عنوان — <span class="lnk" data-ren="'+id+'">اكتب عنوانه</span></span>'}
function citeHTML(c,unclear){const m=String(c||'').match(/^(«[^»]*»)\s*(.*)$/);
  return m?(unclear?'<span class="fname">'+esc(m[1])+'</span>':esc(m[1]))+(m[2]?' <span class="nw">'+esc(m[2]).replace(/ \(/g,'</span> <span class="nw">(')+'</span>':''):esc(c)}
function drawResults(){
  const res=$('#results');
  $('#rsum').textContent=S.results.length?cnt(S.total,'صفحةٌ','صفحتان','صفحات','صفحةً'):'';
  if(!S.results.length){res.innerHTML='<div class="wait">لم أجده في كتبك المقروءة'+covNote()+'.<br><span style="font-size:14px">جرّب «تسامحٌ مع أخطاء النقاط»، أو صيغةً أخرى للكلمة، أو «ألفاظٌ مجاورة».</span></div>';return}
  const lim=(S.books.size?' في الكتب المختارة':'')+(S.params&&S.params.fann?' في صنف «'+esc(S.params.fann)+'»':'');
  let h=lim||covNote()?'<div class="summary">'+lim+covNote()+'</div>':'';
  S.results.forEach((x,i)=>{
    h+='<div class="rc'+(x.book_id==PV.b&&x.n==PV.n?' cur':'')+'" data-open="'+i+'" title="افتح الصفحة">'+
      x.snippets.slice(0,1).map(s=>'<p class="sn">'+snipHTML(snipCut(s))+'</p>').join('')+
      '<div class="rcite">'+citeHTML(x.cite,x.unclear)+'، '+esc(x.layer)+'</div>'+
      (x.unclear?noTitle(x.book_id):'')+
      (x.method=='ocr'?'<span class="tag ocr">قراءةٌ آليّة</span>':'')+
      (x.via_ayat?'<span class="tag" title="لم يُقرأ لفظها سليمًا في الكتاب، وعُرفت بمطابقة الآية: '+esc(x.via_ayat.join('، '))+'">بمطابقة الآية</span>':'')+'</div>';
  });
  if(S.results.length<S.total)h+='<button class="btn3 rmore" id="more">المزيد ('+AR(S.total-S.results.length)+' باقية)</button>';
  res.innerHTML=h;
  res.querySelectorAll('[data-open]').forEach(b=>b.onclick=e=>{if(e.target.closest('[data-ren]'))return;const x=S.results[+b.dataset.open];openPage(x.book_id,x.n,true)});
  if($('#more'))$('#more').onclick=()=>{S.offset=S.results.length;run(false)};
}
function markCur(){document.querySelectorAll('#results .rc').forEach(c=>{const x=S.results[+c.dataset.open];c.classList.toggle('cur',!!x&&x.book_id==PV.b&&x.n==PV.n)})}
let COV=null;
// تمييزُ «قُرئ س من ص»: ٥ كتب · ١١ كتابًا · ١٠٠ كتاب
function ktb(n){const m=n%100;return m>=3&&m<=10?'كتب':m>10?'كتابًا':'كتاب'}
function setCov(c){COV=c;$('#cov').textContent='قُرئ '+AR(c.done)+' من '+AR(c.books)+' '+ktb(c.books)+'، '+AR(c.pages)+' صفحة'+(c.pending||c.reading?'، '+AR(c.pending+c.reading)+' لم تكتمل':'')}
function covNote(){return COV&&(COV.pending||COV.reading)?' — والبحثُ فيما قُرئ: '+AR(COV.done)+' '+ktb(COV.done)+' من '+AR(COV.books)+'، وما لم يُقرأ لم يُبحث فيه':''}

// ── عارضُ الصفحة
const PV={b:0,n:0,data:null};
// عددٌ ومعدودُه: ١ كلمةٌ واحدة · ٢ كلمتان · ٣–١٠ كلمات · ١١ فأكثر كلمةً
function cnt(n,one,two,few,many){return n==1?one+' واحدة':n==2?two:AR(n)+' '+(n%100>=3&&n%100<=10?few:many)}
let imgFold=(()=>{try{return localStorage.getItem('bughya-imgfold')=='1'}catch(e){return false}})();
async function openPage(b,n,img,auto){
  const rd=READ;if(!$('#p-search').classList.contains('on'))show('search');READ=rd;setRead();
  $('#pv').classList.remove('start');
  PV.b=b;PV.n=n;PV.data=null;drawBack();CARD=null;closeBar();closeFav();$('#wcard').style.display='none';markCur();if(!auto)setTab('txt');
  $('#pvempty').style.display='none';$('#pvwrap').style.display='';
  $('#pvcite').textContent='';$('#pvtot').textContent='';$('#pvgo').value=n;$('#pvbody').textContent='…';$('#pvfoot').textContent='';$('#pvhead').textContent='';$('#pvnote').textContent='';$('#pvweak').innerHTML='';$('#pvayat').innerHTML='';
  $('#pvimgw').innerHTML='';
  const r=await api('/api/page',{b,n});
  if(PV.b!=b||PV.n!=n)return;
  if(r.error||!r.length){$('#pvbody').innerHTML='<span class="err">'+esc(r.error||'لا صفحة بهذا الرقم.')+'</span>';PV.data=null;pvGrid();return}
  const p=r[0];PV.data=p;
  $('#pvcite').innerHTML=citeHTML(p.cite)+'<span class="nw">، رقم الكتاب '+AR(p.book_id)+'</span>';
  const m=$('#pvmeth');m.innerHTML=p.method=='ocr'?'<svg class="i"><use href="#i-scan"/></svg> قراءةٌ آليّة':'<svg class="i"><use href="#i-doc"/></svg> نصُّ الملفّ';m.className='tag'+(p.method=='ocr'?' ocr':'');
  $('#pvgo').value=p.n;
  $('#pvhead').textContent=p.head||'';
  $('#pvbody').innerHTML=hl(flowText(p.body||'—'));
  $('#pvfoot').innerHTML=p.foot?'<b>الحاشية:</b>\n'+hl(flowText(p.foot)):'';
  $('#pvnote').textContent=p.method=='ocr'?'قُرئت هذه الصفحة قراءةً آليّة، وفيها أخطاء؛ فالصورةُ تحسم قبل أيّ نقل.':'';
  $('#pvcover').disabled=p.unit!='صفحة';
  pvGrid();pvActs();
  paintFav();stand();setTwo();if(isTwo())drawTwo(p);
  else if(p.unit=='صفحة'&&!imgFold)showImg();          // النصُّ يظهر أوّلًا، والصورةُ تأتي حين تُجهَّز
  if(!BOOKS||BOOKS.error)try{BOOKS=await api('/api/books')}catch(e){}
  if(PV.b!=b||PV.n!=n)return;
  const bk=Array.isArray(BOOKS)&&BOOKS.find(x=>x.id==p.book_id);PV.total=bk?bk.pages:0;
  $('#pvtot').textContent=PV.total?'من '+AR(PV.total):'';
  $('#pvgo').max=PV.total||'';
  if(p.method=='ocr'&&(p.read2=='waraqa'||bk&&bk.read_by=='waraqa'))$('#pvnote').innerHTML='<div class="oldnote">قُرئت هذه الصفحة بقارئ «ورقة». وهو أدقّ في الطباعة القديمة، لكنّه يخطئ، وقد يُسقط سطرًا بلا علامة: قابل ما تنقله بصورة الصفحة.</div>';
  else if(bk&&OLD.includes(bk.btype)&&p.method=='ocr')$('#pvnote').innerHTML='<div class="oldnote">هذا الكتاب '+BT[bk.btype]+'، والقراءة الآلية فيه ضعيفة جدًّا: اعتمد على صورة الصفحة، ولا تنقل من النص المستخرج.'+(WRQ.ok?' ويمكنك أن تعيد قراءته بقارئ «ورقة» من بطاقته في «كتبي».':'')+'</div>';
  drawCatch(p);
  drawWords(p);       // المقروءةُ آليًّا، وصفحاتُ ملفّات وورد المصلَحة (يعيد لها الخادمُ كلماتِها بلا مواضع)
  loadPvToc(p);
  drawAyat(p);
}
// تصفّحُ الكتاب وحده (من كتبي أو المسودة أو المدقّق): بلا شريط بحثٍ ولا نتائج، وفي الرأس «رجوع» و«ابحث في هذا الكتاب».
// والبحثُ وحده: النتائجُ وبجانبها الصفحة. READ = الشاشةُ التي فُتح منها الكتاب، وnull في البحث
let READ=null;
const READ_NAME={books:'كتبي',draft:'المسودة',audit:'المدقّق',fawaid:'الفوائد',welcome:'كتبي',status:'كتبي'};
function readBook(b,n,from){READ=from||'books';openPage(b,n,true)}
// كتابٌ فُتح من شاشةٍ أخرى ثمّ انتُقل به إلى البحث: يبقى زرُّ الرجوع إلى تلك الشاشة ما بقي الكتابُ معروضًا
let FROM=null;
function leaveRead(){FROM={p:READ,b:PV.b};READ=null;setRead()}
function drawBack(){const p=READ||(FROM&&FROM.b==PV.b?FROM.p:'');$('#pvback').style.display=p?'':'none';if(p)$('#pvback span').textContent='رجوع إلى '+(READ_NAME[p]||'كتبي')}
function setRead(){const on=!!READ;$('#p-search').classList.toggle('read',on);
  document.querySelectorAll('header nav button').forEach(x=>x.classList.toggle('on',x.dataset.p==(on?(NAVOF[READ]||READ):'search')));
  $('#pvsearch2').style.display=on?'':'none';drawBack()}
// الأعمدة: بلا صفحةٍ مفتوحة لا عمودَ للصورة؛ وما لا صفحاتِ له (وورد ونصوص) أو طواه المستخدم: شريطٌ ضيّقٌ يُفتح منه
function pvGrid(){
  const g=$('#pv'),p=PV.data,has=!!(p&&p.unit=='صفحة');
  g.classList.toggle('nopage',!p||!has);g.classList.toggle('noimg',has&&imgFold);
  $('#imgfold').innerHTML='<svg class="i"><use href="#i-'+(imgFold?'unfold':'fold')+'"/></svg>';
  $('#imgfold').title=imgFold?'أظهر صورة الصفحة':'اطوِ الصورة فيتّسع النصّ';
  $('#rtabs [data-tab=img]').style.display=has?'':'none';
}
$('#imgfold').onclick=()=>{imgFold=!imgFold;try{localStorage.setItem('bughya-imgfold',imgFold?'1':'0')}catch(e){}
  pvGrid();if(!imgFold&&PV.data&&!$('#pvimgw img'))showImg()};
let IZ=1;
const setIZ=v=>{IZ=Math.min(3,Math.max(1,Math.round(v*4)/4));$('#pvimgw').style.setProperty('--iz',IZ)};
$('#zimgin').onclick=()=>setIZ(IZ+0.25);$('#zimgout').onclick=()=>setIZ(IZ-0.25);
// شاشةُ الجوّال: النتائج أو النصّ أو الصورة
function setTab(t){$('#pv').dataset.tab=t;document.querySelectorAll('#rtabs button').forEach(b=>b.classList.toggle('on',b.dataset.tab==t));
  if(t=='img'&&PV.data&&!$('#pvimgw img'))showImg()}
document.querySelectorAll('#rtabs button').forEach(b=>b.onclick=()=>setTab(b.dataset.tab));
// صفُّ «أضف إلى المسودة · انسخ بالعزو»: المحدَّدُ من نصّ الصفحة إن وُجد، وإلّا الصفحةُ كلُّها
function pvSel(){const s=getSelection();if(!PV.data||!s.rangeCount||s.isCollapsed)return '';
  const a=s.anchorNode;return ($('#pvbody').contains(a)||$('#pvfoot').contains(a))?String(s).replace(/\s+/g,' ').trim():''}
function pvActs(){const sel=!!pvSel();
  $('#pvadd').textContent=sel?'+ أضف المحدَّد إلى المسودة':'+ أضف الصفحة إلى المسودة';
  $('#pvcopy span').textContent=sel?'انسخ المحدَّد بالعزو':'انسخ الصفحة بالعزو'}
document.addEventListener('selectionchange',()=>{if(PV.data)pvActs()});
async function loadPvToc(p){
  if(PV.tocb!=p.book_id){PV.tocb=p.book_id;const r=await api('/api/toc',{b:p.book_id});PV.toc=Array.isArray(r)?r:[];
    $('#pvtoc').innerHTML=PV.toc.map(t=>'<div data-tn="'+t.n+'" style="padding-inline-start:'+(6+(Math.max(1,t.level||1)-1)*10)+'px">'+esc(t.title)+'</div>').join('');
    $('#pvtoc').querySelectorAll('[data-tn]').forEach(d=>d.onclick=()=>{$('#pvtocw').classList.remove('on');openPage(PV.b,+d.dataset.tn,true)})}
  $('#pvtocw').style.display=PV.toc&&PV.toc.length?'':'none';
  let cur=null;$('#pvtoc').querySelectorAll('[data-tn]').forEach(d=>{d.classList.remove('cur');if(+d.dataset.tn<=p.n)cur=d});
  if(cur)cur.classList.add('cur');
}
$('#pvtocb').addEventListener('click',()=>{const c=$('#pvtoc .cur');if(c)setTimeout(()=>c.scrollIntoView({block:'nearest'}),0)});
let PVW=null;
async function drawWords(p,keep){
  const r=await api('/api/words',{b:p.book_id,n:p.n});
  if(PV.n!=p.n||PV.b!=p.book_id)return;
  if(!keep)PVW=null;
  const old=$('#pvwnote');if(old)old.remove();
  if(!r.words){if(r.old){const n=document.createElement('div');n.className='note';n.id='pvwnote';n.textContent='قُرئ هذا الكتاب بإصدارٍ أقدم من «بُغية»، فلا تظهر فيه مواضعُ الكلمات في الصورة ولا تعليمُ المشكوك فيها. أعد قراءتَه لتظهر.';const bt=document.createElement('button');bt.className='btn2';bt.textContent='أعد قراءة هذا الكتاب';bt.onclick=async()=>{const x=await api('/api/reread-book',null,{b:p.book_id});toast(x.error||'بدأت إعادةُ القراءة');pollProgress()};n.appendChild(document.createTextNode(' '));n.appendChild(bt);$('#pvnote').appendChild(n);}return;}
  PVW=r;let doubts=0,fixed=0,oked=0;const SRC=r.text?'خطأً في بناء نصّ الملفّ':'خطأً في القراءة الآلية';
  const render=(lines,lay)=>{const sp=lineSeps(lines.map(l=>l.map(w=>w.x||w.t).join(' ')));
    return lines.map((l,i)=>l.map(w=>{if(w.d){doubts++;if(w.x)fixed++;else if(w.ok)oked++}
    const cls=w.x?' fx':w.ok?' okw':w.d?' dq':'';
    const tip=w.x?'صحّحتَها من الصورة · قُرئت: «'+w.t+'»':w.ok?'أقررتَها صحيحةً كما قُرئت':w.d?(w.c?'في قاموس كتبك، لكنّها لم ترد فيها بجوار ما حولها، وورد مكانَها ما يخالفها في النقط؛ فقد تكون '+SRC+': قابلها بالصورة':'ليست في قاموس كتبك، فقد تكون '+SRC+': قابلها بالصورة'):'';
    return '<span class="wd'+cls+'" data-l="'+lay+'" data-i="'+w.i+'"'+(tip?' title="'+esc(tip)+'"':'')+(w.b?' data-b="'+w.b.join(',')+'"':'')+'>'+esc(w.x||w.t)+'</span>'}).join(' ')+(i<lines.length-1?sp[i]:'')).join('')};
  $('#pvbody').innerHTML=render(r.body||[],'body');
  if(r.margin)p.footName=r.margin;
  if(r.foot&&r.foot.length&&p.foot)$('#pvfoot').innerHTML='<b>'+(r.margin||'الحاشية')+':</b>\n'+render(r.foot,'foot');
  document.querySelectorAll('#pv .wd').forEach(s=>s.onclick=e=>{if(!String(getSelection()).trim()&&!favAt(e))openCard(s)});paintFav();
  const n=document.createElement('div');n.className='note';n.id='pvwnote';
  n.textContent=(r.text?(!r.lexicon?'':doubts?('نصُّ هذا الملفّ أُعيد بناؤه من خطّه، وقد يخطئ البناء. و'+AR(doubts)+' كلمةً تحتها خطٌّ متموّجٌ برتقاليّ: ليست في قاموس كتبك، أو هي فيه لكنّها غريبةٌ بين جارتيها؛ فقابلها بصورة الصفحة قبل نقلها. وما لا خطَّ تحته قد يكون خاطئًا أيضًا.')
    :'نصُّ هذا الملفّ أُعيد بناؤه من خطّه، ولم تُعلَّم كلمةٌ في هذه الصفحة؛ وهذا لا يعني أنّها كلَّها صواب.')
    :!r.lexicon?'اضغط أي كلمة لترى موضعها في الصورة. (تعليم الكلمات المشكوك فيها يحتاج كتبًا نصيّة أكثر في مكتبتك.)'
    :doubts?('اضغط أي كلمة لترى موضعها في الصورة. و'+AR(doubts)+' كلمةً تحتها خطٌّ متموّجٌ برتقاليّ، وتُؤطَّر في الصورة: ليست في قاموس كتبك، أو هي فيه لكنّها غريبةٌ بين جارتيها؛ فقد تكون خطأً في القراءة الآلية، فقابلها بالصورة قبل نقلها. وما لا خطَّ تحته قد يكون خاطئًا أيضًا.')
    :'اضغط أي كلمة لترى موضعها في الصورة. ولم تُعلَّم كلمةٌ في هذه الصفحة: كلُّها في قاموس كتبك وليس فيها ما يُستغرب موضعُه، وهذا لا يعني أنّها كلَّها صواب.')+
    ' واضغط كلمةً لتصحّحها من الصورة: يُحفظ تصحيحُك منفصلًا ويبقى نصُّ الكتاب كما قُرئ.'+
    (r.stale?' ('+AR(r.stale)+' من تصحيحاتك السابقة في هذه الصفحة لم يُطبَّق: تغيّر نصُّها بعد إعادة قراءتها.)':'');
  $('#pvnote').appendChild(n);
  drawWeak(r,doubts,fixed,oked);
  drawImgBoxes((document.querySelector('#pv .wd.on')||{}).dataset?.b);
}
// «قراءة هذه الصفحة ضعيفة»: إذا بلغ المعلَّمُ WEAK_SHARE من كلمات الصفحة، وWEAK_MIN كلماتٍ على الأقلّ (الحدُّ في أوّل wajiha.py)
const WEAK_SHARE=__WEAK_SHARE__,WEAK_MIN=__WEAK_MIN__;
function drawWeak(r,doubts,fixed,oked){
  const all=[...(r.body||[]),...(r.foot||[])].flat().filter(w=>/[ء-ي]/.test(w.t)).length;
  const w=$('#pvweak');w.innerHTML='';
  if(!all||doubts<WEAK_MIN||doubts/all<WEAK_SHARE)return;
  const done=(fixed?'، صحّحتَ منها '+(fixed==1?'واحدة':cnt(fixed,'','اثنتين','','')):'')+(oked?(fixed?' وأقررتَ ':'، أقررتَ منها ')+(oked==1?'واحدة':cnt(oked,'','اثنتين','',''))+' كما هي':'');
  w.innerHTML='<div class="weak"><svg class="i"><use href="#i-warn"/></svg><span>'+(r.text?'نصُّ هذه الصفحة معيب':'قراءةُ هذه الصفحة ضعيفة')+': '+
    cnt(doubts,'كلمةٌ','كلمتان','كلماتٍ','كلمةً')+' مشكوكٌ فيها من '+AR(all)+done+'. اعتمد على الصورة قبل النقل.</span>'+
    '<button type="button" class="btn3" id="wnext">الكلمة التالية ←</button></div>';
  // الكلمةُ المشكوكُ فيها التالية لم يُحكم عليها، بعد المفتوحة الآن
  $('#wnext').onclick=()=>{const ws=[...document.querySelectorAll('#pv .wd.dq')];if(!ws.length){toast('حكمتَ على كلّ المشكوك فيه في هذه الصفحة');return}
    const cur=$('#pv .wd.on'),all=[...document.querySelectorAll('#pv .wd')],at=cur?all.indexOf(cur):-1;
    const s=ws.find(x=>all.indexOf(x)>at)||ws[0];s.scrollIntoView({block:'center',behavior:'smooth'});openCard(s)};
}
async function showWord(s){
  document.querySelectorAll('#pv .wd.on').forEach(x=>x.classList.remove('on'));s.classList.add('on');
  if(!imgFold&&PV.data&&PV.data.unit=='صفحة'&&!$('#pvimgw img'))await showImg();
  drawImgBoxes(s.dataset.b);
}
// ── بطاقةُ الكلمة: تظهر بضغط كلمة، وتُخفى بضغط مكانٍ فارغ أو زرّ الإغلاق. التصحيحُ يُحفظ منفصلًا (tashih)، ونصُّ الكتاب لا يُمسّ
function wordOf(s){const L=PVW&&PVW[s.dataset.l];if(!L)return null;for(const l of L)for(const w of l)if(w.i==+s.dataset.i)return w;return null}
let CARD=null;
function closeCard(){$('#wcard').style.display='none';$('#wcard').innerHTML='';CARD=null;document.querySelectorAll('#pv .wd.on').forEach(x=>x.classList.remove('on'));drawImgBoxes()}
async function openCard(s){
  const w=wordOf(s);if(!w||!PV.data)return;CARD={s,w,l:s.dataset.l};
  showWord(s);
  const c=$('#wcard'),ocr=PV.data.method=='ocr',SRC=PVW.text?'خطأً في بناء نصّ الملفّ':'خطأً في القراءة الآليّة';
  let why='',sug='';
  if(w.x)why='صحّحتَها من الصورة؛ وقُرئت «'+esc(w.t)+'».';
  else if(w.ok)why='أقررتَها صحيحةً كما قُرئت.';
  else if(w.d&&w.c)why='في قاموس كتبك، لكنّها غريبةٌ '+(w.with?(w.side=='قبل'?'بعد':'قبل')+' «'+esc(w.with)+'»':'بين جارتيها')+'؛ فقد تكون '+SRC+'.';
  else if(w.d)why='ليست في قاموس كتبك؛ فقد تكون '+SRC+'.';
  if(w.a&&!w.x&&!w.ok)sug='<div class="wrow"><span class="muted">اقتراحُ القاموس:</span><button type="button" class="wsug" id="wsug">'+esc(w.a)+'</button>'+
    (w.with?'<span class="muted">ورد «'+esc(w.side=='قبل'?w.with+' '+w.a:w.a+' '+w.with)+'» في كتبك</span>':'')+'</div>';
  const marked=w.d&&!w.x&&!w.ok;
  c.innerHTML='<div class="wtop"><b>«'+esc(w.x||w.t)+'»</b><span class="wwhy">'+why+'</span><button type="button" class="ibtn" id="wclose" title="أغلق" aria-label="أغلق">✕</button></div>'+
    (w.b?'<div class="wrow"><span class="muted">في الصورة:</span><span class="wclip" id="wclip"><span class="muted">…</span></span></div>':
      (PVW.text?'<div class="wrow muted">لا موضعَ لهذه الكلمة في الصورة (نصُّ الملفّ لا يحفظ مواضعَ كلماته): قابِلها بصورة الصفحة بعينك.</div>':''))+
    sug+
    '<div class="wrow wfix"><input type="text" id="wfin" dir="rtl" placeholder="'+(w.a&&!w.x&&!w.ok?'أو اكتب الصحيح كما في الصورة…':'اكتب الصحيح كما في الصورة…')+'" value="'+esc(w.x||'')+'">'+
    '<button type="button" class="btn" id="wsave">اعتمد</button>'+
    (marked?'<button type="button" class="btn3" id="wok">هي صحيحة</button>':'')+
    (w.x||w.ok?'<button type="button" class="btn3" id="wundo">ألغِ '+(w.x?'التصحيح':'الإقرار')+'</button>':'')+'</div>'+
    '<div class="wfoot">الاقتراحُ لا يُطبَّق وحده: قابِله بالصورة ثمّ اعتمده. ونصُّ الكتاب كما قُرئ يبقى محفوظًا، وتصحيحُك يُعلَّم بأنّه منك.</div>';
  c.style.display='block';
  $('#wclose').onclick=closeCard;
  if($('#wsug'))$('#wsug').onclick=()=>{$('#wfin').value=w.a;$('#wfin').focus()};
  $('#wfin').onkeydown=e=>{e.stopPropagation();if(e.key=='Enter'){e.preventDefault();$('#wsave').click()}else if(e.key=='Escape')closeCard()};
  $('#wsave').onclick=()=>{const v=$('#wfin').value.trim();if(!v){toast('اكتب الكلمةَ كما في الصورة');$('#wfin').focus();return}fixWord({kind:'fix',fixed:v})};
  if($('#wok'))$('#wok').onclick=()=>fixWord({kind:'ok'});
  if($('#wundo'))$('#wundo').onclick=()=>fixWord({undo:1});
  c.scrollIntoView({block:'nearest',behavior:'smooth'});
  if(w.b)drawClip(w.b,CARD);
}
// قصاصةُ الكلمة من صورة الصفحة بموضعها المحفوظ (ws في boxes)، تُقصّ في الصفحة نفسها بلا طلبٍ جديد إن كانت الصورة ظاهرة
async function drawClip(box,card){
  let src=($('#pvimgw img')||{}).src;
  if(!src){const r=await api('/api/image',{b:PV.b,n:PV.n,mark:''});if(r.error||CARD!==card)return;src=r.url}
  const im=new Image();im.src=src;await new Promise(res=>{im.onload=res;im.onerror=res});
  if(CARD!==card||!im.naturalWidth)return;
  const [x,y,bw,bh]=box,W=im.naturalWidth,H=im.naturalHeight,pad=bh*H*0.35;
  const sx=Math.max(0,x*W-pad*2),sy=Math.max(0,y*H-pad),sw=Math.min(W-sx,bw*W+pad*4),sh=Math.min(H-sy,bh*H+pad*2);
  const h=54,cv=document.createElement('canvas');cv.height=h*2;cv.width=Math.max(2,Math.round(sw/sh*h*2));
  cv.getContext('2d').drawImage(im,sx,sy,sw,sh,0,0,cv.width,cv.height);
  cv.style.height=h+'px';cv.style.width=Math.round(cv.width/2)+'px';cv.title='الكلمةُ في صورة الصفحة';
  const el=$('#wclip');if(el){el.innerHTML='';el.appendChild(cv)}
}
async function fixWord(o){
  const C=CARD;if(!C)return;const w=C.w;
  const r=await api('/api/fix',null,Object.assign({b:PV.b,n:PV.n,layer:C.l,i:w.i0!=null?w.i0:w.i,orig:w.t},o));
  if(r.error){toast(r.error);return}
  toast(o.undo?'أُلغي':r.kind=='ok'?'أُقرّت كما قُرئت':'حُفظ تصحيحُك');
  const at=+C.s.dataset.i,lay=C.l;closeCard();
  await drawWords(PV.data,true);
  const s=document.querySelector('#pv .wd[data-l="'+lay+'"][data-i="'+at+'"]');if(s){s.classList.add('on');drawImgBoxes(s.dataset.b)}
}
document.addEventListener('click',e=>{if(!CARD||e.target.closest('#wcard,.wd,#wnext,#cmenu,.toast'))return;
  if(e.target.closest('#pvcol,#imgcol'))closeCard()});
function drawImgBoxes(cur){
  const wrap=$('#pvimgw .imgwrap');if(!wrap)return;
  wrap.querySelectorAll('.wbox').forEach(x=>x.remove());
  const add=(b,cls)=>{const [x,y,w,h]=b.split(',').map(Number);const d=document.createElement('div');d.className='wbox '+cls;
    d.style.left=(x*100-0.4)+'%';d.style.top=(y*100-0.4)+'%';d.style.width=(w*100+0.8)+'%';d.style.height=(h*100+0.8)+'%';wrap.appendChild(d);return d};
  document.querySelectorAll('#pv .wd.dq[data-b]').forEach(s=>add(s.dataset.b,'dqb'));
  if(cur){const d=add(cur,'curb');d.scrollIntoView({block:'center',behavior:'smooth'})}
}
async function drawCatch(p){
  const old=$('#pvcatch');if(old)old.remove();
  if(!p.catch)return;
  const d=document.createElement('div');d.id='pvcatch';d.className='catch';d.textContent='التعقيبة: '+p.catch;$('#pvfoot').after(d);
  const r=await api('/api/page',{b:p.book_id,n:p.n+1});
  if(PV.n!=p.n||!Array.isArray(r)||!r.length)return;
  const strip=t=>(t||'').replace(/[\u064B-\u0652\u0670\u0640]/g,'').replace(/[أإآٱ]/g,'ا').replace(/ى/g,'ي').replace(/ة/g,'ه').trim();
  const first=strip((r[0].body||'').split(/\s+/).slice(0,2).join(' ')),c=strip(p.catch);
  d.textContent+=first.startsWith(c.split(' ')[0])?' — توافق أول الصفحة التالية':' — لا توافق أول الصفحة التالية («'+(r[0].body||'').split(/\s+/).slice(0,2).join(' ')+'»): قد يكون ترتيب الصفحات مختلًّا، أو أخطأت القراءة';
}
async function drawAyat(p){
  const w=$('#pvayat');w.innerHTML='';
  const r=await api('/api/ayat',{b:p.book_id,n:p.n});
  if(PV.n!=p.n||PV.b!=p.book_id||r.error||!r.length)return;
  const line=x=>x.verses.map(v=>'<div class="ay"><span class="aytxt">﴿'+esc(v.text)+'﴾</span> <b>'+esc(v.sura)+' '+AR(v.aya)+'</b></div>').join('')+(x.more?'<div class="muted">وغيرها '+AR(x.more)+'</div>':'');
  w.innerHTML='<h3>الآيات والعبارات القرآنية في هذه الصفحة</h3><div class="help">نص الكتاب أعلاه لم يتغيّر. قابل الآية بالمصحف قبل النقل.</div>'+
   r.map((x,i)=>'<div class="ayb"><span class="tag">'+(x.kind!='آية'?'عبارة قرآنية محتملة':x.cited?'آية مطابقة':'اقتباسٌ قرآنيّ في كلام المؤلّف')+'</span>'+(x.layer=='حاشية'?'<span class="tag foot">في الحاشية</span>':'')+
    ' <button class="btn2" data-ay="'+i+'">انسخ</button> <button class="btn2" data-aya="'+i+'">+ المسودة</button>'+line(x)+'<div class="muted" style="font-size:13px">في الكتاب: '+esc(x.words)+'</div></div>').join('');
  w.querySelectorAll('[data-ay]').forEach(b=>b.onclick=()=>{const x=r[+b.dataset.ay],v=x.verses[0];copy('﴿'+v.text+'﴾ ['+v.sura+': '+v.aya+']')});
  w.querySelectorAll('[data-aya]').forEach(b=>b.onclick=()=>{const v=r[+b.dataset.aya].verses[0];addToDraft({kind:'aya',text:v.text,ref:v.sura+': '+AR(v.aya)})});
}
function hlTerms(){ // كلماتُ البحث للتظليل في الصفحة (تقريبيّ: بلا تشكيل)
  if(!S.q||S.mode=='query'||S.mode=='group')return [];
  return S.mode=='phrase'?[S.q]:S.q.split(/\s+/);
}
function hl(t){
  let h=esc(t);
  for(const w of hlTerms()){
    const re=new RegExp(w.replace(/[.*+?^${}()|[\]\\]/g,'').split('').map(c=>{
      const g={'ا':'[اأإآٱ]','ي':'[يى]','ه':'[هة]','ة':'[هة]','أ':'[اأإآٱ]','إ':'[اأإآٱ]','آ':'[اأإآٱ]','ى':'[يى]'}[c]||c;
      return c==' '?'\\s+[\\u064B-\\u0652\\u0670\\u0640]*':g+'[\\u064B-\\u0652\\u0670\\u0640]*'}).join(''),'g');
    h=h.replace(re,m=>'<mark>'+m+'</mark>');
  }
  return h;
}
async function showImg(){
  const w=$('#pvimgw'),b=PV.b,n=PV.n;w.innerHTML='<div class="wait">الصورةُ تُجهَّز…</div>';
  const mark=S.mode=='phrase'&&S.q?S.q:'';
  let r=await api('/api/image',{b,n,mark});
  if(r.error&&mark)r=await api('/api/image',{b,n,mark:''});
  if(PV.b!=b||PV.n!=n)return;
  w.innerHTML=r.error?'<div class="wait err">'+esc(r.error)+'</div>':'<div class="imgwrap"><img src="'+r.url+'" alt="صورة الصفحة"></div>';
  const im=w.querySelector('img');if(im)await new Promise(res=>{if(im.complete)res();else{im.onload=res;im.onerror=res}});
  drawImgBoxes((document.querySelector('#pv .wd.on')||{}).dataset?.b);
}
const step=()=>isTwo()?2:1;
$('#pvprev').onclick=()=>PV.n>1&&openPage(PV.b,Math.max(1,PV.n-step()),true);
$('#pvnext').onclick=()=>(!PV.total||PV.n<PV.total)&&openPage(PV.b,PV.total?Math.min(PV.total,PV.n+step()):PV.n+step(),true);
const goPage=()=>{const n=parseInt($('#pvgo').value);if(n>=1&&(!PV.total||n<=PV.total))openPage(PV.b,n,true);else toast('رقمٌ غير صحيح')};
$('#pvgo').addEventListener('keydown',e=>{if(e.key=='Enter'){e.preventDefault();goPage()}e.stopPropagation()});
document.addEventListener('keydown',e=>{if(!PV.data||!$('#p-search').classList.contains('on')||e.target.closest('input,textarea,select,[contenteditable]'))return;
  if(e.key=='ArrowLeft')$('#pvnext').click();else if(e.key=='ArrowRight')$('#pvprev').click()});
// قائمةُ الزرّ الأيمن (نافذةُ البرنامج لا تُظهر قائمةَ المتصفّح): نسخ، ونسخٌ مع العزو في القارئ، ولصق، وتحديدُ الكلّ
(function(){
  const m=$('#cmenu');let sel='',fld=null;
  const hide=()=>{m.style.display='none'};
  const item=(t,f)=>{const b=document.createElement('button');b.type='button';b.textContent=t;
    b.onmousedown=e=>e.preventDefault();b.onclick=()=>{hide();f()};m.appendChild(b)};
  document.addEventListener('contextmenu',e=>{
    sel=String(getSelection()).trim();fld=e.target.closest('input,textarea');
    if(fld&&fld.selectionEnd>fld.selectionStart)sel=fld.value.slice(fld.selectionStart,fld.selectionEnd);
    m.innerHTML='';
    if(sel)item('نسخ',()=>copy(sel));
    if(sel&&!fld&&pvSel()){item('انسخ مع العزو',()=>$('#pvcopy').click());item('أضف إلى المسودة',()=>$('#pvadd').click())}
    if(fld&&!fld.readOnly){
      if(sel)item('قصّ',()=>{copy(sel);fld.setRangeText('','select');fld.dispatchEvent(new Event('input'))});
      item('لصق',async()=>{try{const t=await navigator.clipboard.readText();fld.focus();fld.setRangeText(t,fld.selectionStart,fld.selectionEnd,'end');fld.dispatchEvent(new Event('input'))}catch(x){toast('للّصق: اضغط Ctrl+V')}});
    }
    item('تحديد الكلّ',()=>{if(fld){fld.focus();fld.select()}else{const r=document.createRange();r.selectNodeContents(e.target.closest('.panel,#pv')||document.body);getSelection().removeAllRanges();getSelection().addRange(r)}});
    e.preventDefault();m.style.display='block';
    const w=m.offsetWidth,h=m.offsetHeight;
    m.style.left=Math.max(4,Math.min(e.clientX-w,innerWidth-w-4))+'px';m.style.top=Math.max(4,Math.min(e.clientY,innerHeight-h-4))+'px';
  });
  ['click','scroll','blur','resize'].forEach(t=>addEventListener(t,hide,true));
  document.addEventListener('keydown',e=>{if(e.key=='Escape')hide()});
})();
(function(){   // زرُّ المظهر: تلقائيّ ← نهاريّ ← ليليّ، ويُحفظ الاختيار
  const b=$('#thm'),names={auto:'تلقائي',light:'نهاري',dark:'ليلي'},next={auto:'light',light:'dark',dark:'auto'};
  let t='auto';try{t=localStorage.getItem('bughya-theme')||'auto'}catch(e){}
  const set=v=>{t=v;if(v=='auto')delete document.documentElement.dataset.theme;else document.documentElement.dataset.theme=v;
    b.textContent=names[v];try{localStorage.setItem('bughya-theme',v)}catch(e){}};
  set(names[t]?t:'auto');b.onclick=()=>set(next[t]);
})();
// المحدَّدُ إن وُجد، وإلّا متنُ الصفحة كلُّه (وحاشيتُها نقلٌ مستقلٌّ بتحديدها) — كما يُعرض، أي بتصحيحات المستخدم.
// ومعه: الكلماتُ المصحَّحة فيه (لتقابله البوّابة بما قُرئ)، وهل حُكم على كلّ مشكوكٍ فيه (فيُعدّ مقابَلًا بالصورة)
function pvQuote(){const p=PV.data;if(!p)return null;const sel=pvSel(),g=getSelection();
  const foot=!!sel&&!!p.foot&&$('#pvfoot').contains(g.anchorNode);
  const words=[...document.querySelectorAll(foot?'#pvfoot .wd':'#pvbody .wd')].filter(s=>!sel||g.containsNode(s,true));
  const text=sel||($('#pvbody').querySelector('.wd')?$('#pvbody').innerText:String(p.body||'')).replace(/\s+/g,' ').trim();
  if(!text)return null;
  const fixes=words.filter(s=>s.classList.contains('fx')).map(s=>{const w=wordOf(s);return w&&{o:w.t,x:w.x}}).filter(Boolean);
  const left=words.filter(s=>s.classList.contains('dq')).length,done=words.filter(s=>s.classList.contains('fx')||s.classList.contains('okw')).length;
  return {text,foot,fixes,checked:!!done&&!left}}
['pvcopy','pvadd'].forEach(id=>$('#'+id).onmousedown=e=>e.preventDefault());   // لا يُفقِد الضغطُ التحديد
$('#pvcopy').onclick=()=>{
  const p=PV.data,q=pvQuote();if(!q){toast('لا نصَّ في هذه الصفحة');return}
  copy('«'+q.text+'» — '+p.cite+'، رقم الكتاب '+AR(p.book_id)+(q.foot?'، '+(p.footName||'الحاشية'):'')+
    (p.method=='ocr'?(q.checked?' (قراءةٌ آليّة، قوبلت كلماتُها المشكوكُ فيها بالصورة'+(q.fixes.length?' وصُحّح منها '+AR(q.fixes.length):'')+')':' (قراءةٌ آليّة لم تُقابَل بالصورة)'):
     q.fixes.length?' (صُحّح منه '+AR(q.fixes.length)+' من صورة الصفحة)':''));
};
$('#pvadd').onclick=()=>{
  const p=PV.data,q=pvQuote();if(!q){toast('لا نصَّ في هذه الصفحة');return}
  addToDraft({kind:'quote',text:q.text,b:p.book_id,n:p.n,cite:p.cite,vol:p.vol,printed:p.printed,unit:p.unit,layer:q.foot?'حاشية':'متن',method:p.method,
    fixes:q.fixes.length?q.fixes:undefined,imgok:q.checked||undefined});
};
$('#pvback').onclick=()=>show(READ||FROM&&FROM.p||'books');
$('#pvsearch2').onclick=()=>$('#pvsearch').click();
$('#pvsearch').onclick=()=>{if(READ)leaveRead();S.books=new Set([PV.b]);setTab('res');$('#q').focus();
  if(S.q){S.offset=0;S.results=[];run(false);drawFacet()}else toast('اكتب ما تبحث عنه؛ وسيُحصر في هذا الكتاب')};

// ── المسوّدة: صفحةٌ متّصلة يكتب فيها الباحث، والنقولُ فيها قطعٌ مقفلة بعزوها (تُقابَل بصفحاتها)، وحواشيها تُرقَّم وحدها
let DR=null,DRT=null,DRANGE=null,DCLIP=null,DQ=null,DUNDO=null;
const ED=$('#ded'),uid=()=>Math.random().toString(36).slice(2,10);
try{document.execCommand('defaultParagraphSeparator',false,'p')}catch(e){}
async function loadDrafts(){if(!DR){try{const r=await api('/api/drafts');if(!r.error){DR=r;dRender()}}catch(e){}}return DR}
function curDraft(){return DR&&DR.drafts.find(d=>d.id==DR.current)}
function itemOf(id){const d=curDraft();return d&&d.items.find(x=>x.id==id)}
function saveDrafts(now){clearTimeout(DRT);
  const go=async()=>{const d=curDraft();if(d&&ED.dataset.d==d.id)d.body=dSer();const r=await api('/api/drafts',null,DR);if(r.error)toast(r.error)};
  if(now)return go();DRT=setTimeout(go,600)}
async function checkItem(it){
  const r=await api('/api/draft/check',null,{item:it});
  if(r.error){it.verdict='';it.vnote=r.error;return}
  it.verdict=r.verdict;
  it.vnote=r.verdict=='غيرُ مطابق'?(r.closest?'أقربُ ما في الصفحة: «'+r.closest+'»':''):(r.vnote||'').replace(/ ?\(sura\.py[^)]*\)/,'');
}
function stClass(it){if(it.kind=='aya')return 'aya';if(it.verdict=='غيرُ مطابق')return 'st-r';
  if((it.method=='ocr'&&!it.imgok)||(it.verdict||'').startsWith('يمتدّ'))return 'st-y';return 'st-ok'}
function qHTML(it){return '<span class="qt '+stClass(it)+'" contenteditable="false" data-id="'+esc(it.id)+'">'+
  (it.kind=='aya'?'﴿'+esc(it.text)+'﴾ ['+esc(it.ref||'')+']':'«'+esc(it.text)+'»<sup></sup>')+'</span>'}
function fnText(it){const t=(String(it.cite||'').match(/^«[^»]*»/)||[it.cite||''])[0],u=it.unit||'صفحة';let loc;
  if(u=='صفحة'&&it.printed)loc=it.vol?'('+AR(it.vol)+'/ '+AR(it.printed)+')':'(ص'+AR(it.printed)+')';
  else if(u=='صفحة')loc='('+(it.vol?'ج'+AR(it.vol)+'، ':'')+'صفحة الملف '+AR(it.n)+')';else loc='('+u+' '+AR(it.n)+')';
  return t+' '+loc+(it.layer=='حاشية'?'، في الحاشية':'')+'.'}
// الصفحة ← فقرات: [{t:'p'|'h', c:[نصّ, {q:رقم النقل}…]}]
function dSer(root){root=root||ED;
  const out=[];
  const push=(t,c)=>{const m=[];c.forEach(r=>{if(typeof r=='string'){r=r.replace(/[​﻿]/g,'').replace(/ /g,' ');
    if(typeof m[m.length-1]=='string')m[m.length-1]+=r;else m.push(r)}else m.push(r)});out.push({t,c:m.filter(r=>r!=='')})};
  const walk=(node,acc)=>{for(const ch of node.childNodes){
    if(ch.nodeType==3)acc.cur.push(ch.textContent);
    else if(ch.nodeType==1){
      if(ch.classList.contains('qt')&&ch.dataset.id)acc.cur.push({q:ch.dataset.id});
      else if(ch.tagName=='BR'){acc.lines.push(acc.cur);acc.cur=[]}
      else if(/^(P|DIV|H[1-6]|LI|BLOCKQUOTE)$/.test(ch.tagName)){acc.lines.push(acc.cur);acc.cur=[];walk(ch,acc);acc.lines.push(acc.cur);acc.cur=[]}
      else walk(ch,acc)}}};
  let inl=null;   // نصٌّ أو نقلٌ في أعلى الصفحة خارج الفقرات: يُجمع فقرةً واحدة
  const flush=()=>{if(inl){const s=inl.lines.concat([inl.cur]).filter(x=>x.length);(s.length?s:[[]]).forEach(x=>push('p',x));inl=null}};
  for(const el of root.childNodes){
    const block=el.nodeType==1&&/^(P|DIV|H[1-6]|LI|BLOCKQUOTE|UL|OL)$/.test(el.tagName);
    if(!block){if(el.nodeType==3&&!el.textContent.trim()&&!inl)continue;inl=inl||{lines:[],cur:[]};
      if(el.nodeType==3)inl.cur.push(el.textContent);else if(el.nodeType==1){if(el.classList.contains('qt'))inl.cur.push({q:el.dataset.id});else if(el.tagName=='BR'){inl.lines.push(inl.cur);inl.cur=[]}else walk(el,inl)}
      continue}
    flush();
    const t=/^H[1-6]$/.test(el.tagName)?'h':'p',acc={lines:[],cur:[]};walk(el,acc);acc.lines.push(acc.cur);
    let segs=acc.lines.filter(s=>s.length);if(!segs.length)segs=[[]];segs.forEach(s=>push(t,s));
  }
  flush();return out}
function dRender(){
  const d=curDraft();if(!d)return;ED.dataset.d=d.id;
  ED.innerHTML=(d.body||[]).map(p=>{const tag=p.t=='h'?'h2':'p';
    const inner=(p.c||[]).map(r=>typeof r=='string'?esc(r):(itemOf(r.q)?qHTML(itemOf(r.q))+'':'')).join('');
    return '<'+tag+'>'+(inner||'<br>')+'</'+tag+'>'}).join('')||'<p><br></p>';
  DRANGE=null;dSel();dNum()}
function dSel(){$('#dsel').innerHTML=DR.drafts.map(d=>'<option value="'+esc(d.id)+'"'+(d.id==DR.current?' selected':'')+'>'+esc(d.name)+'</option>').join('')}
function dNum(){
  let n=0;const notes=[];
  ED.querySelectorAll('.qt').forEach(s=>{const it=itemOf(s.dataset.id);if(!it||it.kind=='aya')return;n++;
    const sp=s.querySelector('sup');if(sp)sp.textContent='('+AR(n)+')';notes.push([s.dataset.id,fnText(it)])});
  $('#dfn').innerHTML=notes.map((x,i)=>'<div data-fq="'+esc(x[0])+'">('+AR(i+1)+') '+esc(x[1])+'</div>').join('');
  $('#dfn').querySelectorAll('[data-fq]').forEach(x=>x.onclick=()=>{const s=ED.querySelector('.qt[data-id="'+x.dataset.fq+'"]');if(s){s.scrollIntoView({block:'center',behavior:'smooth'});qtOpen(s)}});
  const c=$('#dcount');c.textContent=AR(n);c.style.display=n?'':'none';
  $('#dhint').style.display=(!ED.textContent.trim()&&!ED.querySelector('.qt'))?'block':'none';
}
// موضعُ المؤشّر في الصفحة يُحفظ، فيدخل النقلُ فيه وإن كنتَ في البحث
document.addEventListener('selectionchange',()=>{const s=getSelection();if(s.rangeCount&&ED.contains(s.anchorNode)&&ED.contains(s.focusNode))DRANGE=s.getRangeAt(0).cloneRange()});
function dInsert(it){
  const tmp=document.createElement('span');tmp.innerHTML=qHTML(it);const node=tmp.firstChild,sp=document.createTextNode(' ');
  let r=DRANGE&&ED.contains(DRANGE.startContainer)?DRANGE:null;
  if(r){const q=(r.startContainer.nodeType==1?r.startContainer:r.startContainer.parentNode).closest('.qt');
    if(q){r=document.createRange();r.setStartAfter(q)}
    r.collapse(false);
    if(r.startContainer==ED){const p=document.createElement('p');ED.insertBefore(p,ED.childNodes[r.startOffset]||null);r=document.createRange();r.setStart(p,0)}
    const sc=r.startContainer,so=r.startOffset,glued=sc.nodeType==3&&so>0&&!/\s/.test(sc.textContent[so-1]);
    r.insertNode(sp);r.insertNode(node);if(glued)r.insertNode(document.createTextNode(' '));
    const nr=document.createRange();nr.setStartAfter(sp);nr.collapse(true);DRANGE=nr;dNum();return 'في موضع المؤشّر'}
  const last=ED.lastElementChild;
  if(last&&last.tagName=='P'&&!last.textContent.trim()&&!last.querySelector('.qt')){last.innerHTML='';last.append(node,sp)}
  else{const p=document.createElement('p');p.append(node,sp);ED.appendChild(p)}
  const nr=document.createRange();nr.setStartAfter(sp);nr.collapse(true);DRANGE=nr;dNum();return 'في آخر المسودة'}
async function addToDraft(it){
  await loadDrafts();if(!DR){toast('تعذّر فتحُ المسودة');return}
  it.id=uid();
  if(it.kind=='quote'){if(it.vol!=null)it.vol=String(it.vol);if(it.printed!=null)it.printed=String(it.printed);await checkItem(it)}
  const d=curDraft();if(ED.dataset.d!=d.id)dRender();
  d.items.push(it);const where=dInsert(it);await saveDrafts(true);
  toast('أُضيف '+where+' في «'+d.name+'»'+(it.verdict=='غيرُ مطابق'?' — ولا يطابق الصفحة':''));
}
ED.addEventListener('input',()=>{dNum();saveDrafts()});
ED.addEventListener('drop',e=>e.preventDefault());ED.addEventListener('dragstart',e=>e.preventDefault());
// النسخُ داخل المسودة يحفظ النقولَ بعزوها، فيُنقل النقلُ بالقصّ واللصق؛ وما جاء من خارجها يُلصق نصًّا مجرّدًا
function runsHTML(c){return c.map(r=>typeof r=='string'?esc(r):(itemOf(r.q)?qHTML(itemOf(r.q)):'')).join('')}
function clipOf(s){const box=document.createElement('div');box.appendChild(s.getRangeAt(0).cloneContents());
  return {text:String(s),html:dSer(box).map(p=>runsHTML(p.c)).join('<br>')}}
ED.addEventListener('copy',()=>{const s=getSelection();if(s.rangeCount)DCLIP=clipOf(s)});
ED.addEventListener('cut',e=>{const s=getSelection();if(!s.rangeCount)return;DCLIP=clipOf(s);
  e.preventDefault();e.clipboardData.setData('text/plain',DCLIP.text);document.execCommand('delete');dNum();saveDrafts()});
ED.addEventListener('paste',e=>{e.preventDefault();const t=e.clipboardData.getData('text/plain');
  if(DCLIP&&t==DCLIP.text)document.execCommand('insertHTML',false,DCLIP.html);else document.execCommand('insertText',false,t);dNum()});
// النقرُ على نقل: عزوُه وحكمُه وأفعالُه
function qtClose(){$('#dqt').style.display='none';ED.querySelectorAll('.qt.sel').forEach(x=>x.classList.remove('sel'));DQ=null}
function qtOpen(s){
  const it=itemOf(s.dataset.id);if(!it)return;qtClose();DQ=s;s.classList.add('sel');const b=$('#dqt');
  let v='';
  if(it.kind=='aya')v='<div class="v">آية: ['+esc(it.ref||'')+']</div>';
  else{v='<div class="c">'+citeHTML(it.cite)+' <span class="bid nw">رقم الكتاب '+AR(it.b)+'</span></div><div class="v">'+
    (it.layer=='حاشية'?'<span class="tag foot">الحاشية</span>':'')+(it.method=='ocr'?'<span class="tag ocr">قراءةٌ آليّة</span>':'')+(it.fixes&&it.fixes.length?'<span class="tag fixt" title="'+esc(it.fixes.map(f=>'«'+f.x+'» قُرئت «'+f.o+'»').join('، '))+'">صحّحتَ فيه '+AR(it.fixes.length)+' من الصورة</span>':'')+
    (it.verdict=='غيرُ مطابق'?'<span class="tag bad">لا يطابق نصَّ الصفحة</span>':it.verdict?'<span class="tag ok">'+esc(it.verdict)+'</span>':'')+
    (it.method=='ocr'&&!it.imgok?'<span class="tag warn">لم يُقابَل بالصورة</span>':'')+'</div>'+
    (it.vnote?'<div class="muted" style="font-size:13px">'+esc(it.vnote)+'</div>':'')+
    (it.method=='ocr'?'<label style="display:block;cursor:pointer;margin-top:4px"><input type="checkbox" id="dqimg"'+(it.imgok?' checked':'')+'> قابلتُه بصورة الصفحة، وصحّحتُه منها</label>':'')}
  b.innerHTML=v+'<div class="acts">'+(it.kind=='quote'?'<button class="btn2" id="dqopen">افتح الصفحة'+(it.method=='ocr'?' والصورة':'')+'</button><button class="btn2" id="dqedit">عدّل النصّ</button>':'')+
    '<button class="btn2" id="dqdel">احذفه</button><button class="btn2" id="dqx">إغلاق</button></div>';
  b.style.display='block';const R=s.getBoundingClientRect(),z=parseFloat(getComputedStyle(document.documentElement).zoom)||1;
  const w=b.offsetWidth,h=b.offsetHeight,W=innerWidth/z,H=innerHeight/z;
  let top=R.bottom/z+6;if(top+h>H-8)top=Math.max(8,R.top/z-h-6);
  b.style.top=top+'px';b.style.left=Math.max(8,Math.min(R.right/z-w,W-w-8))+'px';
  $('#dqx').onclick=qtClose;
  if($('#dqopen'))$('#dqopen').onclick=()=>{qtClose();readBook(it.b,it.n,'draft')};
  if($('#dqedit'))$('#dqedit').onclick=()=>{$('#dqet').value=it.text;$('#dqe').classList.add('on');$('#dqet').focus()};
  if($('#dqimg'))$('#dqimg').onchange=async e=>{it.imgok=e.target.checked;await checkItem(it);dRefresh(it);saveDrafts();qtOpen(ED.querySelector('.qt[data-id="'+it.id+'"]'))};
  $('#dqdel').onclick=()=>{const nx=s.nextSibling;DUNDO={node:s,parent:s.parentNode,next:nx};
    if(nx&&nx.nodeType==3&&nx.textContent.startsWith(' '))nx.textContent=nx.textContent.slice(1);
    s.remove();qtClose();dNum();saveDrafts();
    const u=$('#dundo');u.innerHTML='حُذف النقل. <button class="btn2" id="dundob">تراجع</button>';u.style.display='block';
    $('#dundob').onclick=()=>{if(DUNDO&&ED.contains(DUNDO.parent)){DUNDO.parent.insertBefore(DUNDO.node,DUNDO.next&&DUNDO.next.parentNode==DUNDO.parent?DUNDO.next:null);DUNDO.node.after(document.createTextNode(' '));dNum();saveDrafts()}u.style.display='none'}};
}
function dRefresh(it){const s=ED.querySelector('.qt[data-id="'+it.id+'"]');if(s){const t=document.createElement('span');t.innerHTML=qHTML(it);s.replaceWith(t.firstChild)}dNum()}
ED.addEventListener('click',e=>{const s=e.target.closest('.qt');if(s){e.preventDefault();qtOpen(s)}else qtClose()});
document.addEventListener('mousedown',e=>{if($('#dqt').style.display=='block'&&!$('#dqt').contains(e.target)&&!e.target.closest('.qt'))qtClose();
  if(!e.target.closest('.dmw'))$('#dmenu').classList.remove('on')},true);
document.addEventListener('keydown',e=>{if(e.key=='Escape'){qtClose();$('#dqe').classList.remove('on')}});
$('#dqex').onclick=()=>$('#dqe').classList.remove('on');
$('#dqeok').onclick=async()=>{const s=DQ,it=s&&itemOf(s.dataset.id);const t=$('#dqet').value.replace(/\s+/g,' ').trim();
  if(!it){$('#dqe').classList.remove('on');return}if(!t){toast('النقلُ فارغ');return}
  it.text=t;$('#dqeok').disabled=true;await checkItem(it);$('#dqeok').disabled=false;$('#dqe').classList.remove('on');
  dRefresh(it);saveDrafts();qtClose();toast(it.verdict=='غيرُ مطابق'?'حُفظ، ولا يطابق نصَّ الصفحة':'حُفظ: '+it.verdict)};
// العنوان والنصّ
const keepSel=b=>b.addEventListener('mousedown',e=>e.preventDefault());
[$('#dfh'),$('#dfp')].forEach(keepSel);
$('#dfh').onclick=()=>{if(!ED.contains(getSelection().anchorNode)){toast('ضع المؤشّر في الفقرة أوّلًا');return}document.execCommand('formatBlock',false,'h2');dNum();saveDrafts()};
$('#dfp').onclick=()=>{if(!ED.contains(getSelection().anchorNode)){toast('ضع المؤشّر في الفقرة أوّلًا');return}document.execCommand('formatBlock',false,'p');dNum();saveDrafts()};
// المسوّدات
$('#dmore').onclick=()=>$('#dmenu').classList.toggle('on');
$('#dsel').onchange=async()=>{await saveDrafts(true);DR.current=$('#dsel').value;dRender();saveDrafts(true)};
let DNAME=null;
const nameBox=(mode,val)=>{$('#dmenu').classList.remove('on');DNAME=mode;$('#dnamei').value=val||'';$('#dnamebox').style.display='flex';$('#dnamei').focus()};
$('#dnew').onclick=()=>nameBox('new','');
$('#dren').onclick=()=>nameBox('ren',curDraft().name);
$('#dnamex').onclick=()=>{$('#dnamebox').style.display='none'};
$('#dnamei').addEventListener('keydown',e=>{if(e.key=='Enter')$('#dnameok').click();if(e.key=='Escape')$('#dnamex').click()});
$('#dnameok').onclick=async()=>{const v=$('#dnamei').value.trim();if(!v){toast('اكتب اسمًا');return}
  if(DNAME=='new'){await saveDrafts(true);const d={id:uid(),name:v,items:[],body:[]};DR.drafts.push(d);DR.current=d.id;dRender()}else{curDraft().name=v;dSel()}
  $('#dnamebox').style.display='none';saveDrafts(true)};
$('#ddel').onclick=()=>{$('#dmenu').classList.remove('on');const d=curDraft(),q=$('#ddelq');
  q.innerHTML='تُحذف المسودة «'+esc(d.name)+'» بكلامك ونقولها، ولا تُستعاد. <button class="btn" id="ddely">نعم، احذفها</button> <button class="btn2" id="ddeln">إلغاء</button>';q.style.display='block';
  $('#ddeln').onclick=()=>q.style.display='none';
  $('#ddely').onclick=()=>{DR.drafts=DR.drafts.filter(x=>x.id!=d.id);if(!DR.drafts.length)DR.drafts.push({id:uid(),name:'مسوّدتي',items:[],body:[]});
    DR.current=DR.drafts[0].id;ED.dataset.d='';q.style.display='none';dRender();saveDrafts(true)}};
// الإخراج: وورد (والحواشي في أسفل الصفحات)، وPDF والطباعة (والحواشي في آخرها)
function dWarn(){const ids=[...ED.querySelectorAll('.qt')].map(s=>itemOf(s.dataset.id)).filter(Boolean);
  const bad=ids.filter(x=>x.verdict=='غيرُ مطابق').length,ocr=ids.filter(x=>x.method=='ocr'&&!x.imgok).length;
  return (bad?AR(bad)+' نقلًا لا يطابق صفحته':'')+(bad&&ocr?'، و':'')+(ocr?AR(ocr)+' نقلًا لم يُقابَل بالصورة':'')}
const dEmpty=()=>!ED.textContent.trim()&&!ED.querySelector('.qt');
async function dExport(kind){await saveDrafts(true);const d=curDraft();if(dEmpty()){toast('المسودة فارغة');return}
  toast(kind=='pdf'?'يُجهَّز PDF…':'ملفُّ وورد يُجهَّز…');
  const r=await api('/api/draft/'+kind,null,kind=='pdf'?{id:d.id,html:dHTML(d)}:{id:d.id});
  if(r.error){toast(r.error);return}
  if(r.fallback){toast('تعذّر صنعُ PDF مباشرة؛ فاختر في نافذة الطباعة «Microsoft Print to PDF»');setTimeout(dPrint,1500);return}
  const w=dWarn();toast('حُفظ في التنزيلات: '+r.name+(w?' — وفيه '+w+'، معلَّمٌ في الملفّ':''))}
$('#ddocx').onclick=()=>dExport('docx');
$('#dpdf').onclick=()=>dExport('pdf');
function dHTML(d){
  const body=dSer();while(body.length&&!body[body.length-1].c.some(r=>typeof r!='string'||r.trim()))body.pop();
  let n=0;const notes=[];
  const h='<h1>'+esc(d.name)+'</h1>'+body.map(p=>{const tag=p.t=='h'?'h2':'p';
    return '<'+tag+'>'+(p.c.map(r=>{if(typeof r=='string')return esc(r);const it=itemOf(r.q);if(!it)return '';
      if(it.kind=='aya')return '﴿'+esc(it.text)+'﴾ ['+esc(it.ref||'')+']';
      n++;notes.push(fnText(it));
      return '«'+esc(it.text)+'»<sup>('+AR(n)+')</sup>'+(it.verdict=='غيرُ مطابق'?' <span class="fr">[لا يطابق نصَّ الصفحة]</span>':'')+(it.method=='ocr'&&!it.imgok?' <span class="fy">[لم يُقابَل بالصورة]</span>':'')}).join('')||'&nbsp;')+'</'+tag+'>'}).join('')+
    (notes.length?'<div class="fns">'+notes.map((t,i)=>'<div>('+AR(i+1)+') '+esc(t)+'</div>').join('')+'</div>':'');
  return '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>'+esc(d.name)+'</title><style>@page{size:A4;margin:2.2cm}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}body{font:17pt/1.8 "Traditional Arabic","Arabic Typesetting",serif;color:#000;text-align:justify;white-space:pre-wrap}h1{text-align:center;font-size:22pt;white-space:normal}h2{font-size:18pt;color:#0b5240;margin:14pt 0 4pt}p{margin:0 0 6pt}sup{font-size:10pt}.fr{background:#a8201a;color:#fff;font-size:12pt;padding:0 4px}.fy{background:#ffe680;font-size:12pt;padding:0 4px}.fns{border-top:1px solid #777;margin-top:24pt;padding-top:8pt;font-size:13pt;line-height:1.6;white-space:normal}</style></head><body>'+h+'</body></html>'}
function dPrint(){const d=curDraft();if(dEmpty()){toast('المسودة فارغة');return}
  const doc=dHTML(d),f=$('#dpf');f.onload=()=>{f.onload=null;try{f.contentWindow.focus();f.contentWindow.print()}catch(e){toast('تعذّرت الطباعة: '+e)}};f.srcdoc=doc}
$('#dprint').onclick=dPrint;
loadDrafts();

// ── ألفاظٌ مجاورة
$('#jf').onsubmit=async e=>{e.preventDefault();const q=$('#jq').value.trim();if(!q)return;
  const w=$('#jres');w.innerHTML='<div class="wait">يحسب…</div>';
  const r=await api('/api/jiwar',{q});
  if(r.error){w.innerHTML='<div class="wait err">'+esc(r.error)+'</div>';return}
  if(!r.pages){w.innerHTML='<div class="wait">لم أجد «'+esc(q)+'» في كتبك المقروءة.</div>';return}
  const tab=(arr,before)=>'<table><thead><tr><th>العبارة</th><th>مرّات</th><th>كتب</th><th></th></tr></thead><tbody>'+arr.map(x=>{
    const ph=before?x.words+' '+q:q+' '+x.words;
    return '<tr><td><span class="lnk" data-s="'+esc(ph)+'">'+(before?'<b>'+esc(x.words)+'</b> '+esc(q):esc(q)+' <b>'+esc(x.words)+'</b>')+'</span></td><td class="n">'+AR(x.count)+'</td><td>'+AR(x.books)+'</td><td><button class="btn2" data-g="'+esc(ph)+'" title="أضف إلى مجموعة">+</button></td></tr>'}).join('')+'</tbody></table>';
  w.innerHTML='<div class="summary">«'+esc(q)+'» في '+AR(r.pages)+' صفحة. والكلماتُ هنا مطبَّعة (بلا همزات ولا تاء مربوطة).</div><div class="cols"><div class="box2"><b>ما يسبقه</b>'+tab(r.before||[],true)+'</div><div class="box2"><b>ما يليه</b>'+tab(r.after||[],false)+'</div></div>';
  w.querySelectorAll('[data-s]').forEach(a=>a.onclick=()=>{show('search');$('#q').value=a.dataset.s;$('#mode').value='phrase';$('#mode').onchange();newSearch(a.dataset.s,'phrase')});
  w.querySelectorAll('[data-g]').forEach(a=>a.onclick=()=>{show('groups');const t=$('#gterms');t.value=(t.value.trim()?t.value.trim()+'\n':'')+a.dataset.g;if(!$('#gname').value)$('#gname').value=q;toast('أُضيف؛ احفظ المجموعة')});
};

// ── مجموعاتي
let GROUPS=[];
async function loadGroups(){GROUPS=await api('/api/groups');drawGroups()}
function drawGroups(){
  const w=$('#glist');
  if(!GROUPS.length){w.innerHTML='<div class="muted">لا مجموعاتٍ بعد.</div>';return}
  w.innerHTML=GROUPS.map((g,i)=>'<div class="box2"><b>'+esc(g.name)+'</b> <span class="muted">('+AR(g.terms.length)+' '+(g.terms.length>10?'لفظًا':g.terms.length>2?'ألفاظ':'لفظ')+')</span><div>'+g.terms.map(esc).join(' · ')+'</div>'+
    '<div class="acts"><button class="btn" data-run="'+i+'">ابحث بها</button><button class="btn2" data-edit="'+i+'">عدّل</button><button class="btn2" data-del="'+i+'">احذف</button></div></div>').join('');
  w.querySelectorAll('[data-run]').forEach(b=>b.onclick=()=>{const g=GROUPS[+b.dataset.run];show('search');$('#q').value='مجموعة: '+g.name;$('#mhelp').textContent=HELP.group+' ('+g.terms.join(' · ')+')';newSearch(g.terms.join('\n'),'group')});
  w.querySelectorAll('[data-edit]').forEach(b=>b.onclick=()=>{const g=GROUPS[+b.dataset.edit];$('#gname').value=g.name;$('#gterms').value=g.terms.join('\n');scrollTo(0,0)});
  w.querySelectorAll('[data-del]').forEach(b=>b.onclick=async()=>{const g=GROUPS[+b.dataset.del];if(!confirm('أحذف مجموعة «'+g.name+'»؟'))return;
    GROUPS.splice(+b.dataset.del,1);GROUPS=await api('/api/groups',null,{groups:GROUPS});drawGroups()});
}
$('#gsave').onclick=async()=>{const name=$('#gname').value.trim(),terms=$('#gterms').value.split('\n').map(s=>s.trim()).filter(Boolean);
  if(!name||!terms.length){toast('اكتب اسمًا ولفظًا واحدًا على الأقلّ');return}
  GROUPS=GROUPS.filter(g=>g.name!=name);GROUPS.push({name,terms});
  const r=await api('/api/groups',null,{groups:GROUPS});if(r.error){toast(r.error);return}GROUPS=r;drawGroups();toast('حُفظت ✓')};
$('#gclear').onclick=()=>{$('#gname').value='';$('#gterms').value='';$('#gm').innerHTML=''};
$('#gmeasure').onclick=async()=>{const t=$('#gterms').value.trim();if(!t)return;$('#gm').innerHTML='<div class="wait">يقيس…</div>';
  const r=await api('/api/measure',{q:t});
  if(r.error){$('#gm').innerHTML='<div class="err">'+esc(r.error)+'</div>';return}
  const rows=r.terms||r.results||r;
  $('#gm').innerHTML='<table><thead><tr><th>اللفظ</th><th>صفحات</th><th>كتب</th><th>مواضع</th><th>زيادةُ التسامح بالنقاط</th></tr></thead><tbody>'+
   (Array.isArray(rows)?rows:[]).map(x=>'<tr><td>'+esc(x.term)+'</td><td class="n">'+AR(x.pages)+'</td><td>'+AR(x.books)+'</td><td>'+(x.occurrences>=0?AR(x.occurrences):'كثيرة')+'</td><td>'+(x.rasm_extra?'+'+AR(x.rasm_extra):'—')+'</td></tr>').join('')+'</tbody></table>';
};

// ── الكتب
let BOOKS=null,BKAT=null;
const STATE={done:'قُرئ',reading:'يُقرأ',pending:'ينتظر',error:'تعذّر',unsupported:'لا يُقرأ',empty:'لا نصّ',missing:'مفقود',duplicate:'مكرَّر'};
// الرفُّ المعروضُ يبقى عند الرجوع إليه، ولا يُعاد رسمُه إلّا إن تغيّر في المكتبة شيء
async function loadBooks(){const old=Array.isArray(BOOKS)&&BOOKS.length?BOOKS:null;
  if(old){BKM='';drawBooks();toPlace(BKAT);BKAT=null}else $('#btab').innerHTML='<div class="wait">الكتبُ تُحمَّل…</div>';
  const r=await api('/api/books');
  if(r.error){if(!old){$('#btab').innerHTML='<div class="err">'+esc(r.error)+'</div>';BOOKS=null}return}
  if(old&&JSON.stringify(old)==JSON.stringify(r))return;
  BOOKS=r;BKM='';if(!old){drawBooks();toPlace(BKAT);BKAT=null}
  else if($('#p-books').classList.contains('on')){const y=scrollY;drawBooks();scrollTo(0,y)}}
// موضعُ القارئ من الرفّ: يُحفظ عند الخروج منه ويُعاد إليه عند الرجوع، ويُعلَّم الكتابُ الذي كان فيه لحظةً (BKAT)، ومثلُه موضعُ المجموعة (GAT)
let GAT=null;
function place(v){return {k:v.dataset.k,top:v.getBoundingClientRect().top,y:scrollY}}
function toPlace(at){if(!at)return;const v=at.k&&[...document.querySelectorAll('#btab .vol')].find(x=>x.dataset.k==at.k);
  if(!v){scrollTo(0,at.y);return}
  scrollBy(0,v.getBoundingClientRect().top-at.top);
  v.querySelector('.cover').focus({preventScroll:true});v.classList.add('hit');setTimeout(()=>v.classList.remove('hit'),1800)}
function how(b){
  let h='';
  if(b.done_pages){const sh=(b.ocr_pages||0)/b.done_pages;
    h=sh>0.9?'<span class="tag ocr">قراءة آلية'+(b.read_by=='waraqa'?' بـ«ورقة»':'')+'</span>':sh>0.05?'<span class="tag ocr">قراءة مختلطة</span>':'<span class="tag">نص الملف</span>'}
  try{const x=b.hints&&JSON.parse(b.hints);           // المكرَّرُ والمشابهُ يظهران وإن لم تُقرأ صفحة
    if(x)for(const k of ['dup','similar','note'])if(x[k])h+='<div style="font-size:12px;margin-top:3px">'+esc(x[k])+'</div>'}catch(e){}
  return h}
const BT={modern_print:'طبعة حديثة',old_print:'طبعة قديمة',lithograph:'طبعة حجرية',manuscript:'مخطوط'};
const OLD=['old_print','lithograph','manuscript'];
function btOptions(b){const cur=b.btype||'auto';
  return '<option value="auto"'+(cur=='auto'?' selected':'')+'>'+(b.btype_auto?'تلقائي: '+BT[b.btype_auto]:'النوع: لم يُحدَّد')+'</option>'+
   Object.entries(BT).map(([k,v])=>'<option value="'+k+'"'+(cur==k?' selected':'')+'>'+v+'</option>').join('')}
// قارئُ الكتاب المصوَّر: محرّكُ ويندوز، أو «ورقة» للكتب القديمة. ولا يظهر الاختيارُ إلّا إن كان «ورقة» حاضرًا على الجهاز
let WRQ={ok:false};
api('/api/reader-state').then(r=>{WRQ=r;if(Array.isArray(BOOKS)&&$('#p-books').classList.contains('on'))drawBooks()}).catch(()=>{});
const RD={windows:'قارئ ويندوز',waraqa:'قارئ «ورقة» للكتب القديمة'};
function rdSelect(b){
  if(!(WRQ.ok||b.reader)||!['pdf','image'].includes(b.kind)||!(b.ocr_pages||b.reader||b.state=='empty'))return '';
  return '<select class="bt" data-rdr="'+b.id+'" title="القارئ الذي يقرأ صور هذا الكتاب">'+
    Object.entries(RD).map(([k,v])=>'<option value="'+k+'"'+((b.reader||'windows')==k?' selected':'')+'>'+v+'</option>').join('')+'</select>'}
async function setReader(s){
  const b=BOOKS.find(x=>x.id==+s.dataset.rdr),n=b.pages||b.done_pages||0,per=s.value=='waraqa'?5:1,m=Math.round(n*per/60),long=m<2?'دقيقة أو دقيقتين':m<11?AR(m)+' دقائق':AR(m)+' دقيقة';
  if(!confirm('سيُقرأ الكتاب من أوّله ('+AR(n)+' صفحة) ب'+RD[s.value]+'، ويحلّ النصّ الجديد محلّ القديم، وقد يستغرق ذلك نحو '+long+'. أأبدأ؟')){s.value=b.reader||'windows';return}
  s.disabled=true;if(PG&&PG.running)toast('تُوقَف القراءة الجارية أوّلًا، ثم يبدأ هذا الكتاب…');const r=await api('/api/reader',null,{b:b.id,r:s.value});
  s.disabled=false;if(r.error){toast(r.error);s.value=b.reader||'windows';return}
  b.reader=s.value=='windows'?null:s.value;toast('بدأت إعادة قراءة الكتاب');pollProgress()}
function coverKind(b){if(['error','unsupported','empty','missing','duplicate'].includes(b.state))return 'bad';if(!b.done_pages)return 'wait';return (b.ocr_pages||0)/b.done_pages>0.05?'ocr':''}
function bookTitle(b){return (b.series||b.title||'')+(b.volume?' ج'+AR(b.volume):'')}
// الأصناف: صنفٌ واحدٌ لكلّ كتاب، والقائمةُ في categories.json
let CATS=[],BCAT='',COVV={};
async function loadCats(){try{const r=await api('/api/cats');if(Array.isArray(r))CATS=r}catch(e){}
  const s=$('#fann'),v=s.value;s.innerHTML='<option value="">كلّ الأصناف</option>'+CATS.map(c=>'<option>'+esc(c)+'</option>').join('');s.value=v}
loadCats();
function catSelect(b){
  return '<select class="cat'+(b.fann?'':' none')+'" data-cat="'+b.id+'" title="صنفُ الكتاب"><option value="">— اختر صنفه —</option>'+
    CATS.map(c=>'<option'+(c==b.fann?' selected':'')+'>'+esc(c)+'</option>').join('')+
    (b.fann&&!CATS.includes(b.fann)?'<option selected>'+esc(b.fann)+'</option>':'')+'<option value="+">＋ صنفٌ جديد…</option></select>'}
// بطاقاتُ الرفّ: كتابٌ في بطاقة، والكتابُ ذو الأجزاء بطاقةٌ واحدة تُفتح على ملفّاته (GOPEN)
let GOPEN='',BKM='',BSORT='name';try{BSORT=localStorage.getItem('bughya-sort')||'name'}catch(e){}
if(BSORT!='new')BSORT='name';
document.querySelectorAll('#bsort button').forEach(b=>b.onclick=()=>{BSORT=b.dataset.o;try{localStorage.setItem('bughya-sort',BSORT)}catch(_){}GOPEN=BKM='';drawBooks()});
const first=(l,k)=>(l.find(x=>x[k])||{})[k]||'';
function cards(){
  const by={},out=[];
  BOOKS.forEach(b=>{if(b.grp){(by[b.grp[0]]=by[b.grp[0]]||[]).push(b)}else out.push({k:'b'+b.id,l:[b],n:bookTitle(b),u:b.unclear})});
  Object.entries(by).forEach(([k,l])=>{l.sort((x,y)=>x.grp[2]-y.grp[2]);out.push({k,l,n:l[0].grp[1],u:l[0].grp[3]})});
  out.forEach(c=>{c.a=first(c.l,'author');c.f=first(c.l,'fann')});return out}
// الترتيبُ الأبجديّ كما في فهارس الكتب: بلا «ال» التعريف في أوّل العنوان، ولا أثرَ للهمزات والحركات
const skey=t=>(t||'').normalize('NFC').replace(/[\u064B-\u065F\u0670\u0640]/g,'').replace(/[آأإٱ]/g,'ا').replace(/^[^\p{L}\p{N}]+/u,'').replace(/^ال(?!له(?![\p{L}])|ت[زقحف]ا)(?=[\p{L}]{2})/u,'');
const letter=t=>{const c=skey(t)[0]||'';return /[\u0621-\u064A]/.test(c)?c:'#'};
const COLL=new Intl.Collator('ar',{numeric:true,ignorePunctuation:true});
function sortCards(l){const id=c=>Math.max(...c.l.map(b=>b.id));l.forEach(c=>c.s=skey(c.n));
  return l.sort((x,y)=>BSORT=='new'?id(y)-id(x):(!!x.u-!!y.u)||((letter(x.n)=='#')-(letter(y.n)=='#'))||COLL.compare(x.s,y.s))}
// أسماءُ الأصناف في الشريط بلا حركات؛ والمحفوظُ لا يتغيّر
const bare=t=>t.replace(/[\u064B-\u0652]/g,'');
function drawChips(all){
  const cnt={};all.forEach(c=>{cnt[c.f]=(cnt[c.f]||0)+1});
  const list=[['','الكلّ',all.length],...CATS.filter(c=>cnt[c]).map(c=>[c,c,cnt[c]]),...(cnt['']&&cnt['']<all.length?[['-','غير مصنّف',cnt['']]]:[])];
  if(BCAT&&!list.some(x=>x[0]==BCAT))BCAT='';
  const box=$('#bchips'),pick=k=>{BCAT=k;GOPEN=BKM='';drawBooks()};
  if(list.length<2){box.innerHTML='';return}
  const top=[list[0],...list.slice(1).sort((x,y)=>(x[0]=='-')-(y[0]=='-')||y[2]-x[2])];     // الأكثرُ كتبًا أوّلًا، وما ضاق عنه السطرُ في «المزيد»
  box.innerHTML=top.map(([k,l,n])=>'<button type="button" class="'+(k==BCAT?'on':'')+'" aria-pressed="'+(k==BCAT)+'" data-chip="'+esc(k)+'">'+esc(bare(l))+'<i>'+AR(n)+'</i></button>').join('')+
    '<span class="cmw"><button type="button" class="cmore" aria-haspopup="true" aria-expanded="false"></button><span class="cmp"></span></span>';
  const wrap=box.querySelector('.cmw'),more=wrap.querySelector('.cmore'),pop=wrap.querySelector('.cmp'),bs=[...box.querySelectorAll('[data-chip]')];
  bs.forEach(b=>b.onclick=()=>pick(b.dataset.chip));
  const w=bs.map(b=>b.offsetWidth+10),room=box.clientWidth;
  if(!room||w.reduce((a,b)=>a+b,0)<=room){wrap.remove();return}
  const fit=r=>{let u=0,k=0;while(k<w.length&&u+w[k]<=room-r)u+=w[k++];return Math.max(k,1)};let n=fit(160);if(top.slice(n).some(x=>x[0]==BCAT))n=fit(290);
  bs.slice(n).forEach(b=>b.remove());const rest=top.slice(n),on=rest.find(x=>x[0]==BCAT);
  more.innerHTML=(on?esc(bare(on[1]))+'<i>'+AR(on[2])+'</i>':'أصناف أخرى')+'<svg class="i ch" aria-hidden="true"><use href="#i-chev"/></svg>';more.classList.toggle('on',!!on);
  pop.innerHTML=rest.map(([k,l,c])=>'<button type="button" class="'+(k==BCAT?'on':'')+'" data-more="'+esc(k)+'"><span>'+esc(bare(l))+'</span><i>'+AR(c)+'</i></button>').join('');
  const open=v=>{wrap.classList.toggle('open',v);more.setAttribute('aria-expanded',v)};
  more.onclick=e=>{e.stopPropagation();open(!wrap.classList.contains('open'))};
  wrap.onkeydown=e=>{if(e.key=='Escape'){open(false);more.focus()}};
  pop.querySelectorAll('button').forEach(b=>b.onclick=()=>pick(b.dataset.more));
}
document.addEventListener('click',()=>{const w=document.querySelector('.cmw.open');if(w){w.classList.remove('open');w.firstChild.setAttribute('aria-expanded','false')}});
let CHW=0;new ResizeObserver(e=>{const w=Math.round(e[0].contentRect.width);if(w&&w!=CHW){CHW=w;if(Array.isArray(BOOKS)&&BOOKS.length)drawChips(cards())}}).observe($('#btab'));
async function setCat(id,c){
  const r=await api('/api/book-cat',null,{b:id,fann:c});if(r.error){toast(r.error);return false}
  const b=BOOKS.find(x=>x.id==id);b.fann=c||null;toast(c?'صُنّف في «'+c+'»':'أُزيل صنفه');drawBooks();return true}
function coverFail(im){const btn=im.closest('.cover');btn.classList.remove('img');btn.innerHTML='<span><b>'+esc(btn.dataset.t)+'</b></span>'}
function cardMenu(c){
  const b=c.l[0],m=c.l.length>1,go=(a,t)=>'<button class="go" data-m="'+a+'">'+t+'</button>';
  if(m)return '<div class="bkm">'+go('open','افتح ملفّاته')+go('find','ابحث فيه كلّه')+go('split','افصل ملفّاته بعضها عن بعض')+'</div>';
  const rd=rdSelect(b);
  return '<div class="bkm">'+go('find','ابحث فيه')+go('ren',b.unclear?'اكتب عنوانه':'بياناته')+(b.split?go('join','أعِد جمعه مع أجزائه'):'')+
    '<label>الصنف</label>'+catSelect(b)+'<label>نوع الكتاب</label><select class="bt" data-bt="'+b.id+'" title="نوع الكتاب">'+btOptions(b)+'</select>'+
    (rd?'<label>القارئ</label>'+rd:'')+
    '<div class="inf">'+AR(b.done_pages||0)+(b.pages&&b.pages!=b.done_pages?' من '+AR(b.pages):'')+' '+(b.unit=='قطعة'?'قطعة':'صفحة')+' ، '+(STATE[b.state]||esc(b.state))+'<br>'+how(b)+'<div style="font-size:12px;margin-top:3px">رقم الكتاب '+AR(b.id)+'</div></div></div>'}
function cardHTML(c){
  const b=c.l[0],m=c.l.length>1,sum=k=>c.l.reduce((s,x)=>s+(x[k]||0),0),done=sum('done_pages'),pages=sum('pages'),part=pages&&pages!=done,
    img=b.cover&&b.done_pages&&!['error','unsupported','missing','duplicate'].includes(b.state),bad=c.l.find(x=>x.state!='done');
  return '<div class="vol'+(m?' many':'')+'" data-k="'+esc(c.k)+'">'+(m?'<span class="vn">'+cnt(c.l.length,'ملفّ','ملفّان','ملفّات','ملفًّا')+'</span>':'')+
    '<button class="cover '+coverKind(b)+(img?' img':'')+'" title="'+(m?'افتح ملفّات الكتاب':'افتح الكتاب: صورة الصفحة بجانب النص المستخرج')+'" data-t="'+esc(c.n)+'">'+
    (img?'<img src="/cover/'+b.id+'.png?v='+(COVV[b.id]||0)+'" alt="" loading="lazy" onerror="coverFail(this)">':'<span><b>'+esc(c.n)+'</b></span>')+'</button>'+
    '<div class="nm'+(c.u?' q':'')+'" title="'+esc(c.n)+'">'+esc(c.n)+'</div>'+
    '<div class="by">'+(c.u&&!m?'<span class="nt"><span class="lnk" data-ren="'+b.id+'">اكتب عنوانه</span></span>':c.a?esc(c.a)+(first(c.l,'death')?' (ت '+esc(first(c.l,'death'))+')':''):'')+'</div>'+
    (part?'<div class="prog"><i style="width:'+Math.round(100*done/pages)+'%"></i></div>':'')+
    '<div class="ft"><span>'+AR(done)+(part?' من '+AR(pages):'')+' '+(b.unit=='قطعة'?'قطعة':'صفحة')+(bad?' · <em>'+(STATE[bad.state]||esc(bad.state))+'</em>':'')+'</span>'+
    '<button type="button" data-menu aria-expanded="'+(BKM==c.k)+'" aria-label="خيارات الكتاب" title="خيارات الكتاب"><svg class="i"><use href="#i-more"/></svg></button></div>'+
    (BKM==c.k?cardMenu(c):'')+'</div>'}
async function splitCard(ids,on){const r=await api('/api/shelf-split',null,{ids,on});if(r.error){toast(r.error);return}
  BKM=GOPEN='';BOOKS=await api('/api/books');drawBooks();toast(on?'فُصلت ملفّات الكتاب':'أُعيد جمع الكتاب')}
function drawBooks(){
  if(!BOOKS.length){$('#bchips').innerHTML='';$('#btab').innerHTML='<div class="wait">لا كتب بعد. <span class="lnk" id="goadd">أضف كتبك</span> لتبدأ.</div>';$('#goadd').onclick=()=>show('welcome');return}
  const all=cards();drawChips(all);
  const f=$('#bf').value.trim(),hit=t=>(t||'').includes(f);
  let list=sortCards(all.filter(c=>(!f||hit(c.n)||c.l.some(b=>hit(bookTitle(b))||hit(b.author)))&&(!BCAT||(BCAT=='-'?!c.f:c.f==BCAT)))),h='';
  const g=GOPEN&&all.find(c=>c.k==GOPEN&&c.l.length>1);if(!g)GOPEN='';
  $('#bcount').title=all.length<BOOKS.length?'في '+AR(BOOKS.length)+' ملفاً':'';$('#bcount').textContent=(list.length<all.length?AR(list.length)+' من ':'')+(all.length==1?'كتاب واحد':cnt(all.length,'كتاب','كتابان','كتب','كتاباً'));
  if(g){list=g.l.map(b=>({k:'b'+b.id,l:[b],n:bookTitle(b),u:b.unclear&&g.u,a:b.author}));
    h='<div class="shsec"><button type="button" class="btn3" id="gback">→ كلّ الكتب</button><b>'+esc(g.n)+'</b><span class="muted">'+cnt(g.l.length,'ملفّ','ملفّان','ملفّات','ملفًّا')+'</span></div>'+list.map(cardHTML).join('')}
  else{const q=BSORT=='new'?[]:list.filter(c=>c.u),n=q.length&&q.length<list.length?list.filter(c=>!c.u):list;
    h=n.map(cardHTML).join('')+(n!==list?'<div class="shsec"><b>كتبٌ لم يُكتب عنوانها</b><span class="muted">'+AR(q.length)+' — تظهر بأسماء ملفّاتها</span></div>'+q.map(cardHTML).join(''):'')}
  $('#btab').innerHTML=h;
  document.querySelectorAll('#bsort button').forEach(b=>{const on=b.dataset.o==BSORT;b.classList.toggle('on',on);b.setAttribute('aria-pressed',on)});
  if($('#gback'))$('#gback').onclick=()=>{GOPEN=BKM='';drawBooks();toPlace(GAT);GAT=null};
  const at=e=>list.find(c=>c.k==e.closest('.vol').dataset.k);
  document.querySelectorAll('#btab .cover').forEach(x=>x.onclick=()=>{const c=at(x);if(c.l.length>1){GAT=place(x.closest('.vol'));GOPEN=c.k;BKM='';drawBooks();$('#p-books').scrollIntoView()}else{BKAT=place(x.closest('.vol'));const at0=c.l[0].stand||1;readBook(c.l[0].id,at0,'books');if(at0>1)toast('حيث وقفتَ: صفحة الملف '+AR(at0))}});
  document.querySelectorAll('[data-menu]').forEach(x=>x.onclick=e=>{e.stopPropagation();const c=at(x);BKM=BKM==c.k?'':c.k;drawBooks();
    const n=[...document.querySelectorAll('#btab .vol')].find(v=>v.dataset.k==c.k);if(n){n.querySelector('[data-menu]').focus();const p=n.querySelector('.bkm');if(p)p.scrollIntoView({block:'nearest'})}});
  document.querySelectorAll('[data-m]').forEach(x=>x.onclick=()=>{const c=at(x),ids=c.l.map(b=>b.id),a=x.dataset.m;
    if(a=='open'){GAT=place(x.closest('.vol'));GOPEN=c.k;BKM='';drawBooks();$('#p-books').scrollIntoView()}
    else if(a=='split')splitCard(ids,true);
    else if(a=='join')splitCard(ids,false);
    else if(a=='ren'){BKM='';drawBooks();openRen(ids[0])}
    else{BKAT=place(x.closest('.vol'));BKM='';S.books=new Set(ids);show('search');$('#q').focus();toast('اكتب ما تبحث عنه؛ وسيُحصر في هذا الكتاب');if(S.q){S.offset=0;S.results=[];run(false)}}});
  document.querySelectorAll('[data-cat]').forEach(s=>s.onchange=async()=>{const id=+s.dataset.cat;
    if(s.value!='+'){setCat(id,s.value);return}
    const w=document.createElement('div');w.className='newcat';w.innerHTML='<input type="text" placeholder="اسمُ الصنف"><button class="btn2">أضف</button>';
    s.after(w);s.style.display='none';const inp=w.querySelector('input');inp.focus();
    const add=async()=>{const c=inp.value.trim();if(!c){drawBooks();return}
      if(!CATS.includes(c)){const r=await api('/api/cats',null,{cats:[...CATS,c]});if(r.error){toast(r.error);return}CATS=r;loadCats()}
      setCat(id,c)};
    w.querySelector('button').onclick=add;inp.onkeydown=e=>{if(e.key=='Enter')add();if(e.key=='Escape'){e.stopPropagation();drawBooks()}}});
  document.querySelectorAll('[data-bt]').forEach(s=>s.onchange=async()=>{const r=await api('/api/btype',null,{b:+s.dataset.bt,t:s.value});
    if(r.error||!r.ok){toast(r.error||'تعذّر الحفظ');return}const bk=BOOKS.find(x=>x.id==+s.dataset.bt);bk.btype=s.value=='auto'?null:s.value;toast('حُفظ نوع الكتاب')});
  document.querySelectorAll('[data-rdr]').forEach(s=>s.onchange=()=>setReader(s));
}
document.addEventListener('click',e=>{if(BKM&&Array.isArray(BOOKS)&&e.target.isConnected&&!e.target.closest('.bkm')){BKM='';if($('#p-books').classList.contains('on'))drawBooks()}});
document.addEventListener('keydown',e=>{if(e.key=='Escape'&&BKM){BKM='';drawBooks()}});
$('#bf').oninput=()=>{if(BOOKS){GOPEN=BKM='';drawBooks()}};

// ── بياناتُ الكتاب (عنوانُه ومؤلّفه ووفاته)
let RENB=0;
async function openRen(id){
  if(!Array.isArray(BOOKS))try{BOOKS=await api('/api/books')}catch(e){}
  const b=Array.isArray(BOOKS)&&BOOKS.find(x=>x.id==id)||{id};RENB=id;
  $('#renid').textContent='رقم الكتاب '+AR(id)+(b.title?'، اسمه الآن: '+b.title:'');
  $('#rent').value=b.unclear?'':(b.title||'');$('#rena').value=b.author||'';$('#rend').value=b.death||'';
  $('#ren').classList.add('on');$('#rent').focus();
}
$('#renx').onclick=()=>$('#ren').classList.remove('on');
$('#ren').onclick=e=>{if(e.target.id=='ren')$('#ren').classList.remove('on')};
$('#renimg').onclick=async()=>{$('#ren').classList.remove('on');
  if(!Array.isArray(BOOKS))try{BOOKS=await api('/api/books')}catch(e){}
  const from=READ||(($('.panel.on')||{}).id||'p-books').slice(2);from=='search'?openPage(RENB,1,true):readBook(RENB,1,from);
  toast('إذا عرفتَ العنوان فاضغط «بيانات الكتاب» في أعلى العارض')};
$('#rensave').onclick=async()=>{
  const r=await api('/api/book-set',null,{b:RENB,title:$('#rent').value,author:$('#rena').value,death:$('#rend').value});
  if(r.error){toast(r.error);return}
  $('#ren').classList.remove('on');toast('حُفظت بياناتُ الكتاب ✓');
  BOOKS=await api('/api/books');
  if($('#p-books').classList.contains('on'))drawBooks();
  if(PV.data&&PV.b==RENB)openPage(PV.b,PV.n,true);
  if(S.q){S.offset=0;S.results=[];run(true)}
};
$('#pvren').onclick=()=>openRen(PV.b);
$('#pvcover').onclick=async()=>{const r=await api('/api/cover-set',null,{b:PV.b,n:PV.n});
  if(r.error){toast(r.error);return}COVV[PV.b]=Date.now();toast('صارت هذه الصفحةُ غلافَ الكتاب ✓');
  if(Array.isArray(BOOKS)&&$('#p-books').classList.contains('on'))drawBooks()};

// ── عرضُ النصّ أسطرًا متّصلة: يُوصل السطرُ بما بعده ما لم ينتهِ به الكلام (للعرض وحده؛ نصُّ الكتاب لا يتغيّر)
let FLOW=true;try{FLOW=localStorage.getItem('bughya-flow')!='0'}catch(e){}
function flowLabel(){$('#pvflow').textContent=FLOW?'أسطرُ الصفحة كما في الكتاب':'نصٌّ متّصل'}
flowLabel();
$('#pvflow').onclick=()=>{FLOW=!FLOW;try{localStorage.setItem('bughya-flow',FLOW?'1':'0')}catch(e){}flowLabel();
  if(PV.data)openPage(PV.b,PV.n,true)};
// الفاصلُ بعد كلّ سطر: سطرٌ جديد أو مسافة
function lineSeps(lines){
  const len=lines.map(l=>l.trim().length),nz=len.filter(n=>n>0).sort((a,b)=>a-b),med=nz.length?nz[nz.length>>1]:0;
  return lines.map((l,i)=>{
    if(!FLOW||i==lines.length-1)return '\n';
    const t=l.trim(),nx=(lines[i+1]||'').trim();
    if(!t||!nx)return '\n';
    if(/[.:؛؟!…][»"”'’)\]]*\s*(\([٠-٩0-9]+\))?$/.test(t))return '\n';      // انتهى الكلام
    if(med&&t.length<0.6*med)return '\n';                                     // سطرٌ قصير: آخرُ الفقرة
    if(/^(\(?[٠-٩0-9]+[)\-.]|[-–•*]|\[)/.test(nx))return '\n';                // التالي يبدأ حاشيةً أو بندًا
    return ' ';
  });
}
function flowText(t){const ls=String(t||'').split('\n'),sp=lineSeps(ls);return ls.map((l,i)=>l+(i<ls.length-1?sp[i]:'')).join('')}
document.addEventListener('click',e=>{const t=e.target.closest('[data-ren]');if(!t)return;e.preventDefault();e.stopPropagation();openRen(+t.dataset.ren)},true);

// ── المراجعةُ بـ«ورقة» والجهازُ متروك (murajaa.py)
async function loadMr(){let r;try{r=await api('/api/murajaa')}catch(e){return}if(!r.error)drawMr(r)}
function drawMr(r){const all=r.left+r.better+r.kept;$('#mrbox').style.display=r.ok&&(all||r.on)?'':'none';
  $('#mrtext').textContent=(r.on?(r.running?'تعمل الآن. ':r.left?(r.plugged?'تبدأ إذا تركتَ الجهاز دقيقتين. ':'تنتظر أن يوصل الجهاز بالكهرباء. '):''):'')+
    (r.left?'بقي للمراجعة '+cnt(r.left,'صفحةٌ','صفحتان','صفحات','صفحةً')+'، وتأخذ كلّ صفحةٍ ثواني. ':all?'رُوجعت كلُّ الصفحات. ':'')+
    (r.better+r.kept?'رُوجع '+AR(r.better+r.kept)+': بُدّل نصُّ '+AR(r.better)+(r.kept?' وبقي '+AR(r.kept)+' كما كان.':'.'):'');
  const b=$('#mrsw');b.textContent=r.on?'أوقف المراجعة':'فعّل المراجعة';b.className=r.on?'btn2':'btn';
  b.onclick=async()=>{b.disabled=true;const x=await api('/api/murajaa',null,{on:!r.on});b.disabled=false;if(x.error){toast(x.error);return}drawMr(x);toast(x.on?'فُعّلت المراجعة':'أُوقفت المراجعة')}}

// ── موضعُ الوقوف، ولونُ الورق، والصفحتان المتقابلتان
let STT=null;
function stand(){if(!READ)return;const b=PV.b,n=PV.n;clearTimeout(STT);
  STT=setTimeout(()=>{const x=Array.isArray(BOOKS)&&BOOKS.find(k=>k.id==b);if(x)x.stand=n;api('/api/stand',null,{b,n}).catch(()=>{})},1200)}
(function(){const c=$('#pvcol'),bs=document.querySelectorAll('.papr button');
  const set=v=>{v?c.dataset.paper=v:delete c.dataset.paper;bs.forEach(b=>b.classList.toggle('on',b.dataset.paper==v));try{localStorage.setItem('bughya-paper',v)}catch(e){}};
  let v='';try{v=localStorage.getItem('bughya-paper')||''}catch(e){}set(v);
  bs.forEach(b=>b.addEventListener('click',()=>set(b.dataset.paper)))})();
let TWO=(()=>{try{return localStorage.getItem('bughya-two')=='1'}catch(e){return false}})();
const isTwo=()=>TWO&&!!READ&&!!PV.data&&PV.data.unit=='صفحة';
function setTwo(){$('#pv').classList.toggle('two',isTwo());const b=$('#pvtwo');b.style.display=READ&&PV.data&&PV.data.unit=='صفحة'?'':'none';
  b.innerHTML='<svg class="i"><use href="#i-two"/></svg>'+(TWO?'صفحةٌ واحدة ونصُّها':'صفحتان متقابلتان')}
$('#pvtwo').onclick=()=>{TWO=!TWO;try{localStorage.setItem('bughya-two',TWO?'1':'0')}catch(e){}if(PV.data)openPage(PV.b,PV.n,true)};
// اليُمنى في الكتاب العربيّ زوجيّةُ الرقم؛ فإن لم يُعرف الرقمُ المطبوع فالمفتوحةُ هي اليُمنى
async function drawTwo(p){const w=$('#spread'),odd=/^\d+$/.test(p.printed||'')&&p.printed%2==1,a=odd&&p.n>1?p.n-1:p.n;
  w.innerHTML=[a,a+1].map(n=>'<figure data-n="'+n+'" title="اضغط الصفحة لتفتح نصَّها"><div class="wait" style="text-align:center">الصورةُ تُجهَّز…</div></figure>').join('');
  await Promise.all([...w.children].map(async f=>{const n=+f.dataset.n;if(PV.total&&n>PV.total){f.innerHTML='';f.onclick=null;return}
    f.onclick=()=>{TWO=false;openPage(p.book_id,n,true)};
    const r=await api('/api/image',{b:p.book_id,n,mark:''});if(PV.data!==p)return;
    f.innerHTML=r.error?'<div class="wait">'+esc(r.error)+'</div>':'<img src="'+r.url+'" alt="صورة الصفحة '+AR(n)+'"><figcaption>صفحة الملف '+AR(n)+'</figcaption>'}))}

// ── الفوائد: تظليلُ المحدَّد وتعليقُ الباحث عليه، في ملفٍّ مستقلّ (fawaid.json)، ولا يُمسّ نصُّ الكتاب
let FV={items:[],topics:[],colors:{a:'دليل',b:'قول',c:'اعتراض',d:'للمراجعة'}},FRNG=[],FCOL='b';
const FF={t:null,c:'',b:0,q:''},CK=['a','b','c','d'];
async function loadFav(){try{const r=await api('/api/fawaid');if(!r.error)FV=r}catch(e){}paintFav()}
loadFav();
// كلماتُ الحاوية بمواضعها في عُقد النصّ (الكلمةُ قد تكون مقسومةً بين عقدتين بالتظليل)
function toks(root){const out=[];let cur=null;const w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);let nd;
  while(nd=w.nextNode()){const t=nd.data;for(let i=0;i<t.length;i++){if(/\s/.test(t[i]))cur=null;else{if(!cur){cur={t:'',p:[]};out.push(cur)}cur.t+=t[i];cur.p.push([nd,i])}}}
  return out}
// موضعُ النقل في الصفحة: أكثرُ المواضع موافقةً لكلماته (فيُعرف وإن صُحّحت فيه كلمة)، ثمّ أقربُها إلى موضعه يوم حُفظ
function favRange(ts,x){const q=x.text.split(/\s+/).filter(Boolean),L=q.length;if(!L||L>ts.length)return null;let best=null;
  for(let i=0;i+L<=ts.length;i++){let s=0;
    for(let j=0;j<L;j++){const a=ts[i+j].t,b=q[j];if(a==b||(L==1?a.includes(b):j==0?a.endsWith(b):j==L-1&&a.startsWith(b)))s++}
    if(s<Math.max(1,0.7*L))continue;const d=Math.abs(i-(x.at||0));if(!best||s>best.s||s==best.s&&d<best.d)best={i,s,d}}
  if(!best)return null;
  const A=ts[best.i],Z=ts[best.i+L-1],o=L==1?Math.max(0,A.t.indexOf(q[0])):A.t.endsWith(q[0])?A.t.length-q[0].length:0;
  const z=L==1?(A.t.includes(q[0])?o+q[0].length:A.t.length):Z.t.startsWith(q[L-1])?q[L-1].length:Z.t.length,r=document.createRange();
  r.setStart(...A.p[o]);r.setEnd(Z.p[z-1][0],Z.p[z-1][1]+1);return r}
function paintFav(){FRNG=[];const mine=PV.data?FV.items.filter(x=>x.b==PV.b):[],here=mine.filter(x=>x.n==PV.n);
  if(here.length){const T={};here.forEach(x=>{const k=x.layer=='حاشية'?'#pvfoot':'#pvbody';T[k]=T[k]||toks($(k));const r=favRange(T[k],x);if(r)FRNG.push([x,r])})}
  if(window.CSS&&CSS.highlights)CK.forEach(c=>{const rs=FRNG.filter(y=>y[0].color==c).map(y=>y[1]);rs.length?CSS.highlights.set('fav-'+c,new Highlight(...rs)):CSS.highlights.delete('fav-'+c)});
  const b=$('#pvfav');b.style.display=mine.length?'':'none';b.querySelector('span').textContent='فوائد هذا الكتاب '+AR(mine.length)}
$('#pvfav').onclick=()=>{Object.assign(FF,{t:null,c:'',b:PV.b,q:''});$('#fvq').value='';show('fawaid')};
function favAt(e){for(const [x,r] of FRNG)for(const c of r.getClientRects())if(e.clientX>=c.left&&e.clientX<=c.right&&e.clientY>=c.top&&e.clientY<=c.bottom)return x;return null}
function closeBar(){$('#selbar').classList.remove('on')}
function openBar(html,R){const b=$('#selbar');b.innerHTML=html;b.classList.add('on');
  const z=parseFloat(getComputedStyle(document.documentElement).zoom)||1,w=b.offsetWidth,h=b.offsetHeight,W=innerWidth/z,H=innerHeight/z;
  let t=R.bottom/z+8;if(t+h>H-8)t=Math.max(8,R.top/z-h-8);
  b.style.top=t+'px';b.style.left=Math.max(8,Math.min((R.left+R.right)/2/z-w/2,W-w-(W>860?92:8)))+'px'}
const fcBtns=on=>CK.map(c=>'<button type="button" data-c="'+c+'"'+(c==on?' class="on"':'')+'><i class="dot" style="background:var(--f'+c+')"></i>'+esc(FV.colors[c])+'</button>').join('');
$('#selbar').onmousedown=e=>e.preventDefault();    // لا يُفقِد الضغطُ التحديد
// المحدَّدُ فائدةً: نقلُه بعزوه كما في المسودة، ورقمُ أوّل كلمةٍ منه
function favNew(){const p=PV.data,q=pvQuote();if(!p||!q||!pvSel())return null;
  const r=getSelection().getRangeAt(0),a=document.createRange();a.setStart($(q.foot?'#pvfoot':'#pvbody'),0);a.setEnd(r.startContainer,r.startOffset);
  return {text:q.text,b:p.book_id,n:p.n,cite:p.cite,vol:p.vol,printed:p.printed,unit:p.unit,layer:q.foot?'حاشية':'متن',method:p.method,
    fixes:q.fixes.length?q.fixes:undefined,imgok:q.checked||undefined,at:String(a).split(/\s+/).filter(Boolean).length}}
async function favSave(x){const r=await api('/api/fawaid/save',null,x);if(r.error){toast(r.error);return null}FCOL=r.item.color;await loadFav();return r.item}
function selBar(){const s=getSelection();if(!pvSel()||!s.rangeCount)return;
  const rs=s.getRangeAt(0).getClientRects();if(!rs.length)return;
  openBar(fcBtns('')+'<hr><button type="button" id="sbf"><svg class="i"><use href="#i-pen"/></svg>فائدة</button><button type="button" id="sbc"><svg class="i"><use href="#i-copy"/></svg>انسخ بالعزو</button><button type="button" id="sbd"><svg class="i"><use href="#i-draft"/></svg>إلى المسودة</button>',rs[rs.length-1]);
  $('#selbar').querySelectorAll('[data-c]').forEach(b=>b.onclick=async()=>{const x=favNew();closeBar();if(!x)return;x.color=b.dataset.c;getSelection().removeAllRanges();if(await favSave(x))toast('ظُلّل: '+FV.colors[x.color])});
  $('#sbf').onclick=()=>{const x=favNew();closeBar();if(x)favCard(Object.assign(x,{color:FCOL}))};
  $('#sbc').onclick=()=>{$('#pvcopy').click();closeBar()};$('#sbd').onclick=()=>{$('#pvadd').click();closeBar()}}
document.addEventListener('mouseup',e=>{if(e.button==0&&!e.target.closest('#selbar,#favcard'))setTimeout(()=>{if(PV.data&&$('#p-search').classList.contains('on')&&pvSel())selBar()},0)});
document.addEventListener('mousedown',e=>{if(!e.target.closest('#selbar'))closeBar()});
$('#pvcol').addEventListener('scroll',closeBar);addEventListener('scroll',closeBar);
document.addEventListener('keydown',e=>{if(e.key=='Escape'){closeBar();closeFav()}});
// الضغطُ على المظلَّل: لونُه، وفائدتُه، وحذفُه، وتصحيحُ الكلمة
$('#pvcol').addEventListener('click',e=>{if(pvSel()||e.target.closest('button,a,input'))return;const x=favAt(e);if(!x)return;const wd=e.target.closest('.wd');
  openBar(fcBtns(x.color)+'<hr><button type="button" id="sbf"><svg class="i"><use href="#i-pen"/></svg>'+(x.note||x.topic?'افتح الفائدة':'علّق عليها')+'</button>'+(wd?'<button type="button" id="sbw">صحّح الكلمة</button>':'')+'<button type="button" id="sbx">أزل التظليل</button>',{left:e.clientX,right:e.clientX,top:e.clientY-14,bottom:e.clientY+14});
  $('#selbar').querySelectorAll('[data-c]').forEach(b=>b.onclick=()=>{closeBar();favSave({id:x.id,color:b.dataset.c})});
  $('#sbf').onclick=()=>{closeBar();favCard(x)};if(wd)$('#sbw').onclick=()=>{closeBar();openCard(wd)};
  $('#sbx').onclick=()=>{closeBar();favDel(x)}});
function favState(x){const o=[];
  if(x.verdict=='غيرُ مطابق')o.push(['bad','لا يطابق نصّ الصفحة']);
  else if(x.method=='ocr'&&!x.imgok)o.push(['bad','قراءةٌ آليّة لم تُقابَل بالصورة']);else o.push(['ok','مطابقٌ لنصّ الصفحة']);
  if((x.unit||'صفحة')=='صفحة'&&!x.printed)o.push(['bad','لا رقمَ مطبوع، راجع صورة الصفحة']);
  if(x.id&&!x.b)o.push(['bad','الكتابُ ليس في مكتبتك الآن']);
  return o.map(y=>'<span class="'+y[0]+'">'+y[1]+'</span>').join('')}
function closeFav(){const c=$('#favcard');c.style.display='none';c.innerHTML=''}
function favCard(x){const c=$('#favcard');let col=x.color||FCOL;c.style.setProperty('--c','var(--f'+col+')');
  c.innerHTML='<h3>'+(x.id?'الفائدة':'فائدة جديدة')+'</h3><div class="q">'+esc(x.text)+'</div><div class="fsrc"><span>'+citeHTML(x.cite)+'</span>'+(x.id?favState(x):'')+'</div>'+
    '<label>اللون</label><div class="fcols">'+fcBtns(col)+'</div>'+
    '<label for="fcn">تعليقك</label><textarea id="fcn" rows="4">'+esc(x.note||'')+'</textarea>'+
    '<label for="fct">الموضوع</label><input type="text" id="fct" list="fctl" value="'+esc(x.topic||'')+'" placeholder="اختر موضوعًا أو اكتب جديدًا"><datalist id="fctl">'+FV.topics.map(t=>'<option value="'+esc(t)+'">').join('')+'</datalist>'+
    '<div class="acts" style="margin-top:14px"><button type="button" class="btn" id="fcok">احفظ الفائدة</button><button type="button" class="btn3" id="fcx">إلغاء</button></div>';
  c.style.display='block';$('#fcn').focus();$('#fcx').onclick=closeFav;
  c.querySelectorAll('[data-c]').forEach(b=>b.onclick=()=>{col=b.dataset.c;c.style.setProperty('--c','var(--f'+col+')');c.querySelectorAll('[data-c]').forEach(y=>y.classList.toggle('on',y==b))});
  $('#fcok').onclick=async()=>{const v={color:col,note:$('#fcn').value,topic:$('#fct').value};$('#fcok').disabled=true;
    const r=await favSave(x.id?Object.assign({id:x.id},v):Object.assign({},x,v));if(!r){$('#fcok').disabled=false;return}
    closeFav();toast('حُفظت الفائدة');if($('#p-fawaid').classList.contains('on'))drawFavs()}}
async function favDel(x){const r=await api('/api/fawaid/remove',null,{id:x.id});if(r.error){toast(r.error);return}await loadFav();
  if(!$('#p-fawaid').classList.contains('on')){toast('أُزيل التظليل');return}
  drawFavs();const u=$('#fvundo');u.innerHTML='حُذفت الفائدة. <button class="btn2" id="fvub">تراجع</button>';u.style.display='block';
  $('#fvub').onclick=async()=>{await api('/api/fawaid/restore',null,{item:r.item});u.style.display='none';await loadFav();drawFavs()}}
const plainAr=t=>String(t||'').replace(/[\u064B-\u0652\u0670\u0640]/g,'').replace(/[أإآٱ]/g,'ا').replace(/ى/g,'ي').replace(/ة/g,'ه');
let FSHOWN=[],FMAX=100;
function drawFavs(){const all=FV.items,q=plainAr(FF.q).trim();
  const inB=all.filter(x=>!FF.b||x.b==FF.b),okT=x=>FF.t===null||(x.topic||'')==FF.t,okC=x=>!FF.c||x.color==FF.c,okQ=x=>!q||plainAr(x.text+' '+(x.note||'')+' '+x.cite+' '+(x.topic||'')).includes(q);
  FSHOWN=inB.filter(x=>okT(x)&&okC(x)&&okQ(x)).reverse();
  $('#fvn').textContent=all.length?cnt(all.length,'فائدةٌ','فائدتان','فوائد','فائدةً')+' من '+cnt(new Set(all.map(x=>x.fp)).size,'كتابٍ','كتابين','كتب','كتابًا').replace('واحدة','واحد'):'';
  const tn=t=>inB.filter(x=>(x.topic||'')==t&&okC(x)&&okQ(x)).length,f=(k,v,on,lab,n)=>'<button type="button" class="f'+(on?' on':'')+'" data-'+k+'="'+esc(v)+'">'+lab+'<b>'+AR(n)+'</b></button>';
  const bt=FF.b&&(inB[0]||{}).cite;
  $('#fvth').innerHTML=(FF.b?'<h3>الكتاب</h3><button type="button" class="f on" id="fvb">'+esc((String(bt||'').match(/«([^»]*)»/)||[,'هذا الكتاب'])[1])+'<b>✕</b></button>':'')+
    '<h3>الموضوع</h3>'+f('ta','1',FF.t===null,'كلّ الفوائد',inB.filter(x=>okC(x)&&okQ(x)).length)+FV.topics.map(t=>f('t',t,FF.t===t,esc(t),tn(t))).join('')+f('t','',FF.t==='','بلا موضوع',tn(''))+
    '<span class="lnk" id="fvadd">+ موضوع جديد</span>'+(FF.t?'<span class="lnk" id="fvren">سمِّه باسمٍ آخر</span><span class="lnk" id="fvrm">احذف الموضوع</span>':'')+'<div id="fvin"></div>'+
    '<h3>اللون</h3>'+CK.map(c=>f('cl',c,FF.c==c,'<i class="dot" style="background:var(--f'+c+')"></i>'+esc(FV.colors[c]),inB.filter(x=>x.color==c&&okT(x)&&okQ(x)).length)).join('')+'<span class="lnk" id="fvcn">غيّر أسماء الألوان</span><div id="fvci"></div>';
  const W=$('#fvth'),go=()=>{FMAX=100;drawFavs()};
  if($('#fvb'))$('#fvb').onclick=()=>{FF.b=0;go()};
  W.querySelector('[data-ta]').onclick=()=>{FF.t=null;go()};
  W.querySelectorAll('[data-t]').forEach(b=>b.onclick=()=>{FF.t=b.dataset.t;go()});
  W.querySelectorAll('[data-cl]').forEach(b=>b.onclick=()=>{FF.c=FF.c==b.dataset.cl?'':b.dataset.cl;go()});
  const names=async o=>{const r=await api('/api/fawaid/names',null,o);if(r.error)toast(r.error);await loadFav();drawFavs()};
  const ask=(v,ok)=>{$('#fvin').innerHTML='<input type="text" aria-label="اسم الموضوع" placeholder="اسم الموضوع ثمّ Enter">';const i=$('#fvin input');i.value=v;i.focus();
    i.onkeydown=e=>{if(e.key=='Enter'&&i.value.trim())ok(i.value.trim());else if(e.key=='Escape')$('#fvin').innerHTML=''}};
  $('#fvadd').onclick=()=>ask('',v=>names({add:v}));
  if($('#fvren'))$('#fvren').onclick=()=>ask(FF.t,v=>{const o=FF.t;FF.t=v;names({topic:o,to:v})});
  if($('#fvrm'))$('#fvrm').onclick=()=>{if(!confirm('يُحذف الموضوع «'+FF.t+'»، وتبقى فوائده بلا موضوع. أأحذفه؟'))return;const o=FF.t;FF.t=null;names({topic:o,to:''})};
  $('#fvcn').onclick=()=>{$('#fvci').innerHTML=CK.map(c=>'<input type="text" maxlength="30" data-k="'+c+'" value="'+esc(FV.colors[c])+'" style="border-inline-start:6px solid var(--f'+c+')">').join('')+'<button type="button" class="btn2" id="fvcs">احفظ الأسماء</button>';
    $('#fvcs').onclick=()=>names({colors:Object.fromEntries([...$('#fvci').querySelectorAll('input')].map(i=>[i.dataset.k,i.value]))})};
  $('#fvdocx').disabled=!FSHOWN.length;
  $('#fvl').innerHTML=!all.length?'<div class="wait">لا فوائدَ بعد. افتح كتابًا وحدّد فيه نصًّا، فيظهر شريطٌ تظلّل منه المحدَّد أو تعلّق عليه، ويُجمع هنا.</div>':!FSHOWN.length?'<div class="wait">لا فائدةَ بهذا الاختيار.</div>':
    FSHOWN.slice(0,FMAX).map((x,i)=>'<div class="fcrd" style="--c:var(--f'+(CK.includes(x.color)?x.color:'a')+')"><div class="q">«'+esc(x.text)+'»</div><div class="fsrc"><span>'+citeHTML(x.cite)+'</span>'+(x.layer=='حاشية'?' <span>في الحاشية</span>':'')+favState(x)+'</div>'+
      (x.note?'<div class="fmy"><b>تعليقي</b>'+esc(x.note)+'</div>':'')+'<div class="fact"><span class="tp">'+esc(x.topic||'')+'</span>'+
      (x.b?'<button class="btn2" data-a="open" data-i="'+i+'">افتح الصفحة</button>':'')+'<button class="btn2" data-a="copy" data-i="'+i+'">انسخ بالعزو</button>'+(x.b?'<button class="btn2" data-a="draft" data-i="'+i+'">+ المسودة</button>':'')+
      '<button class="btn2" data-a="edit" data-i="'+i+'">عدّل</button><button class="btn2" data-a="del" data-i="'+i+'">احذف</button></div></div>').join('')+
    (FSHOWN.length>FMAX?'<button class="btn3 rmore" id="fvmore">المزيد ('+AR(FSHOWN.length-FMAX)+' باقية)</button>':'');
  if($('#fvmore'))$('#fvmore').onclick=()=>{FMAX+=100;drawFavs()};
  $('#fvl').querySelectorAll('[data-a]').forEach(b=>b.onclick=()=>{const x=FSHOWN[+b.dataset.i];({
    open:()=>readBook(x.b,x.n,'fawaid'),edit:()=>favCard(x),del:()=>favDel(x),
    copy:()=>copy('«'+x.text+'» — '+x.cite+(x.layer=='حاشية'?'، الحاشية':'')+(x.method=='ocr'&&!x.imgok?' (قراءةٌ آليّة لم تُقابَل بالصورة)':'')),
    draft:()=>addToDraft(Object.fromEntries(['text','b','n','cite','vol','printed','unit','layer','method','fixes','imgok'].map(k=>[k,x[k]]).concat([['kind','quote']])))})[b.dataset.a]()});
}
$('#fvq').oninput=()=>{FF.q=$('#fvq').value;FMAX=100;drawFavs()};
$('#fvdocx').onclick=async()=>{toast('ملفُّ وورد يُجهَّز…');const r=await api('/api/fawaid/docx',null,{ids:FSHOWN.map(x=>x.id)});toast(r.error||'حُفظ في التنزيلات: '+r.name)};

// ── وصلةُ Claude (اختياريّة): زرٌّ أسفل القائمة يُخفى، ويبقى الطريقُ إليها من «عن البرنامج»
function clShow(v){try{v?localStorage.removeItem('bughya-nolink'):localStorage.setItem('bughya-nolink','1')}catch(e){}$('#clb').hidden=!v;$('#wlhide').textContent=v?'أخفِ الزر من القائمة':'أعد الزر إلى القائمة'}
(async()=>{let off=false;try{off=!!localStorage.getItem('bughya-nolink')}catch(e){}const r=await api('/api/wasla').catch(()=>({}));if(r.ok){clShow(!off);$('#abwl').style.display=''}})();
$('#clb').onclick=()=>show('wasla');$('#abwlb').onclick=()=>{ab.classList.remove('on');show('wasla')};
$('#wlhide').onclick=()=>{const v=$('#clb').hidden;clShow(v);toast(v?'عاد الزر إلى القائمة':'أُخفي، وتجد الوصلة في «عن البرنامج»')};
$('#wlgo').onclick=()=>{$('#wl2').style.display='';$('#wl1').style.display=$('#wlwt').style.display='none'};
$('#wlwhy').onclick=()=>{const w=$('#wlwt');w.style.display=w.style.display=='none'?'':'none'};
$('#wlcp').onclick=()=>copy($('#wlq').textContent);
const wlSay=h=>{$('#wlmsg').innerHTML=h;$('#wlmsg').style.display=h?'':'none'};
async function wlOpen(force){const b=$('#wlopen');b.disabled=true;wlSay('…');const r=await api('/api/wasla/open',null,{force}).catch(()=>({error:'تعذّر الفتح.'}));b.disabled=false;
  if(r.running){wlSay('تطبيق Claude ما زال مفتوحًا، فأغلقه من أيقونته بجوار الساعة ثم اضغط الزر ثانية. <span class="lnk" id="wlf">افتحها على كل حال</span>');$('#wlf').onclick=()=>wlOpen(true)}
  else wlSay(r.error?esc(r.error):'فُتحت في Claude، وقد يتأخر ظهور نافذة التركيب ثواني.')}
$('#wlopen').onclick=()=>wlOpen(false);
$('#wlsave').onclick=async()=>{const r=await api('/api/wasla/save',null,{});wlSay(esc(r.error||'حُفظ في التنزيلات: '+r.name))};

// ── حالُ المكتبة
async function loadStatus(){const r=await api('/api/progress');if(r.error){$('#stext').textContent=r.error;return}
  $('#stext').textContent='مكتبتُك: '+AR(r.books_total)+' '+ktb(r.books_total)+'، قُرئ منها '+AR(r.books_done)+' ('+AR(r.pages)+' صفحة وقطعة)'+(r.running?'\nتُقرأ الآن في الخلفيّة…':(r.pending?'\nبقي ما لم يُقرأ: اضغط «حدّث المكتبة».':''))+
   (r.errors.length?'\n\nكتبٌ لم تُقرأ:\n'+r.errors.map(e=>'• '+e.title+' — '+(e.error||'')).join('\n'):'')}
$('#upd').onclick=async()=>{$('#upd').disabled=true;$('#utext').textContent='…';const r=await api('/api/update',null,{});$('#utext').textContent=r.text||r.error||'بدأت القراءة في الخلفيّة.';$('#upd').disabled=false;pollProgress();setTimeout(loadStatus,3000)};
$('#stopb').onclick=async()=>{const r=await api('/api/stop',null,{});toast(r.text||r.error||'ستتوقّف القراءة')};
api('/api/coverage').then(c=>{if(!c.error)setCov(c)});

// ── التقدّم وإرشادُ القراءة الضوئيّة وأوّلُ تشغيل
let PG=null,firstShown=false;
async function pollProgress(){
  let r;try{r=await api('/api/progress')}catch(e){return}
  if(r.error&&r.books_total===undefined)return;
  PG=r;const bar=$('#progbar');
  if(r.running){const pct=r.current_pages?Math.min(100,Math.round(100*(r.current_page||0)/r.current_pages)):0;
    bar.style.display='block';
    bar.innerHTML=r.task?'<b>'+esc(r.task)+'</b><div class="prog"><i style="width:'+pct+'%"></i></div><span style="font-size:14px">يمكنك البحثُ الآن، ولك أن توقفه من «حال المكتبة» فيُكمل في التحديث التالي.</span>':'<b>كتبُك تُقرأ الآن</b> — قُرئ '+AR(r.books_done)+' من '+AR(r.books_total)+' '+ktb(r.books_total)+(r.current_title?'<br>الكتابُ الجاري: «'+esc(r.current_title)+'» — '+AR(r.current_page||0)+' من '+AR(r.current_pages||0)+(r.current_method?' ('+esc(r.current_method)+')':''):'')+
     (r.waiting_n?'<br>في الانتظار: '+(r.waiting_n===1?'كتابٌ واحد':r.waiting_n===2?'كتابان':AR(r.waiting_n)+(r.waiting_n<=10?' كتب':' كتابًا'))+' — '+r.waiting.map(t=>'«'+esc(t)+'»').join('، ')+(r.waiting_n>r.waiting.length?' وغيرها':''):'')+
     '<div class="prog"><i style="width:'+pct+'%"></i></div><span style="font-size:14px">يمكنك البحثُ فيما قُرئ ريثما تكتمل القراءة.</span>';
    api('/api/coverage').then(c=>{if(!c.error)setCov(c)});
  }else bar.style.display='none';
  if(!firstShown){firstShown=true;if(!r.books_total&&!r.running&&!r.sources.length)show('welcome')}
  drawOcr(r);
  setTimeout(pollProgress,r.running?2000:8000);
}
async function drawOcr(r){
  const bar=$('#ocrbar');
  if(!r.scanned_unread){bar.style.display='none';return}
  const o=await api('/api/ocr');
  if(o.ok){bar.style.display='block';
    bar.innerHTML='في مكتبتك كتبٌ مصوَّرة لم يُقرأ نصُّها بعد (عددها '+AR(r.scanned_unread)+')، والقراءةُ الضوئيّة العربيّةُ متاحةٌ الآن. <button class="btn2" id="rrs">اقرأها الآن</button>';
    $('#rrs').onclick=async()=>{const x=await api('/api/reread-scanned',null,{});toast(x.error||'بدأت القراءة');pollProgress()};return}
  bar.style.display='block';
  bar.innerHTML='<b>بعضُ كتبك صفحاتُها صورٌ (عددها '+AR(r.scanned_unread)+')، ولا يستطيع جهازُك قراءةَ الحروف العربيّة من الصور بعدُ.</b> لتفعيل ذلك مرّةً واحدة:'+
   '<ol><li>اضغط «افتح إعدادات اللغة» أدناه (أو: الإعدادات ← الوقت واللغة ← اللغة).</li><li>اختر «إضافة لغة» ثمّ «العربيّة»، واتركْ خيار «التعرّف الضوئي على الحروف» (OCR) مُعلَّمًا.</li><li>انتظر حتى يكتمل التنزيل (يحتاج اتّصالًا بالإنترنت هذه المرّة وحدها)، ثمّ ارجع إلى هنا واضغط «تحقّقت».</li></ol>'+
   '<button class="btn2" id="oset">افتح إعدادات اللغة</button> <button class="btn2" id="ochk">تحقّقتُ، أعد المحاولة</button> <span style="font-size:14px">الكتبُ التي فيها نصٌّ تُقرأ وتُبحث دون ذلك.</span>';
  $('#oset').onclick=()=>api('/api/open-settings',null,{});
  $('#ochk').onclick=async()=>{const x=await api('/api/reread-scanned',null,{});if(x.error)toast('ما زالت غير متاحة؛ تأكّد من اكتمال التنزيل ثمّ أعد المحاولة');else{toast('بدأت قراءةُ الكتب المصوَّرة');pollProgress()}};
}

// ── أضف كتبًا
const EXTS='pdf xps oxps cbz png jpg jpeg tif tiff bmp gif webp docx odt rtf doc txt text md htm html xhtml epub'.split(' ');
const okExt=n=>EXTS.includes(n.split('.').pop().toLowerCase());
async function collect(dt){
  const out=[];const ents=[...dt.items].map(i=>i.webkitGetAsEntry&&i.webkitGetAsEntry()).filter(Boolean);
  if(!ents.length)return [...dt.files].map(f=>({file:f,rel:f.name}));
  async function walk(e,path){
    if(e.isFile){await new Promise(r=>e.file(f=>{out.push({file:f,rel:path+f.name});r()},r))}
    else{const rd=e.createReader();let all=[];for(;;){const b=await new Promise(r=>rd.readEntries(r,()=>r([])));if(!b.length)break;all=all.concat(b)}
      for(const c of all)await walk(c,path+e.name+'/')}}
  for(const e of ents)await walk(e,'');
  return out;
}
async function uploadAll(list){
  list=list.filter(x=>okExt(x.rel));const info=$('#upinfo');
  if(!list.length){info.textContent='لم أجد فيما سحبتَه كتبًا بصيغةٍ مدعومة.';return}
  let done=0,bytes=0;
  for(const x of list){
    info.textContent='يُنسخ '+AR(done+1)+' من '+AR(list.length)+': '+x.rel;
    try{const r=await fetch('/api/upload?rel='+encodeURIComponent(x.rel),{method:'PUT',body:x.file});const j=await r.json();if(j.error){info.textContent='تعذّر: '+j.error;return}}catch(e){info.textContent='انقطع النسخ: '+e;return}
    done++;
  }
  info.textContent='نُسخ '+AR(done)+' كتابًا. بدأت القراءة…';
  await api('/api/update',null,{});firstShown=true;pollProgress();show('search');toast('بدأت القراءة؛ ابحث فيما قُرئ');
}
const dz=$('#dz');
['dragenter','dragover'].forEach(ev=>dz.addEventListener(ev,e=>{e.preventDefault();dz.classList.add('over')}));
['dragleave','drop'].forEach(ev=>dz.addEventListener(ev,e=>{e.preventDefault();dz.classList.remove('over')}));
dz.addEventListener('drop',async e=>{$('#upinfo').textContent='يُفحص ما سحبتَه…';uploadAll(await collect(e.dataTransfer))});
['dragover','drop'].forEach(ev=>document.addEventListener(ev,e=>{if(!e.target.closest||!e.target.closest('#dz,#adz'))e.preventDefault()}));
$('#pickfiles').onclick=()=>$('#fileinp').click();
$('#fileinp').onchange=e=>uploadAll([...e.target.files].map(f=>({file:f,rel:f.name})));
$('#pickdir').onclick=async()=>{$('#pickdir').disabled=true;$('#upinfo').textContent='اختر المجلّد من النافذة التي ظهرت…';
  const r=await api('/api/pick-folder',null,{});$('#pickdir').disabled=false;
  if(r.cancelled){$('#upinfo').textContent='';return}if(r.error){$('#upinfo').textContent=r.error;return}
  $('#upinfo').textContent='أُضيف المجلّد. بدأت القراءة…';await api('/api/update',null,{});firstShown=true;pollProgress();show('search');toast('بدأت القراءة؛ ابحث فيما قُرئ')};
async function loadSources(){const r=await api('/api/progress');$('#srclist').innerHTML=r.sources&&r.sources.length?'<b>المجلّداتُ المضافة:</b><br>'+r.sources.map(esc).join('<br>'):''}

// ── مدقّق الإحالات
function vclass(v){v=v||'';if(v.startsWith('مطابق، والصفحة تخالف'))return 'v-warn';if(v.startsWith('مطابق'))return 'v-ok';if(v.startsWith('قريب'))return 'v-warn';
  if(v.startsWith('في كتاب')||v.startsWith('الكتاب ليس'))return 'v-alt';if(v.startsWith('لم يوجد'))return 'v-bad';if(v.startsWith('وُجد'))return 'v-ok';return 'v-gray'}
let AJOB=null,ARES=null;
const adz=$('#adz');
['dragenter','dragover'].forEach(ev=>adz.addEventListener(ev,e=>{e.preventDefault();adz.style.background='var(--mark)'}));
['dragleave','drop'].forEach(ev=>adz.addEventListener(ev,e=>{e.preventDefault();adz.style.background=''}));
adz.addEventListener('drop',e=>{const f=[...e.dataTransfer.files].find(x=>x.name.toLowerCase().endsWith('.docx'));f?auditFile(f):toast('اسحب ملفَّ وورد بامتداد docx')});
$('#apick').onclick=()=>$('#ainp').click();$('#ainp').onchange=e=>e.target.files[0]&&auditFile(e.target.files[0]);
async function auditFile(f){
  if(!PG||!PG.books_total){toast('أضف كتبًا أوّلًا ثمّ دقّق');return}
  $('#ares').innerHTML='';$('#aprog').innerHTML='<div class="wait">الملفُّ يُرفع…</div>';
  const u=await (await fetch('/api/tadqiq/upload?rel='+encodeURIComponent(f.name),{method:'PUT',body:f})).json();
  if(u.error||u.skipped){$('#aprog').innerHTML='<div class="err">تعذّر رفعُ الملفّ.</div>';return}
  const s=await api('/api/tadqiq/start',null,{file:f.name});if(s.error){$('#aprog').innerHTML='<div class="err">'+esc(s.error)+'</div>';return}
  AJOB=s.id;pollAudit();
}
async function pollAudit(){
  const r=await api('/api/tadqiq/job',{id:AJOB});
  if(r.error){$('#aprog').innerHTML='<div class="err">'+esc(r.error)+'</div>';return}
  if(r.state=='error'){$('#aprog').innerHTML='<div class="err">'+esc(r.error)+'</div>';return}
  if(r.state=='running'){const p=r.total?Math.round(100*r.done/r.total):0;
    $('#aprog').innerHTML='<div class="box2">يُدقَّق… '+(r.total?AR(r.done)+' من '+AR(r.total)+' نقلًا':'يُستخرج النصّ')+'<div class="prog"><i style="width:'+p+'%"></i></div></div>';
    setTimeout(pollAudit,1200);return}
  $('#aprog').innerHTML='';ARES=r.result;drawAudit();
}
function drawAudit(filter){
  const R=ARES,items=R.items||[];const counts={};items.forEach(i=>counts[i.verdict]=(counts[i.verdict]||0)+1);
  const chips=Object.entries(counts).map(([k,v])=>'<span class="v '+vclass(k)+'" style="cursor:pointer;margin:2px" data-vf="'+esc(k)+'">'+esc(k)+' '+AR(v)+'</span>').join('');
  const rows=items.map((it,i)=>({it,i})).filter(x=>!filter||x.it.verdict==filter);
  $('#ares').innerHTML='<div class="box2"><b>«'+esc(R.name||'')+'»</b> — '+AR(items.length)+' إحالة<div class="help">'+esc(R.coverage||'')+'</div><div>'+chips+(filter?' <span class="lnk" id="vall">الكلّ</span>':'')+'</div>'+
   '<div class="acts" style="margin-top:6px"><button class="btn" id="axl">صدّر إلى إكسل</button></div></div>'+
   '<div class="box2" style="overflow:auto"><table><thead><tr><th>م</th><th>الحكم</th><th>النقل</th><th>الحاشية</th><th>موضعه في مكتبتك</th><th></th></tr></thead><tbody>'+
   rows.map(({it,i})=>{const f=it.found||{},n=it.nearest||{};const bk=f.book||n.book,pg=f.page||n.page;
     return '<tr><td class="n">'+AR(i+1)+'</td><td><span class="v '+vclass(it.verdict)+'">'+esc(it.verdict)+'</span>'+(it.ocr?'<br><span class="tag ocr">قراءةٌ آليّة</span>':'')+'</td><td>'+esc((it.quote||'').slice(0,220))+((it.quote||'').length>220?' …':'')+(it.diff?'<br><span class="muted" style="font-size:13px">الفروق: '+esc(it.diff)+'</span>':'')+'</td>'+
      '<td>'+esc(it.note&&it.note.text||'')+'</td><td>'+(f.cite?esc(f.cite):(n.near?'<span class="muted">أقربُ ما وُجد: '+esc(String(n.near).slice(0,90))+'</span>':'—'))+'</td>'+
      '<td>'+(bk?'<button class="btn2" data-op="'+bk+','+pg+','+i+'">افتح الصفحة وصورتها</button>':'')+'</td></tr>'}).join('')+'</tbody></table></div>';
  document.querySelectorAll('[data-vf]').forEach(a=>a.onclick=()=>drawAudit(a.dataset.vf));if($('#vall'))$('#vall').onclick=()=>drawAudit();
  document.querySelectorAll('[data-op]').forEach(b=>b.onclick=()=>{const [bk,pg,i]=b.dataset.op.split(',');S.q=(items[+i].quote||'').slice(0,80);S.mode='phrase';readBook(+bk,+pg,'audit')});
  $('#axl').onclick=async()=>{const x=await api('/api/tadqiq/xlsx',{id:AJOB});if(x.error){toast(x.error);return}toast('حُفظ في التنزيلات: '+x.name)};
}
$('#exopen').onclick=async()=>{const b=$('#exbox');if(b.style.display=='block'){b.style.display='none';return}b.style.display='block';EX=await api('/api/exclusions');drawEx()};
let EX=[];
function drawEx(){const f=$('#exf').value.trim();$('#exlist').innerHTML=EX.filter(b=>!f||b.title.includes(f)).map(b=>'<label class="bk"><input type="checkbox" data-eb="'+b.id+'" '+(b.own?'checked':'')+'> <span class="t">'+esc(b.title)+'</span></label>').join('')||'<div class="muted">لا كتبَ.</div>';
  $('#exlist').querySelectorAll('input').forEach(c=>c.onchange=()=>{EX.find(x=>x.id==c.dataset.eb).own=c.checked})}
$('#exf').oninput=drawEx;
$('#exsave').onclick=async()=>{const r=await api('/api/exclusions',null,{ids:EX.filter(x=>x.own).map(x=>x.id)});toast(r.error||'حُفظت ✓')};
async function updCheck(manual){
  const r=await api('/api/update-check',{});
  const res=$('#updres');
  if(!r.ok){if(manual)res.textContent=r.reason||'تعذّر.';return}
  if(!r.newer){if(manual)res.textContent='لديك آخرُ إصدار ('+AR(r.current).replace(/\./g,'٫')+').';return}
  const msg='إصدارٌ جديد من «بُغية» متاح ('+AR(r.latest).replace(/\./g,'٫')+').';
  if(manual)res.textContent=msg;
  const b=$('#updbar');b.style.display='block';
  const news=(r.news||[]).length?' <span class="muted">الجديد فيه: '+r.news.map(esc).join('، ')+'.</span>':'';
  if(r.self){
    b.innerHTML=esc(msg)+news+'<br>يُنزَّل ويُنصَّب وحده، ثمّ يُفتح البرنامج من جديد، وتبقى كتبُك ومسوّداتُك كما هي. <button class="btn" id="updgo">حدّث الآن</button> <button class="btn2" id="updno">لاحقًا</button> <span id="updst"></span>';
    $('#updgo').onclick=()=>selfUpdate();
  }else{
    b.innerHTML=esc(msg)+news+' نزّل ملفَّ التنصيب ثمّ شغّله، فيُنصَّب فوق هذا، وتبقى كتبُك ومكتبتُك كما هي. '+(r.url?'<button class="btn2" id="updget">نزّله</button> ':'')+'<button class="btn2" id="updno">لاحقًا</button>';
    if(r.url)$('#updget').onclick=()=>api('/api/open-update',null,{url:r.url});
  }
  $('#updno').onclick=()=>{b.style.display='none'};
}
// التحديثُ الذاتيّ: تنزيلٌ في الخلفيّة بمقياس، ثمّ مطابقةُ البصمة، ثمّ تنصيبٌ صامتٌ يُغلق البرنامجَ ويفتحه
async function selfUpdate(){
  const st=$('#updst'),go=$('#updgo'),no=$('#updno');go.disabled=true;
  const s=await api('/api/selfupdate/start',null,{});
  if(s.error){st.textContent=s.error;go.disabled=false;return}
  while(true){
    await new Promise(z=>setTimeout(z,700));
    const j=await api('/api/selfupdate/job',{});
    if(j.state=='downloading'){st.textContent=!j.got?'يبدأ التنزيل…':'يُنزَّل… '+(j.total?AR(Math.floor(100*j.got/j.total))+'٪':AR((j.got/1048576).toFixed(1))+' م.ب');continue}
    if(j.state=='error'){st.textContent=j.reason||'تعذّر التحديث.';go.disabled=false;go.textContent='أعد المحاولة';return}
    if(j.state=='ready')break;
  }
  st.textContent='نُزّل الملفّ وطابقت بصمتُه. يُغلق البرنامج الآن ويُفتح من جديد خلال دقيقة…';no.style.display='none';go.style.display='none';
  const i=await api('/api/selfupdate/install',null,{});
  if(i.error){st.textContent=i.error;go.style.display='';go.disabled=false}
}
$('#updchk').onclick=()=>{$('#updres').textContent='…';updCheck(true)};
try{const k='bughya-updchk',t=+localStorage.getItem(k)||0;if(Date.now()-t>864e5){localStorage.setItem(k,Date.now());setTimeout(()=>updCheck(false),4000)}}catch(e){}
const ab=$('#about');$('#abt').onclick=()=>{ab.classList.add('on');$('#abtx').focus()};$('#abtx').onclick=()=>ab.classList.remove('on');
$('#unins').onclick=()=>{$('#uninsq').style.display='block';$('#unins').style.display='none'};
$('#uninsn').onclick=()=>{$('#uninsq').style.display='none';$('#unins').style.display=''};
$('#uninsy').onclick=async()=>{const r=await api('/api/uninstall',null,{});
  if(r.error){toast(r.error);return}$('#uninsq').textContent='يُفتح مُزيلُ التنصيب، وتُغلق «بُغية» الآن…'};
ab.onclick=e=>{if(e.target==ab)ab.classList.remove('on')};document.addEventListener('keydown',e=>{if(e.key=='Escape')ab.classList.remove('on')});
pollProgress();

// ── النسخةُ الاحتياطيّة
function MB(n){return AR(Math.max(1,Math.round((n||0)/1048576)))+' ميغابايت'}
function daysTxt(d){if(d==null)return '';if(d==0)return 'اليوم';if(d==1)return 'أمس';if(d==2)return 'قبل يومين';return 'قبل '+AR(d)+(d%100>=3&&d%100<=10?' أيّام':' يومًا')}
async function loadBackup(){const r=await api('/api/backup/state');if(!r||r.error)return;
  $('#bklast').textContent=r.last?'آخر نسخة: '+daysTxt(r.days)+(r.last_path?' — في: '+r.last_path:''):'لم تصنع نسخةً احتياطيّة بعد.';
  if(r.books_size>0){$('#bkbl').style.display='block';$('#bkbsz').textContent=MB(r.books_size)}
  $('#bkbar').style.display=r.remind?'block':'none'}
async function bkMake(){const b=$('#bkmk');b.disabled=true;$('#bktext').textContent='اختر مكان الحفظ في النافذة التي فُتحت…';
  const r=await api('/api/backup/make',null,{with_books:$('#bkbooks').checked});
  if(r.cancelled||r.error){b.disabled=false;$('#bktext').innerHTML=r.error?'<span class="err">'+esc(r.error)+'</span>':'';return}
  $('#bkbar').style.display='none';$('#bkprog').style.display='block';$('#bkprog i').style.width='0';
  const t=setInterval(async()=>{const j=await api('/api/backup/job');
    if(j.state=='running'){const p=Math.round(100*j.done/(j.total||1));$('#bkprog i').style.width=p+'%';$('#bktext').textContent='تُصنع النسخة… '+AR(p)+'٪ (قد يستغرق ذلك دقيقة، فلا تغلق البرنامج)';return}
    clearInterval(t);$('#bkprog').style.display='none';b.disabled=false;
    if(j.state=='done'){$('#bktext').innerHTML='حُفظت النسخة ('+MB(j.result.size)+') في:<br>'+esc(j.result.path)+
      (j.same_drive?'<br><span class="err">تنبيه: حفظتَها على القرص نفسه الذي عليه البرنامج، فلا تحميك إن تعطّل الجهاز أو هُيِّئ. انسخها إلى ذاكرةٍ محمولة أو إلى Google Drive.</span>':'');loadBackup()}
    else $('#bktext').innerHTML='<span class="err">'+esc(j.error||'تعذّر صنعُ النسخة.')+'</span>'},700)}
$('#bkmk').onclick=bkMake;
$('#bkbarmk').onclick=()=>{show('status');bkMake()};
$('#gobk').onclick=()=>{show('status');setTimeout(()=>$('#bkbox').scrollIntoView({behavior:'smooth',block:'center'}),150)};
$('#bkbarno').onclick=async()=>{$('#bkbar').style.display='none';await api('/api/backup/snooze',null,{})};
const BH=$('#bkhelp');$('#bkhelpo').onclick=()=>{BH.classList.add('on');$('#bkhelpx').focus({preventScroll:true});BH.querySelector('.abox').scrollTop=0};$('#bkhelpx').onclick=()=>BH.classList.remove('on');
const BR=$('#bkrest');
function bkr(h){$('#bkrbody').innerHTML=h;BR.classList.add('on')}
function bkClose(){return '<div style="text-align:left;margin-top:8px"><button class="btn" id="bkrx">إغلاق</button></div>'}
function bkErr(e){bkr('<p class="err">'+esc(e)+'</p>'+bkClose());$('#bkrx').onclick=()=>BR.classList.remove('on')}
async function bkRestore(){const r=await api('/api/backup/pick',null,{});if(r.cancelled)return;if(r.error)return bkErr(r.error);
  const m=r.manifest||{},s=m.summary||{};
  bkr('<h3>استرجاعُ نسخة</h3><p>صُنعت هذه النسخة في '+esc(AR(m.created||''))+'. عددُ كتبها: '+AR(s.books||0)+'، ومسوّداتها: '+AR(s.drafts||0)+(m.with_books?'، ومعها الكتبُ المسحوبة إلى البرنامج':'')+'.</p>'+
    '<p>ستحلّ محلَّ بياناتك الحاليّة في البرنامج. وتُحفظ بياناتُك الحاليّة قبل ذلك في مجلّد «قبل-الاسترجاع» داخل مجلّد بيانات البرنامج. ولا يُمسّ شيءٌ من ملفّات كتبك.</p>'+
    '<div style="text-align:left"><button class="btn" id="bkry">نعم، استرجعها</button> <button class="btn2" id="bkrn">إلغاء</button></div>');
  $('#bkrn').onclick=()=>BR.classList.remove('on');
  $('#bkry').onclick=async()=>{bkr('<p>يُسترجع الآن… لا تغلق البرنامج.</p>');
    const x=await api('/api/backup/restore',null,{path:r.path});if(x.error)return bkErr(x.error);
    if(x.missing_sources&&x.missing_sources.length)bkWhere(x.missing_sources);else bkDone(x.relink)}}
function bkWhere(srcs){
  bkr('<h3>أين كتبك الآن؟</h3><p>اُسترجعت بياناتُك. وكانت كتبُك في:</p><ul>'+srcs.map(x=>'<li><bdi dir="ltr">'+esc(x)+'</bdi></li>').join('')+'</ul>'+
    '<p>ولم أجدها في هذا الموضع على هذا الجهاز. فدُلّني على المجلّد الذي نسختَها إليه، فأتعرّف على كلّ كتابٍ ببصمته، ولا يُقرأ من جديد.</p>'+
    '<div style="text-align:left"><button class="btn" id="bkrl">اختر مجلّد كتبك</button> <button class="btn2" id="bkrk">ليست عندي الآن</button></div>');
  const go=async skip=>{bkr('<p>أتعرّف على كتبك…</p>');const x=await api('/api/backup/relink',null,{skip});
    if(x.cancelled)return bkWhere(srcs);if(x.error)return bkErr(x.error);bkDone(x)};
  $('#bkrl').onclick=()=>go(false);$('#bkrk').onclick=()=>go(true)}
function bkDone(x){let h='<h3>اكتمل الاسترجاع</h3>';
  if(x){h+='<p>كتبُك: '+AR(x.total)+'، عرفتُ منها '+AR(x.total-x.missing)+'.</p>';
    if(x.missing)h+='<p>ولم أجد '+AR(x.missing)+' منها، فتبقى نصوصُها محفوظة، وتعود إليها متى أضفتَ مجلّدها من «أضف كتبًا»:</p><ul>'+
      x.missing_titles.slice(0,10).map(t=>'<li>'+esc(t)+'</li>').join('')+(x.missing>10?'<li>وغيرُها ('+AR(x.missing-10)+')</li>':'')+'</ul>'}
  h+='<div style="text-align:left"><button class="btn" id="bkrok">تمّ</button></div>';bkr(h);$('#bkrok').onclick=()=>location.reload()}
$('#bkrs').onclick=bkRestore;$('#wrest').onclick=bkRestore;
setTimeout(loadBackup,6000);
</script><script>Object.entries({books:'كتبي',audit:'مدقّق الإحالات',draft:'المسودة',jiwar:'ألفاظٌ مجاورة',groups:'مجموعات الألفاظ',wasla:'وصلة Claude',status:'حال المكتبة'}).forEach(([k,t])=>{const s=document.getElementById('p-'+k);if(!s)return;const h=document.createElement('h2');h.className='ptl';h.textContent=t;(s.querySelector('.wrap')||s).prepend(h)});{const p=$('#p-books .ptl'),h=$('.bhead');if(p&&h)h.prepend(p)}</script>
</body></html>"""


if __name__ == "__main__":
    sys.exit(main())
