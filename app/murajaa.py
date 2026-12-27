"""القراءةُ على مرحلتين: قارئُ ويندوز السريعُ أوّلًا، ثمّ «ورقة» يعيد قراءةَ الصفحات المصوَّرة صفحةً صفحة، والجهازُ متروك.

- اختياريّة، ومطفأةٌ حتّى يفعّلها المستخدم من «حال المكتبة» (config.json: murajaa).
- لا تعمل إلّا والبرنامجُ مفتوح، ولم يُمسّ الجهازُ منذ دقيقتين، وهو موصولٌ بالكهرباء، ولا قراءةَ جارية. فإن عاد المستخدم وقفت
  بعد الصفحة التي هي فيها، وخرجت من الذاكرة، وتُستأنف من حيث بلغت.
- لا يُستبدل نصُّ الصفحة إلّا إن كانت قراءةُ «ورقة» لا تقلّ عن الأولى: كلماتُها في قاموس الشيوع أشيع، ولم يسقط منها كلام.
  قيس على ٢٣ صفحةً مصحَّحة: أصاب الترجيحُ في ٢١، وخسر في اثنتين نحو ثلاث كلماتٍ من المئة.
- ولا تُمسّ صفحةٌ للمستخدم فيها عمل (تصحيحٌ أو فائدة)، ولا كتابٌ قُرئ بـ«ورقة» أصلًا.

pages.read2: ما انتهت إليه الصفحة: waraqa (استُبدل نصُّها) · keep (بقي نصُّها الأوّل).
"""
import argparse
import os
import subprocess
import sys
import threading
import time

import common
import store

IDLE_START, IDLE_STOP = 120, 5       # ثوانٍ: يبدأ بعد هذا السكون، ويقف إن كان آخرُ لمسةٍ أقربَ من هذا
KEEP_WORDS = 0.95                    # أقلُّ ما تبلغه كلماتُ القراءة الثانية من كلمات الأولى
WHERE = ("p.method = 'ocr' AND p.read2 IS NULL AND b.state = 'done' AND b.unit = 'صفحة' AND b.reader IS NULL "
         "AND b.kind IN ('pdf', 'image')")
_child = [None]
_seen = [0.0]


def enabled() -> bool:
    return bool(common.load_config().get("murajaa"))


def idle() -> float:
    """كم ثانيةً مضت منذ آخر لمسةٍ للفأرة أو لوحة المفاتيح."""
    if sys.platform != "win32":
        return 0.0
    import ctypes

    class Last(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint), ("t", ctypes.c_uint)]
    x = Last(8, 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - x.t) & 0xFFFFFFFF) / 1000


def plugged() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    b = (ctypes.c_ubyte * 12)()
    return not ctypes.windll.kernel32.GetSystemPowerStatus(b) or b[0] != 0


def score(text: str) -> tuple:
    """(عددُ الكلمات، متوسّطُ شيوعها في القاموس)."""
    import arabic
    from readers import kalimat
    k = kalimat.load()
    ws = [w for w in (kalimat.bare(x) for x in arabic.clean_raw(text or "").split()) if len(w) > 1]
    return len(ws), sum(map(k.weight, ws)) / len(ws) if k and ws else 0.0


def better(old: str, new: str) -> bool:
    from readers import kalimat
    a, b = score(old), score(new)
    if a[0] and kalimat.load() is None:       # لا قاموسَ يُرجَّح به: تبقى القراءةُ الأولى
        return False
    return b[0] > 0 and b[0] >= KEEP_WORDS * a[0] and (b[1] >= a[1] or not a[0])


def _busy(pid: int) -> bool:
    """أصاحبُ الجهاز عليه، أو في الجهاز ما يمنع؟"""
    import maktaba
    gap, _seen[0] = time.time() - (_seen[0] or time.time()), time.time()      # لمسةٌ وقعت أثناء قراءة الصفحة تُحسب أيضًا
    return idle() < max(IDLE_STOP, gap) or not plugged() or not enabled() or not maktaba.pid_alive(pid) or maktaba.running() is not None


def work(con, busy, limit: int = 0) -> int:
    """يراجع الصفحات حتّى تنتهي أو يصير busy() صحيحًا؛ ويعيد عددَ ما نُظر فيه."""
    import fawaid
    import maktaba
    import pathlib
    import tashih
    from readers import open_book
    from readers.ocr import engine
    done = 0
    books = con.execute("SELECT b.*, COUNT(*) AS left FROM pages p JOIN books b ON b.id = p.book_id WHERE %s "
                        "GROUP BY b.id ORDER BY left" % WHERE).fetchall()
    for b in books:
        if busy():
            break
        ocr = engine("waraqa")
        if not ocr.ok:
            raise RuntimeError(ocr.reason)
        ids = [r[0] for r in con.execute("SELECT p.id FROM pages p JOIN books b ON b.id = p.book_id WHERE b.id = ? AND %s ORDER BY p.n"
                                         % WHERE, (b["id"],))]
        try:
            book = open_book(pathlib.Path(b["path"]), ocr)
        except Exception as e:          # ملفٌّ غاب أو تعذّر: تبقى قراءتُه الأولى
            if not os.path.exists(b["path"]):       # قرصٌ خارجيٌّ مفصولٌ مثلًا: يُراجَع حين يعود
                continue
            maktaba.log("تعذّرت مراجعةُ %s: %r" % (b["path"], e))
            con.executemany("UPDATE pages SET read2 = 'keep' WHERE id = ?", [(i,) for i in ids])
            con.commit()
            continue
        try:
            book.force_ocr = True
            mine = fawaid.pages_of(tashih.key_of(b))
            for pid in ids:
                if busy() or (limit and done >= limit):
                    break
                p = con.execute("SELECT * FROM pages WHERE id = ?", (pid,)).fetchone()
                if p is None:
                    continue
                verdict, new = "keep", None
                if p["n"] not in mine and not tashih.page(b, p["n"]):
                    try:
                        new = book.read(p["n"] - 1)
                    except Exception as e:          # صفحةٌ واحدةٌ معيبة لا توقف المراجعةَ كلَّها
                        if not os.path.exists(b["path"]):
                            break
                        maktaba.log("تعذّرت مراجعةُ صفحة %s من %s: %r" % (p["n"], b["path"], e))
                    if new and new["method"] == "ocr" and better("%s\n%s" % (p["body"], p["foot"]), "%s\n%s" % (new["body"], new["foot"])) \
                            and not tashih.page(b, p["n"]):
                        verdict = "waraqa"
                if verdict == "waraqa":
                    pid = store.add_page(con, b["id"], p["n"], new["printed"] or p["printed"], "ocr", new["conf"], new["head"], new["body"],
                                         new["foot"], new["boxes"], p["vol"], new.get("catch"))
                con.execute("UPDATE pages SET read2 = ? WHERE id = ?", (verdict, pid))
                con.commit()
                done += 1
        finally:
            book.close()
        con.execute("UPDATE books SET printed_pages = ? WHERE id = ?", (maktaba.fix_printed(con, b["id"]), b["id"]))
        con.commit()
        if limit and done >= limit:
            break
    return done


def state() -> dict:
    from readers import waraqa_ocr
    why = waraqa_ocr.missing()
    con = store.connect(readonly=True)
    try:
        left = con.execute("SELECT COUNT(*) FROM pages p JOIN books b ON b.id = p.book_id WHERE " + WHERE).fetchone()[0]
        c = {r[0]: r[1] for r in con.execute("SELECT read2, COUNT(*) FROM pages WHERE read2 IS NOT NULL GROUP BY read2")}
    finally:
        con.close()
    return {"ok": not why, "reason": why, "on": enabled(), "running": _child[0] is not None and _child[0].poll() is None,
            "left": left, "better": c.get("waraqa", 0), "kept": c.get("keep", 0), "plugged": plugged()}


def switch(on: bool) -> dict:
    cfg = common.load_config()
    cfg["murajaa"] = bool(on)
    common.save_config(cfg)
    if not on:
        halt()
    return state()


def halt() -> None:
    """يوقف المراجعةَ الجارية (الكتابةُ في المخزن صفحةً صفحة، فلا يَضيع إلّا الصفحةُ التي هي فيها)."""
    p, _child[0] = _child[0], None
    if p is not None and p.poll() is None:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            pass


def watch(every: int = 20) -> None:
    """في عمليّة البرنامج: يشغّل المراجعةَ متى سكن الجهاز، في عمليّةٍ مستقلّة تنتهي وحدها."""
    import atexit
    import maktaba
    atexit.register(halt)

    def loop():
        rest = 0
        while True:
            time.sleep(every)
            try:
                if time.time() < rest or not enabled() or idle() < IDLE_START or not plugged() or maktaba.running():
                    continue
                p = _child[0]
                if p is not None and p.poll() is None:
                    continue
                if p is not None and p.returncode == 3:       # لم يبقَ شيء، أو تعذّر: يُنظر بعد نصف ساعة
                    _child[0], rest = None, time.time() + 1800
                    continue
                _child[0] = subprocess.Popen(common.tool_cmd("murajaa", "--parent", os.getpid()), cwd=str(common.APP), stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             creationflags=0x08000040 if common.IS_WIN else 0)
            except Exception:
                rest = time.time() + 600
    threading.Thread(target=loop, daemon=True).start()


def main() -> int:
    common.setup_io()
    ap = argparse.ArgumentParser(prog="murajaa.py", description="مراجعةُ الصفحات المصوَّرة بقارئ «ورقة» والجهازُ متروك")
    ap.add_argument("--parent", type=int, required=True)
    a = ap.parse_args()
    import maktaba
    con = store.connect()
    try:
        done = work(con, lambda: _busy(a.parent))
        left = con.execute("SELECT 1 FROM pages p JOIN books b ON b.id = p.book_id WHERE %s LIMIT 1" % WHERE).fetchone()
        return 0 if left and (done or _busy(a.parent)) else 3       # بقي ما غاب ملفُّه وحده: يُنظر بعد نصف ساعة
    except Exception as e:
        maktaba.log("توقّفت مراجعةُ «ورقة»: %r" % e)
        return 3
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
