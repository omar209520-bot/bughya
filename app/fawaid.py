"""كنّاشُ الفوائد: ما ظلّله الباحثُ في كتبه وعلّق عليه، في ملفٍّ مستقلّ (fawaid.json)، ولا يُمسّ نصُّ الكتاب.

الفائدة: نقلٌ من صفحةٍ بعزوه، ولونُه (وللّون معنًى يسمّيه الباحث: دليل، قول…)، وتعليقُه، وموضوعُها. والتظليلُ وحده فائدةٌ
بلا تعليقٍ ولا موضوع. والكتابُ يُعرف ببصمة ملفّه (كالتصحيحات)، فتبقى فوائدُه إن نُقل أو أُعيدت قراءته، وموضعُ النقل
في صفحته يُطلب بلفظه (at: رقمُ أوّل كلمةٍ منه، للترجيح إن تكرّر اللفظ في الصفحة).

  id · fp · b · n · layer (متن|حاشية) · at · text · color · note · topic · cite · vol · printed · unit · method · imgok · fixes
  · verdict · vnote · when
"""
import json
import threading
import time
import uuid

import common
import musawwada

FILE = common.DATA / "fawaid.json"
COLORS = {"a": "دليل", "b": "قول", "c": "اعتراض", "d": "للمراجعة"}
NOTE_MAX = 20000
_lock = threading.Lock()


def load() -> dict:
    try:                          # ملفٌّ لا يُفتح الآن يُرفع خطؤه، ولا يُعدّ فارغًا فيُكتب فوقه
        d = json.loads(FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        d = {}
    except ValueError:            # ملفٌّ تالف: يُنحّى باسمٍ آخر ولا يُمحى
        FILE.replace(FILE.with_name("fawaid-تالف-%d.json" % time.time()))
        d = {}
    d = d if isinstance(d, dict) else {}
    names = d.get("colors") if isinstance(d.get("colors"), dict) else {}
    return {"items": [x for x in d.get("items") or [] if isinstance(x, dict) and x.get("id")],
            "topics": [str(t) for t in d.get("topics") or [] if str(t).strip()],
            "colors": {k: str(names.get(k) or v)[:30] for k, v in COLORS.items()}}


def view() -> dict:
    """الفوائدُ بأرقام كتبها الآن (قد يتغيّر الرقمُ إن أُخرج الكتاب ثمّ أُعيد)، وما غاب كتابُه يبقى بنصّه وعزوه."""
    import store
    d = load()
    con = store.connect(readonly=True)
    try:
        now = {(r["fingerprint"] or "path:" + (r["path"] or "")): r["id"] for r in
               con.execute("SELECT id, fingerprint, path FROM books WHERE state NOT IN ('missing', 'duplicate')")}
    finally:
        con.close()
    for x in d["items"]:
        x["b"] = now.get(x.get("fp")) or 0
    return d


def pages_of(fp: str) -> set:
    return {x.get("n") for x in load()["items"] if x.get("fp") == fp}


def save(body: dict) -> dict:
    """يحفظ فائدةً جديدة أو يعدّل محفوظة (id). ولا يُعدَّل نقلُها ولا عزوُها بعد الحفظ، بل لونُها وتعليقُها وموضوعُها."""
    import store
    import tashih
    color = body.get("color")
    note = str(body.get("note") or "").strip()[:NOTE_MAX]
    topic = " ".join(str(body.get("topic") or "").split())[:80]
    with _lock:
        d = load()
        old = next((x for x in d["items"] if x["id"] == body.get("id")), None) if body.get("id") else None
        if body.get("id") and old is None:
            return {"error": "لم أجد هذه الفائدة؛ لعلّها حُذفت."}
        if old:
            if "note" in body:
                old["note"] = note
            if "topic" in body:
                old["topic"] = topic
            if color in COLORS:
                old["color"] = color
            it = old
        else:
            src = musawwada._clean_item(dict(body, kind="quote", id=None))
            if not src or not src.get("b") or not src.get("n"):
                return {"error": "حدّد نصًّا من صفحة الكتاب أوّلًا."}
            con = store.connect(readonly=True)
            try:
                b = store.book(con, src["b"])
            finally:
                con.close()
            if b is None:
                return {"error": "لا كتابَ بهذا الرقم."}
            src.update(musawwada.check(src))
            src.pop("closest", None)
            src.pop("kind", None)
            try:
                at = int(body.get("at"))
            except (TypeError, ValueError):
                at = 0
            it = dict(src, id=uuid.uuid4().hex[:10], fp=tashih.key_of(b), at=at, color=color if color in COLORS else "a",
                      note=note, topic=topic, when=common.now())
            d["items"].append(it)
        if topic and topic not in d["topics"]:
            d["topics"].append(topic)
        common.write_json(FILE, d)
    return {"ok": True, "item": it}


def remove(body: dict) -> dict:
    """يحذف فائدةً ويعيدها كاملةً (ليُتراجع عن حذفها بـrestore)."""
    with _lock:
        d = load()
        gone = next((x for x in d["items"] if x["id"] == body.get("id")), None)
        if gone:
            d["items"].remove(gone)
            common.write_json(FILE, d)
    return {"ok": True, "item": gone}


def restore(body: dict) -> dict:
    it = body.get("item")
    if not isinstance(it, dict) or not it.get("id") or not it.get("text"):
        return {"error": "لا شيءَ يُستعاد."}
    with _lock:
        d = load()
        if all(x["id"] != it["id"] for x in d["items"]):
            d["items"].append(it)
            common.write_json(FILE, d)
    return {"ok": True}


def names(body: dict) -> dict:
    """أسماءُ الألوان، وإعادةُ تسمية موضوعٍ أو حذفُه (وتبقى فوائدُه بلا موضوع)."""
    with _lock:
        d = load()
        for k, v in (body.get("colors") or {}).items():
            if k in COLORS and str(v).strip():
                d["colors"][k] = " ".join(str(v).split())[:30]
        old, new = str(body.get("topic") or ""), " ".join(str(body.get("to") or "").split())[:80]
        if body.get("add"):
            new = " ".join(str(body["add"]).split())[:80]
            if new and new not in d["topics"]:
                d["topics"].append(new)
        elif old:
            d["topics"] = [t for t in dict.fromkeys(new if t == old else t for t in d["topics"]) if t]
            for x in d["items"]:
                if x.get("topic") == old:
                    x["topic"] = new
        common.write_json(FILE, d)
    return {"ok": True}


def docx(body: dict) -> dict:
    """الفوائدُ المعروضة (ids بترتيبها) ملفَّ وورد: تحت كلّ موضوعٍ فوائدُه، والعزوُ في الحواشي، والتعليقُ فقرةٌ مستقلّةٌ معلَّمة."""
    d = load()
    by = {x["id"]: x for x in d["items"]}
    items = [by[i] for i in body.get("ids") or [] if i in by]
    if not items:
        return {"error": "لا فوائدَ تُصدَّر."}
    order = [*d["topics"], ""]
    items.sort(key=lambda x: order.index(x.get("topic") or "") if (x.get("topic") or "") in order else len(order))
    paras, last = [], None
    many = len({x.get("topic") or "" for x in items}) > 1 or bool(items[0].get("topic"))
    for x in items:
        t = x.get("topic") or ""
        if many and t != last:
            paras.append({"t": "h", "c": [t or "بلا موضوع"]})
            last = t
        paras.append({"t": "p", "c": ["[%s] " % d["colors"].get(x.get("color"), ""), {"q": x["id"]}]})
        paras += [{"t": "p", "c": ["تعليقي: " + ln if i == 0 else ln]}
                  for i, ln in enumerate(s for s in (x.get("note") or "").splitlines() if s.strip())]
    path = musawwada.out_path("الفوائد", ".docx", "")
    path.write_bytes(musawwada.docx_bytes({"id": "f", "name": "الفوائد", "body": paras,
                                           "items": [dict(x, kind="quote") for x in items]}))
    return {"name": path.name, "path": str(path)}
