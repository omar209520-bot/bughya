#!/usr/bin/env python3
"""الفحصُ الذاتيّ لبُغية: هل يقرأ المحرّكُ الكتبَ ويبحث فيها ويقابل النقولَ ويدقّق إحالاتِ فصلٍ على هذا الجهاز؟

يعمل في مجلّد بياناتٍ مؤقّت (لا يمسّ مكتبةَ المستخدم)، ويصنع ملفّاتِ تجربةٍ صغيرة (نصٌّ بترميزين، ووورد بحاشية،
وصفحةُ ويب، وبي دي إف)، ويطبع سطرًا لكلّ فحص. والقراءةُ الآليّة فحصٌ ثانويّ: غيابُها لا يُفشل الفحص
(الكتبُ التي فيها نصٌّ تُقرأ بدونها). وملفّاتُ التجربة تُحذف بعد الفحص.

    .venv\\Scripts\\python.exe selftest.py
"""
import os
import pathlib
import shutil
import sys
import tempfile
import zipfile

TMP = pathlib.Path(tempfile.mkdtemp(prefix="bughya-selftest-"))
os.environ["BUGHYA_HOME"] = str(TMP / "home")      # قبل استيراد common
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "app"))

SENT = "قال المؤلف في باب الطهارة إن الماء طهور لا ينجسه شيء"
FOOT = "هذه حاشية التجربة"
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def make_docx(path: pathlib.Path, paras, notes=None) -> None:
    body = "".join('<w:p><w:r><w:t>%s</w:t></w:r>%s</w:p>' % (t, '<w:r><w:footnoteReference w:id="%s"/></w:r>' % r if r else "")
                   for t, r in paras)
    foot = "".join('<w:footnote w:id="%s"><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:footnote>' % (k, v)
                   for k, v in (notes or {}).items())
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document %s><w:body>%s</w:body></w:document>' % (W, body))
        z.writestr("word/footnotes.xml", '<?xml version="1.0" encoding="UTF-8"?><w:footnotes %s>%s</w:footnotes>' % (W, foot))


def main() -> int:
    results, core_ok = [], True

    def report(ok: bool, name: str, why: str = "", core: bool = True) -> None:
        nonlocal core_ok
        results.append(ok)
        if core and not ok:
            core_ok = False
        print(("✓ " if ok else ("✗ " if core else "⚠ ")) + name + ("" if ok else " — " + why))

    try:
        import arabic
        ok = (arabic.normalize("الصَّلَاةُ عِمَادُ الدِّينِ") == "الصلاه عماد الدين"
              and "والصلاه" in arabic.variants("الصلاه") and arabic.rasm("فهرس") == arabic.rasm("قهرس"))
        report(ok, "التطبيعُ العربيّ والسوابقُ والرسمُ المجرّد")

        import common
        report(str(common.STORE_DIR).startswith(str(TMP)), "بياناتُ المستخدم في مجلّدها الخاصّ لا في مجلّد البرنامج",
               str(common.STORE_DIR))
        books = TMP / "كتب"
        books.mkdir()
        (books / "نص يونيكود.txt").write_text(SENT + "\n\nفقرةٌ أخرى", encoding="utf-8")
        (books / "نص ويندوز.txt").write_bytes(("باب الصلاة: " + SENT).encode("cp1256"))
        make_docx(books / "ملف وورد.docx", [(SENT, "1"), ("فقرةٌ ثانية للتجربة", None)], {"1": FOOT})
        (books / "صفحة.html").write_text("<html><head><title>تجربة</title></head><body><p>%s</p></body></html>" % SENT,
                                         encoding="utf-8")
        try:
            import pymupdf
            d = pymupdf.open()
            d.new_page().insert_text((72, 300), "Bughya selftest 2026 page one: reading and searching")
            d.save(str(books / "latin.pdf"))
            report(True, "مكتبةُ قراءة بي دي إف")
        except Exception as e:
            report(False, "مكتبةُ قراءة بي دي إف", str(e))
        try:
            import openpyxl  # noqa: F401
            report(True, "مكتبةُ إكسل")
        except Exception as e:
            report(False, "مكتبةُ إكسل", str(e))

        import maktaba
        import store
        common.save_config({"sources": [str(books)]})
        con = store.connect()
        maktaba.sync(con)
        for b in con.execute("SELECT * FROM books WHERE state='pending'").fetchall():
            maktaba.read_book(con, b, None)
        states = {pathlib.Path(r["path"]).name: r["state"] for r in con.execute("SELECT path, state FROM books")}
        report(all(v == "done" for v in states.values()) and len(states) == 5,
               "قراءةُ الصيغ (نصٌّ بترميزين، ووورد، وويب، وبي دي إف)", str(states))

        # تكرارُ الكتاب: الملفُّ نفسُه في موضعٍ آخر نسخةٌ مكرَّرة لا تُقرأ، والعنوانُ نفسُه بملفٍّ آخر تنبيهٌ ظنّيّ
        import json
        import shutil
        nus = books / "نسخ"
        nus.mkdir()
        shutil.copy(books / "ملف وورد.docx", nus / "ملف وورد - نسخة.docx")      # الملفُّ نفسُه
        make_docx(nus / "ملف وورد.docx", [("نصٌّ آخرُ في ملفٍّ عنوانُه كعنوانه", None)])   # العنوانُ نفسُه
        maktaba.sync(con)
        dup = con.execute("SELECT state, hints FROM books WHERE path LIKE '%- نسخة%'").fetchone()
        report(bool(dup) and dup["state"] == "duplicate" and "dup" in json.loads(dup["hints"] or "{}"),
               "النسخةُ المكرَّرة لا تُقرأ ثانيةً", str(dict(dup) if dup else None))
        sim = con.execute("SELECT state, hints FROM books WHERE path LIKE '%نسخ%' AND path NOT LIKE '%- نسخة%'"
                          ).fetchone()
        report(bool(sim) and sim["state"] == "pending" and "similar" in json.loads(sim["hints"] or "{}"),
               "المشابهُ عنوانُه يُنبَّه عليه ولا يُمنع من القراءة", str(dict(sim) if sim else None))

        import bahth
        expr, seqs = bahth.build("phrase", bahth.query_tokens("الماء طهور"), False, False)
        hits = bahth.search(con, expr, seqs, False)
        n = len({h["row"]["book_id"] for h in hits})
        report(n == 4, "البحثُ بعبارة في مخزن النصّ", "وُجدت في %d كتب" % n)
        expr, seqs = bahth.build("phrase", bahth.query_tokens("الصلاة"), False, False)
        report(bool(bahth.search(con, expr, seqs, False)), "البحثُ بالسوابق (الصلاة ← «باب الصلاة»)")
        expr, seqs = bahth.build("phrase", bahth.query_tokens("حاشية التجربة"), False, False)
        report(any(h["layer"] == 1 for h in bahth.search(con, expr, seqs, False)), "الحاشيةُ طبقةٌ منفصلة (وورد)")

        import bawwaba
        bid = con.execute("SELECT id FROM books WHERE path LIKE ?", ("%يونيكود%",)).fetchone()[0]
        v1 = bawwaba.verify(con, bid, 1, "إن الماء طهور لا ينجسه شيء")
        v2 = bawwaba.verify(con, bid, 1, "إن الماء نجس")
        report(v1["verdict"] == bawwaba.VERDICTS[0] and v2["verdict"] == bawwaba.VERDICTS[4], "بوّابةُ النقل",
               "%s / %s" % (v1["verdict"], v2["verdict"]))
        con.close()

        # تعليمُ المشكوك فيه بالسياق: «فال» يعرفها القاموس، لكنّها قبل «الله» غريبة، و«قال الله» متكرّرة
        import lexicon
        import wajiha
        con4 = store.connect()
        lexicon.build(con4)
        con4.close()
        m = lexicon.marks("فال الله سبحانه ززززز".split())
        row = wajiha._align("فال الله", [], True)[0]
        report(lexicon.PAIRS.is_file() and m == [2, 0, 0, 1] and lexicon.marks("قال الله".split()) == [0, 0]
               and lexicon.doubt("فال", None, "الله") and not lexicon.doubt("فال")
               and row[0]["d"] and row[0]["c"] and not row[1]["d"],
               "الكلمةُ المعروفة الغريبةُ بين جارتيها تُعلَّم بالسياق", "%s %s" % (m, row))
        report(row[0].get("a") == "قال" and row[0].get("with") == "الله" and "a" not in row[1]
               and lexicon.suggest("فالَ:", (0, "ق", "بعد")) == "قالَ:",
               "اقتراحُ القاموس للكلمة الغريبة يصل إلى الصفحة بحروف الكلمة كما قُرئت", str(row))

        # تصحيحُ المستخدم يُحفظ منفصلًا (tashih)، ولا يمسّ نصَّ الكتاب، وتقابل به البوّابةُ النقلَ في المسودة
        import musawwada
        import tashih
        con5 = store.connect(readonly=True)
        bk = con5.execute("SELECT * FROM books WHERE state = 'done' AND kind = 'txt' ORDER BY id LIMIT 1").fetchone()
        pg = store.page(con5, bk["id"], 1)
        con5.close()
        ws_ = pg["body"].split()
        k = next(i for i in range(2, len(ws_) - 2) if len(ws_[i]) >= 3 and ws_[i].isalpha())
        orig = ws_[k]
        r1 = wajiha.api_fix({"b": bk["id"], "n": 1, "layer": "body", "i": k, "orig": orig, "kind": "fix", "fixed": "مصحَّحة"})
        bad = wajiha.api_fix({"b": bk["id"], "n": 1, "layer": "body", "i": k, "orig": "كلمةٌليستفيالصفحة", "kind": "ok"})
        flat = [{"t": t} for t in ws_]
        stale = tashih.apply(flat, tashih.page(bk, 1), "body")
        con5 = store.connect(readonly=True)
        same = store.page(con5, bk["id"], 1)["body"] == pg["body"]
        con5.close()
        quote = " ".join(ws_[k - 2:k] + ["مصحَّحة"] + ws_[k + 1:k + 3])
        with_fix = musawwada.check({"b": bk["id"], "n": 1, "text": quote, "fixes": [{"o": orig, "x": "مصحَّحة"}]})
        without = musawwada.check({"b": bk["id"], "n": 1, "text": quote})
        undo = wajiha.api_fix({"b": bk["id"], "n": 1, "layer": "body", "i": k, "orig": orig, "undo": 1})
        report(r1.get("ok") and "error" in bad and flat[k].get("x") == "مصحَّحة" and not stale and same
               and with_fix["verdict"].startswith("مطابق") and "بتصحيحك" in with_fix["vnote"]
               and without["verdict"] == "غيرُ مطابق" and undo.get("ok") and not tashih.page(bk, 1)
               and tashih.PATH.parent == common.DATA,
               "تصحيحُ الكلمة يُحفظ منفصلًا ولا يمسّ نصَّ الكتاب، والبوّابةُ تقابل به",
               "%s %s %s %s %s" % (r1, bad, flat[k], with_fix, without))

        # وصلة Claude: الملفُّ المرفق سليمٌ، ولا يُفتح وClaude مفتوح
        import wasla
        with zipfile.ZipFile(wasla.FILE) as z:
            names, whole = set(z.namelist()), z.testzip() is None
        was, wasla.running = wasla.running, lambda: True
        try:
            held = wasla.open_({})
        finally:
            wasla.running = was
        report(whole and {"manifest.json", "server/index.js"} <= names and held == {"running": True},
           "ملفُّ وصلة Claude سليم، ولا يُفتح ما دام Claude مفتوحًا", "%s %s" % (names, held))

        # الفوائد: ملفٌّ مستقلّ، بعزوها وحكمها، ولا يتغيّر نقلُها بعد الحفظ
        import fawaid
        import nuskha
        f1 = fawaid.save({"b": bk["id"], "n": 1, "text": " ".join(ws_[:4]), "layer": "متن", "cite": "«كتاب» ص١", "unit": "صفحة",
                          "printed": "1", "color": "c", "note": "تعليقٌ للتجربة", "topic": " باب  الطهارة "})
        fid = (f1.get("item") or {}).get("id")
        fawaid.save({"id": fid, "color": "d", "text": "نصٌّ آخر"})
        fawaid.names({"topic": "باب الطهارة", "to": "الطهارة", "colors": {"d": "مراجعة"}})
        v = fawaid.view()
        it = v["items"][0]
        out_dir, musawwada.out_path = musawwada.out_path, lambda name, ext, prefix="": TMP / (prefix + name + ext)
        try:
            dx = fawaid.docx({"ids": [fid]})
        finally:
            musawwada.out_path = out_dir
        with zipfile.ZipFile(dx["path"]) as z:
            dxt = z.read("word/document.xml").decode("utf-8")
        gone = fawaid.remove({"id": fid})
        empty = not fawaid.load()["items"]
        fawaid.restore({"item": gone["item"]})
        report(it["verdict"].startswith("مطابق") and it["color"] == "d" and it["text"] == " ".join(ws_[:4]) and it["b"] == bk["id"]
               and it["topic"] == "الطهارة" and v["topics"] == ["الطهارة"] and v["colors"]["d"] == "مراجعة"
               and "تعليقٌ للتجربة" in dxt and it["text"] in dxt and empty and fawaid.load()["items"] and fawaid.pages_of(it["fp"]) == {1}
               and any(rel == "fawaid.json" for _, rel in nuskha.files()),
               "الفائدةُ تُحفظ بعزوها ولونها وموضوعها، وتُصدَّر وتُحذف وتُستعاد، وتدخل النسخةَ الاحتياطيّة", str(it))

        # المراجعةُ بـ«ورقة»: تُبدَّل الصفحةُ إن كانت القراءةُ الثانية أرجح، وتبقى إن كانت أسوأ أو كان للباحث فيها عمل
        import murajaa
        import readers
        import readers.ocr
        GOOD, BAD = SENT + " وقال المصنف في الباب الثاني", "فال المولف فى ناب الطهاره ان المآ طهور لا ينحسه شى وفال المصتف فى الياب التاني"
        con5 = store.connect()
        rid = con5.execute("INSERT INTO books(path, kind, unit, state, fingerprint, pages) VALUES ('x.pdf', 'pdf', 'صفحة', 'done', 'fpx', 4)").lastrowid
        for n, t in enumerate((BAD, GOOD, BAD, GOOD), 1):
            store.add_page(con5, rid, n, None, "ocr", None, "", t, "")
        con5.commit()
        d = fawaid.load()
        d["items"].append({"id": "z", "fp": "fpx", "n": 3, "text": "س"})
        common.write_json(fawaid.FILE, d)
        second = [GOOD, BAD, GOOD, " ".join(GOOD.split()[:6])]          # الرابعةُ سقط منها كلام

        class Fake:
            ok, reason = True, ""
            def read(self, i):
                return readers.make_page(i + 1, body=second[i], method="ocr")
            def close(self):
                pass
        keep_ = readers.open_book, readers.ocr.engine
        readers.open_book, readers.ocr.engine = (lambda path, ocr=None: Fake()), (lambda name=None: Fake())
        try:
            stopped = murajaa.work(con5, lambda: True)
            readers.open_book = lambda path, ocr=None: (_ for _ in ()).throw(OSError("غائب"))       # القرصُ مفصول
            away = murajaa.work(con5, lambda: False) == 0
            readers.open_book = lambda path, ocr=None: Fake()
            seen = murajaa.work(con5, lambda: False)
        finally:
            readers.open_book, readers.ocr.engine = keep_
        got = [(r["body"], r["read2"]) for r in con5.execute("SELECT body, read2 FROM pages WHERE book_id = ? ORDER BY n", (rid,))]
        report(stopped == 0 and away and seen == 4 and got == [(GOOD, "waraqa"), (GOOD, "keep"), (BAD, "keep"), (GOOD, "keep")] and not murajaa.enabled(),
               "مراجعةُ «ورقة» تبدّل الأضعفَ وحده، ولا تمسّ صفحةً فيها فائدة، وهي مطفأةٌ حتّى تُفعَّل", "%s %s %s" % (stopped, seen, [g[1] for g in got]))
        store.delete_book_pages(con5, rid)
        con5.execute("DELETE FROM books WHERE id = ?", (rid,))
        con5.commit()
        con5.close()
        # ملفٌّ تالف لا يُكتب فوقه
        fawaid.FILE.write_text('{"items": [', encoding="utf-8")
        blank = fawaid.load()["items"] == []
        kept_ = [x for x in common.DATA.glob("fawaid-تالف-*.json") if x.read_text(encoding="utf-8") == '{"items": [']
        report(blank and len(kept_) == 1, "ملفُّ الفوائد إن تلف نُحّي ولم يُمحَ")
        common.write_json(fawaid.FILE, {})
        ok_ = wajiha._stand({"b": bk["id"], "n": 7}).get("ok") and next(x for x in wajiha.api_books({}) if x["id"] == bk["id"])["stand"] == 7
        wajiha._stand({"b": bk["id"], "n": 1})
        report(ok_ and not wajiha._stand(), "موضعُ الوقوف يُحفظ لكلّ كتابٍ ويُنسى بالرجوع إلى أوّله")
        lexicon.PAIRS.unlink()
        m = lexicon.marks("فال الله سبحانه ززززز".split())
        report(m == [0, 0, 0, 1] and not lexicon.doubt("فال", None, "الله"),
               "القاموسُ القديم بلا فهرس أزواج يعلّم كما كان", str(m))

        import tadqiq
        chap = TMP / "فصل.docx"
        make_docx(chap, [("قال المؤلف: «إن الماء طهور لا ينجسه شيء»", "1"),
                         ("وقال: «نصٌّ مختلقٌ لا وجود له في أيّ كتابٍ من كتب هذه التجربة أبدًا ولا في غيرها»", "2")],
                  {"1": "نص يونيكود (ص 1).", "2": "نص يونيكود (ص 1)."})
        res = tadqiq.run_job(chap)
        v = [i["verdict"] for i in res["items"]]
        report(len(v) == 2 and v[0].startswith("مطابق") and v[1] == "لم يوجد", "مدقّقُ الإحالات", str(v))
        import ayat
        g = ayat.find("قال تعالى ومن يبتع غير الاسلام دينا فلن يقبل منه وهو في الاخرة من الخاسرين وهذا كلام")
        report(len(g) == 1 and g[0]["kind"] == "آية" and g[0]["verses"][0]["aya"] == 85, "مطابقةُ الآيات مع خطأ في النقاط", str(g)[:120])
        report(not ayat.find("ذهب الطالب إلى المكتبة فقرأ كتابًا نافعًا في أصول الدين ثم رجع"), "لا مطابقةَ في كلامٍ عاديّ")
        con2 = store.connect()
        bk2 = con2.execute("SELECT id FROM books LIMIT 1").fetchone()[0]
        store.add_page(con2, bk2, 900, None, "ocr", None, "", "قال تعالى ومن يبتع غير الاسلام دينا فلن يقبل منه وهو في الاخرة من الخاسرين", "")
        con2.commit()
        expr, seqs = bahth.build("phrase", bahth.query_tokens("ومن يبتغ غير الإسلام دينا"), False, False)
        report(any(h["row"]["n"] == 900 for h in bahth.search(con2, expr, seqs, False)), "البحثُ يجد الآية وإن أخطأت القراءةُ في نقاطها")
        store.delete_book_pages(con2, bk2)
        con2.commit()
        expr, seqs = bahth.build("phrase", bahth.query_tokens("ومن يبتغ غير الإسلام دينا"), False, False)
        report(not bahth.search(con2, expr, seqs, False), "حذفُ الصفحة يُخرج لفظَ الآية من جدول البحث")
        con2.close()
        con3 = store.connect()
        bk3 = con3.execute("SELECT id FROM books LIMIT 1").fetchone()[0]
        store.add_page(con3, bk3, 901, None, "ocr", None, "", "باب في فضل الصلوة على وقتها والزكوة", "")
        con3.commit()
        expr, seqs = bahth.build("phrase", bahth.query_tokens("فضل الصلاة"), False, False)
        report(any(h["row"]["n"] == 901 for h in bahth.search(con3, expr, seqs, False)), "البحثُ بالرسم المعاصر يجد الرسمَ القديم (الصلوة)")
        report(con3.execute("SELECT body FROM pages WHERE n=901").fetchone()[0].count("الصلوة") == 1, "نصُّ الكتاب يبقى برسمه القديم")
        con3.close()
        from readers import layout
        L = lambda t, x, y, w: {"t": t, "x": x, "y": y, "w": w, "h": 0.03, "size": 0.03}
        page = [L("السطر الأول من المتن في هذه الصفحة", 0.1, 0.1, 0.8), L("السطر الثاني من المتن", 0.1, 0.5, 0.8),
                L("وآخر سطر من الكلام هنا", 0.1, 0.8, 0.8), L("قال", 0.12, 0.9, 0.06)]
        rec = layout.split_page(page)
        report(rec["catch"] == "قال" and "قال" not in rec["body"].split(), "التعقيبةُ تُعلَّم ولا تدخل المتن", str(rec["catch"]))
        page[-1] = L("قال", 0.8, 0.9, 0.06)      # كلمةٌ في آخر الصفحة على اليمين: آخرُ فقرة، لا تعقيبة
        report(layout.split_page(page)["catch"] is None, "آخرُ فقرةٍ قصيرٌ على اليمين لا يُعدّ تعقيبة")
        # قطعتان من كلمةٍ واحدة قطعها الملفّ بعد حركتها تُضمّان، وكلمتان تامّتان متلاصقتان لا تُضمّان
        P = lambda t, x, w: {"t": t, "x": x, "y": 0.2, "w": w, "h": 0.03, "size": 16, "pw": 500,
                             "sp": False, "spl": False, "spr": False}
        joined = layout.merge_baselines([P("ويتقدَّ", 0.5, 0.1), P("س عنه", 0.4, 0.1)])[0]["t"]
        apart = layout.merge_baselines([P("الكتابُ", 0.5, 0.1), P("الجديد", 0.4, 0.1)])[0]["t"]
        report(joined == "ويتقدَّس عنه" and apart == "الكتابُ الجديد", "الكلمةُ المقطوعة بعد حركتها تُضمّ، والكلمتان لا تُضمّان",
               "%r · %r" % (joined, apart))
        from readers.pdf import fix_allah
        report(fix_allah("اذكروا اللَ ذكرا والل أعلم الليل وال") == "اذكروا اللَه ذكرا والله أعلم الليل وال", "لفظُ الجلالة الناقصُ في ملفّات وورد يُردّ، ولا يمسّ غيرَه")
        # خريطةُ الحروف المعيبة (ملفّات وورد): تُفسَد خريطةُ ملفٍّ صُنع هنا بخطٍّ عربيٍّ مضمَّن كما يفسدها وورد (حروفٌ مسافة،
        # والتاءُ المربوطة تطويل)، ثمّ تُصلَح من جدول الخطّ المضمَّن. وملفٌّ خريطتُه سليمةٌ لا يُمسّ.
        import re as _re
        import pymupdf as _fz
        from readers import glyphmap

        def word_pdf(damage: bool) -> bytes:
            d = _fz.open()
            pg = d.new_page(width=420, height=200)
            pg.insert_font(fontname="F0", fontfile=str(pathlib.Path(__file__).resolve().parent / "app" / "data" / "fonts" / "ArefRuqaa-Bold.ttf"))
            pg.insert_text((40, 80), "كتاب الصلاة والزكاة", fontname="F0", fontsize=20)
            for x in range(1, d.xref_length()):
                t = _re.search(r"/ToUnicode\s+(\d+)", d.xref_object(x))
                if damage and t and "/Type0" in d.xref_object(x):
                    m = glyphmap.parse(d.xref_stream(int(t.group(1))).decode("latin-1"))
                    m.update({g: (" " if v in "ابلص" else "ـ") for g, v in m.items() if v in "ابلصة"})
                    d.update_stream(int(t.group(1)), glyphmap.write(m))
            return d.tobytes()

        text = lambda d: arabic.normalize(d[0].get_text())
        bad, good = _fz.open("pdf", word_pdf(True)), _fz.open("pdf", word_pdf(False))
        was = text(_fz.open("pdf", word_pdf(True)))
        fixed, untouched = glyphmap.repair(bad), glyphmap.repair(good)
        want = text(_fz.open("pdf", word_pdf(False)))
        report(was != want and text(bad) == want and fixed > 0 and untouched == 0,
               "خريطةُ الحروف المعيبة تُصلَح من الخطّ المضمَّن، والسليمةُ لا تُمسّ", "%r ← %r" % (text(bad), was))
        # آياتٌ بخطّ المصحف: ما قرأته الآلةُ (بأخطائه وبالرسم العثمانيّ) يُطابَق بآياتها، وكلامٌ غيرُ قرآنيٍّ لا يُطابَق
        import ayat
        got = ayat.mushaf("الم ذلك الكتب لا رب فيه هدى للأنقين الذين يؤمنون بالغيب ويقيمون الصلوة ويما رز ينفقون".split())
        norm = arabic.normalize(" ".join(got[0])) if got else ""
        report("ذلك الكتاب لا ريب فيه" in norm and "رزقناهم ينفقون" in norm
               and ayat.mushaf("هذا كتاب في أصول الفقه كتبه المؤلف في شبابه".split()) is None,
               "آياتُ خطّ المصحف تُطابَق بالقرآن بعد القراءة الآليّة", norm[:80])
        x = TMP / "t.xlsx"
        tadqiq.to_xlsx(res["items"], x, "فصل.docx", res["coverage"])
        report(x.is_file() and x.stat().st_size > 1000, "تصديرُ نتيجة التدقيق إلى إكسل")
        # الجزءُ والصفحة في الحواشي المقروءة آليًّا، وأرقامُ الحواشي كما كانت
        flat = lambda t: layout.clean_ocr_foot(t).replace("\u200f", "")
        want = {"انظر: المنهاج ٤٣٣/١. وله ٩/ ١٣٢": "انظر: المنهاج ١/٤٣٣. وله ٩/ ١٣٢", "الفتاوى ٤٠/٣ - ٤٧، ٨٧/٩": "الفتاوى ٣/٤٠ - ٤٧، ٩/٨٧",
                "الدرء (٢٨/٥-٣٠).": "الدرء (٥/٢٨-٣٠).", "له ص١٨٥-١٨٦": "له ص١٨٥-١٨٦", "الفتاوى ١/٤٣٣": "الفتاوى ١/٤٣٣",
                "كما قال فلان<٦-": "كما قال فلان(٦)", ")٣( انظر كذا": "(٣) انظر كذا", "سنة ١٤٢٠/٥/٣": "سنة ١٤٢٠/٥/٣"}
        got = {k: flat(k) for k in want}
        report(got == want, "الجزءُ والصفحة في الحاشية المقروءة آليًّا بترتيبهما", str([v for k, v in got.items() if v != want[k]]))
        P = pathlib.Path
        named = maktaba.folder_title(P("Aq12 منهاج السنة النبوية- ت فلان- دار- 1-3/02.pdf"))
        report(named == ("منهاج السنة النبوية", 2) and maktaba.folder_title(P("كتبي/01.pdf")) is None
               and maktaba.folder_title(P("منهاج السنة/الرد.pdf")) is None
               and maktaba.folder_title(P("كتب العقيدة/01.pdf")) is None and maktaba.folder_title(P("مقالات الإسلاميين/The Study.pdf")) is None
               and maktaba.folder_title(P("التمهيد للباقلاني/TMH.pdf")) == ("التمهيد للباقلاني", None), "عنوانُ الكتاب من مجلّده إن كان اسمُ ملفّه رقمًا", str(named))
        con4 = store.connect()
        rid = con4.execute("INSERT INTO books(path, title, unit, state) VALUES ('أرقام', 'أرقام', 'صفحة', 'done')").lastrowid
        line = {"t": "انظر: المنهاج ٤٣٣/١", "l": "f"}
        for n, pr in enumerate([None, 12, None, None, 15, 16, 1400, 18, 19, None], 1):
            store.add_page(con4, rid, n, pr, "ocr", None, "", "", layout.ocr_text([line], False)[1], [line])
        maktaba.fix_printed(con4, rid)
        got = [r[0] for r in con4.execute("SELECT printed FROM pages WHERE book_id=? ORDER BY n", (rid,))]
        report(got == [None, "12", "13", "14", "15", "16", "17", "18", "19", None], "الرقمُ المطبوع يُملأ بين رقمين متّفقين", str(got))
        con4.execute("DELETE FROM meta WHERE key LIKE 'repair%'")
        n = maktaba.repair(con4)
        foot = store.page(con4, rid, 3)["foot"].replace("\u200f", "")
        report(n == 10 and foot == "انظر: المنهاج ١/٤٣٣" and maktaba.repair(con4) == 0, "ما قُرئ من قبل تُصلح إحالاتُه بلا إعادة قراءة", "%s %s" % (n, foot))
        store.delete_book_pages(con4, rid)
        con4.execute("DELETE FROM books WHERE id=?", (rid,))
        con4.commit()
        con4.close()

        # قارئُ «ورقة»: فصلُ الموصول ووصلُ المقطوع بشرطي التردّد والقاموس، بلا تبديل حرف
        from readers import waraqa_ocr
        line, lex = "الخبركرفيعوالاسم", {"الخبر", "كرفيع", "والاسم", "كتاب"}
        g = [0.0] * len(line)
        g[5], g[10] = 0.2, 0.9
        part = lambda t: (lambda i, j: t[i:j])
        two = "كتاب"
        report(waraqa_ocr.cuts(g, part(line), lex.__contains__) == [5, 10]
               and waraqa_ocr.cuts(g, part(line), None) == [10]
               and waraqa_ocr.cuts([0, 0, 0.6, 0], part(two), lex.__contains__) == []
               and waraqa_ocr.cuts([0, 0, 0.99, 0], part(two), lex.__contains__) == [2],
               "قارئُ «ورقة»: المسافةُ المتردَّد فيها تُحسم بالقاموس وحدها")
        # قاموسُ الشيوع: يرجّح بين ما تردّد فيه القارئ وحده، ولا يمسّ ما وثق به ولا الأرقام
        from readers import kalimat
        words = kalimat.Kalimat(kalimat.pack({"فصل": 300000, "قصل": 150, "في": 30000000, "الكتاب": 900000}))
        seen = lambda t, gaps: [(c, i, gaps.get(i, 0.0), i) for i, c in enumerate(t[::-1])]
        report(kalimat.choose("لصق", [("لصق", -0.6), ("لصف", -0.9)], words.weight) == "لصف"
               and kalimat.choose("لصق", [("لصق", -0.01), ("لصف", -6.0)], words.weight) is None
               and kalimat.choose("2لصق", [("2لصق", -0.6), ("3لصف", -0.7)], words.weight) is None
               and kalimat.spaces(seen("فيالكتاب", {6: 0.3}), words.weight) == [6]
               and kalimat.spaces(seen("فيالكتاب", {}), words.weight) == []
               and kalimat.load() is not None,
               "قاموسُ «ورقة»: يُرجَّح به ما تردّد فيه القارئُ وحده")
        # السطرُ الذي أسقطه الكاشف: يُستنقذ إن خلا موضعُه، ولا يُستنقذ ما زاحم سطرًا ثابتًا أو جمع سطرين أو قصُر
        sure = [(100, y, 900, y + 30) for y in (100, 150, 250, 300, 350, 400)]
        lost = (100, 200, 900, 232)
        report(waraqa_ocr.rescue(sure, sure + [lost, (100, 198, 900, 240), (100, 110, 900, 142), (100, 190, 900, 290), (950, 200, 990, 230)]) == [lost]
               and waraqa_ocr.rescue(sure, [(100, 205, 900, 225)]) == [(100, 200, 900, 230)]
               and waraqa_ocr.rescue(sure[:4], [lost]) == [],
               "قارئُ «ورقة»: السطرُ الساقط يُستنقذ إن خلا موضعُه")
        # الهامشُ المطبوع خارج إطار المتن: يُفصل، ويُقطع عنده السطرُ المقروء من الجانبين، ولا يُمسّ متنُ إطارٍ بلا هامش
        from readers import layout
        W, H = 600, 900
        img = bytearray(b"\xff" * (W * H))
        for y in range(60, 840):
            for x in (40, 41, 450 + y // 150, 451 + y // 150):       # خطّان، والأيمنُ مائلٌ قليلًا
                img[y * W + x] = 0
        cols = layout.find_columns(bytes(img), W, H)
        wd = lambda t, x, y: {"t": t, "x": x, "y": y, "w": 0.1, "h": 0.02}
        row = lambda ws: {"t": " ".join(w["t"] for w in ws), "x": ws[-1]["x"], "y": ws[0]["y"], "h": 0.02, "size": 0.02,
                          "w": ws[0]["x"] + 0.1 - ws[-1]["x"], "words": ws}
        ys = [0.1 + 0.04 * i for i in range(20)]
        inner = lambda y: [wd("متن", x, y) for x in (0.6, 0.45, 0.3, 0.1)]
        got = layout.split_page([row([wd("هامش", 0.85, y)] + inner(y)) for y in ys], True, [], cols)
        plain = [row(inner(y)) for y in ys]
        report(len(cols) == 2 and got["body"].split() == ["متن"] * 80 and got["foot"].split() == ["هامش"] * 20
               and layout.split_page(plain, True, [], cols) == layout.split_page(plain, True, []),
               "الهامشُ المطبوع خارج الإطار يُفصل عن المتن", "%d خطوط: %s" % (len(cols), got["body"][:40]))
        # كتابٌ اختير له قارئٌ غيرُ حاضر: لا يُقرأ بغيره، ويُذكر السبب، ويبقى ما قُرئ منه
        con = store.connect()
        row = con.execute("SELECT * FROM books WHERE kind = 'pdf' AND state = 'done' LIMIT 1").fetchone()
        if row is not None:
            before = con.execute("SELECT COUNT(*) FROM pages WHERE book_id = ?", (row["id"],)).fetchone()[0]
            old, os.environ[waraqa_ocr.ENV] = os.environ.get(waraqa_ocr.ENV), str(TMP / "لا شيء")
            keep, waraqa_ocr._ENGINE = waraqa_ocr._ENGINE, None
            con.execute("UPDATE books SET reader = 'waraqa', state = 'pending' WHERE id = ?", (row["id"],))
            con.commit()
            import maktaba
            maktaba.read_book(con, store.book(con, row["id"]), None)
            now = store.book(con, row["id"])
            after = con.execute("SELECT COUNT(*) FROM pages WHERE book_id = ?", (row["id"],)).fetchone()[0]
            report(now["state"] == "error" and "ورقة" in now["error"] and before == after > 0,
                   "القارئُ الغائب لا يُبدَّل بغيره، ولا يذهب ما قُرئ", "%s · %s · %s" % (now["state"], before, after))
            waraqa_ocr._ENGINE = keep
            os.environ.pop(waraqa_ocr.ENV)
            if old:
                os.environ[waraqa_ocr.ENV] = old
        con.close()
    except Exception as e:
        import traceback
        traceback.print_exc()
        report(False, "خطّ القراءة والبحث والتدقيق", repr(e))

    try:     # فحصٌ ثانويّ: القراءةُ الآليّة لصورة نصٍّ عربيّ
        import arabic
        from readers.ocr import engine
        eng = engine()
        if not eng.ok:
            report(False, "القراءةُ الآليّة", eng.reason, core=False)
        else:
            import pymupdf
            d = pymupdf.open()
            pg = d.new_page(width=420, height=300)
            pg.insert_htmlbox(pymupdf.Rect(20, 20, 400, 280), "<p dir='rtl' style='font-size:22pt'>بسم الله الرحمن الرحيم</p>")
            png = pg.get_pixmap(matrix=pymupdf.Matrix(3, 3), alpha=False).tobytes("png")
            got = arabic.normalize(" ".join(x["text"] for x in eng.recognize(png)))
            report("الرحمن" in got, "القراءةُ الآليّة (%s)" % eng.name, "قرأت: " + got[:60], core=False)
            two = engine("waraqa")          # قارئٌ اختياريّ: يُفحص إن كان حاضرًا
            if two.ok:
                import subprocess      # القارئان في عمليّةٍ واحدة، ومحرّكُ النظام أوّلًا كما في maktaba (كانت تسقط)
                code = ("import sys; sys.path.insert(0, %r); from readers.ocr import engine; "
                        "sys.exit(0 if engine().ok and engine('waraqa').ok else 3)" % str(pathlib.Path(__file__).resolve().parent / "app"))
                rc = subprocess.run([sys.executable, "-c", code], capture_output=True).returncode
                report(rc == 0, "القارئان يعملان في عمليّةٍ واحدة", "رمزُ الخروج %s" % rc, core=False)
                got = two.recognize(png)
                text = arabic.normalize(" ".join(x["text"] for x in got))
                spots = [w for x in got for w in x["words"]]
                report("الرحمن" in text and all(0 <= w["x"] <= 1 and 0 < w["w"] <= 1 for w in spots)
                       and [w["x"] for w in spots] == sorted((w["x"] for w in spots), reverse=True),
                       "القراءةُ الآليّة (%s)" % two.name, "قرأت: " + text[:60], core=False)
    except Exception as e:
        report(False, "القراءةُ الآليّة", repr(e), core=False)

    try:                                     # رفُّ «كتبي»: أجزاءُ الكتاب في بطاقة، وما لا يُعرف أنّه كتابٌ واحد لا يُجمع
        import raff
        row = lambda i, path, title: {"id": i, "path": "C:\\ك\\" + path, "title": title, "title_source": "file", "series": None,
                                      "volume": None, "state": "done"}
        rows = [row(1, "X12 كتاب المثال- 1-3\\02.pdf", "02"), row(2, "X12 كتاب المثال- 1-3\\01.pdf", "01"),
                row(3, "X12 كتاب المثال- 1-3\\03.pdf", "كتاب المثال (ج٣)"),
                row(4, "شتى\\1.pdf", "1"), row(5, "شتى\\2.pdf", "2"), row(6, "شتى\\أ.pdf", "كتاب أول"), row(7, "شتى\\ب.pdf", "كتاب ثان")]
        g = raff.groups(rows)
        ok = [i for i in sorted(g, key=lambda i: g[i][2])] == [2, 1, 3] and g[1][1] == "كتاب المثال"
        raff.set_split([1, 2, 3], True)
        ok = ok and not raff.groups(rows) and len(raff.groups(rows, keep_split=False)) == 3
        raff.set_split([1, 2, 3], False)
        report(ok and len(raff.groups(rows)) == 3, "جمعُ أجزاء الكتاب في «كتبي» وفصلُها", repr(g))
    except Exception as e:
        report(False, "جمعُ أجزاء الكتاب في «كتبي» وفصلُها", repr(e))

    print("النتيجة: %d من %d" % (sum(results), len(results)))
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if core_ok else 1


if __name__ == "__main__":
    sys.exit(main())
