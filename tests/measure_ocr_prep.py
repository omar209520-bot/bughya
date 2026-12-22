#!/usr/bin/env python3
"""قياسُ تنقية الصورة قبل القراءة الآليّة (readers/tanqiya.py) وقراءةِ الحاشية وحدها، بكلّ صيغةٍ منها، على الصفحات نفسها.

    .venv\\Scripts\\python.exe tests\\measure_ocr_prep.py                     صفحاتُ المرجع tests/gold بمحرّك ويندوز
    .venv\\Scripts\\python.exe tests\\measure_ocr_prep.py --save اسم          ويحفظ النتيجة في tests/results/اسم.json
    .venv\\Scripts\\python.exe tests\\measure_ocr_prep.py --book "كتاب.pdf" --pages 1-20
                                     كتابٌ بلا نصٍّ صحيح: يُعدّ ما لا يعرفه قاموسُ مكتبتك من كلماته (دلالةٌ لا دقّة)
    python tests/measure_ocr_prep.py --make-sim corpus.txt DIR [--clean]  (لينكس) صفحاتٌ مصطنعةٌ قديمةٌ مشكولة ونصُّها
    python tests/measure_ocr_prep.py --sim DIR                            (لينكس) يقيسها بمحرّك tesseract

الصيغُ (BUGHYA_OCR_PREP): «0» بلا تنقية كما كان، و«bin» الأبيضُ والأسود، و«marks» حذفُ الحركات، و«foot» قراءةُ الحاشية
وحدها مكبَّرة. والافتراضيّ في البرنامج «bin,marks». ويُغيَّر ما يُقاس بـ--variants "0;bin,marks;bin,marks,foot".
ويحتاج jiwer، و--make-sim وحده numpy وPillow وخطَّ Amiri (fonts-hosny-amiri)، و--sim محرّكَ tesseract بالعربيّة.
لا يدخل شيءٌ منها البرنامج.
"""
import argparse
import io
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "app"))
sys.path.insert(0, str(ROOT))
GOLD = ROOT / "gold"
RESULTS = ROOT / "results"
VARIANTS = "0;bin,marks;bin,marks,foot"
WORD = re.compile("[ء-ي]+")


class Tess:
    """tesseract بديلًا من محرّك ويندوز في لينكس (للقياس وحده: نتائجُه دلالةٌ على الأثر لا حكمٌ على محرّك ويندوز)."""
    ok, reason, name, word_order_check, max_side = True, "", "tesseract (للقياس)", False, None

    def recognize(self, png: bytes):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "i.png")
            with open(p, "wb") as f:
                f.write(png)
            tsv = subprocess.run(["tesseract", p, "-", "-l", "ara", "--psm", "3", "tsv"],
                                 capture_output=True, text=True).stdout
        import pymupdf
        pix = pymupdf.Pixmap(png)
        W, H = pix.width, pix.height
        lines = {}
        for row in tsv.splitlines()[1:]:
            f = row.split("\t")
            if len(f) < 12 or f[0] != "5" or not f[11].strip():
                continue
            lines.setdefault((int(f[2]), int(f[3]), int(f[4])), []).append(
                (int(f[6]), int(f[7]), int(f[8]), int(f[9]), f[11]))
        out = []
        for key in sorted(lines):
            ws = sorted(lines[key], key=lambda w: -(w[0] + w[2]))
            x0, y0 = min(w[0] for w in ws), min(w[1] for w in ws)
            x1, y1 = max(w[0] + w[2] for w in ws), max(w[1] + w[3] for w in ws)
            out.append({"text": " ".join(w[4] for w in ws), "conf": None,
                        "words": [{"t": t, "x": x / W, "y": y / H, "w": w / W, "h": h / H} for x, y, w, h, t in ws],
                        "x": x0 / W, "y": y0 / H, "w": (x1 - x0) / W, "h": (y1 - y0) / H})
        return out


def read_page(pdf, n, eng):
    from readers import open_book
    book = open_book(pathlib.Path(pdf), eng)
    try:
        return next(book.pages(n))
    finally:
        book.close()


def gold(a, eng) -> int:
    import jiwer
    from measure import clean
    meta = json.loads((a.dir / "pages.json").read_text(encoding="utf-8"))
    meta = [m for m in meta if (a.dir / (m["id"] + ".txt")).exists()]
    if not meta:
        print("لا صفحاتِ مرجعٍ في %s (لا تُرفع لحقوق كتبها)." % a.dir)
        return 1
    variants = a.variants.split(";")
    res = {}
    for v in variants:
        os.environ["BUGHYA_OCR_PREP"] = v
        rows, refs, hyps = [], [], []
        t0 = time.time()
        for m in meta:
            pg = read_page(a.dir / (m["id"] + ".pdf"), 1, eng)
            if pg["method"] != "ocr":
                continue                  # صفحاتُ نصّ الملفّ لا تمسّها التنقية
            ref = clean((a.dir / (m["id"] + ".txt")).read_text(encoding="utf-8"))
            hyp = clean("\n".join(x for x in (pg["head"], pg["body"], pg["foot"]) if x))
            refs.append(ref)
            hyps.append(hyp)
            rows.append({"id": m["id"], "category": m.get("category", "modern_print"),
                         "cer": round(jiwer.cer(ref, hyp), 4), "wer": round(jiwer.wer(ref, hyp), 4)})
        cats = {}
        for r, rf, hp in zip(rows, refs, hyps):
            c = cats.setdefault(r["category"], [[], []])
            c[0].append(rf)
            c[1].append(hp)
        res[v] = {"pages": rows, "cer": round(jiwer.cer(refs, hyps), 4), "wer": round(jiwer.wer(refs, hyps), 4),
                  "seconds": round(time.time() - t0, 1),
                  "categories": {k: {"wer": round(jiwer.wer(x[0], x[1]), 4), "pages": len(x[0])} for k, x in cats.items()}}
    names = {"modern_print": "حديثة", "old_print": "قديمة", "lithograph": "حجرية", "manuscript": "مخطوطات"}
    print("الصفحة | " + " | ".join(v or "الافتراضيّ" for v in variants) + "   (خطأ الكلمات)")
    for i, r in enumerate(res[variants[0]]["pages"]):
        print(r["id"], "|", " | ".join("%.1f%%" % (100 * res[v]["pages"][i]["wer"]) for v in variants))
    for v in variants:
        print("%-16s خطأ الكلمات %.1f%%  الحروف %.1f%%  (%s ث)  %s" % (
            v or "الافتراضيّ", 100 * res[v]["wer"], 100 * res[v]["cer"], res[v]["seconds"],
            "، ".join("%s %.1f%%" % (names.get(k, k), 100 * x["wer"]) for k, x in res[v]["categories"].items())))
    if a.save:
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / (a.save + ".json")).write_text(json.dumps(
            {"date": time.strftime("%Y-%m-%d %H:%M"), "engine": eng.name, "variants": res,
             "sim": a.dir != GOLD}, ensure_ascii=False, indent=1), encoding="utf-8")
        print("حُفظ: tests/results/%s.json" % a.save)
    return 0


def book(a, eng) -> int:
    """كتابٌ بلا نصٍّ صحيح: نسبةُ الكلمات التي لا يعرفها قاموسُ المكتبة في كلّ صيغة (كلّما قلّت حسنت القراءة غالبًا)."""
    import arabic
    import lexicon
    if not lexicon.ready():
        print("قاموسُ المكتبة غير مبنيّ (اطلب «حدّث المكتبة» في بُغية أوّلًا).")
        return 1
    s, _, e = a.pages.partition("-")
    pages = range(int(s), int(e or s) + 1)
    for v in a.variants.split(";"):
        os.environ["BUGHYA_OCR_PREP"] = v
        n = unk = 0
        for p in pages:
            pg = read_page(a.book, p, eng)
            for w in arabic.normalize(pg["body"] + " " + pg["foot"]).split():
                if WORD.fullmatch(w) and len(w) > 1:
                    n += 1
                    unk += not lexicon.known(w)
        print("%-16s كلمات %d، لا يعرفها القاموس %.1f%%" % (v or "الافتراضيّ", n, 100 * unk / max(1, n)))
    return 0


def make_sim(corpus, out, clean_pages: bool, n: int = 12, seed: int = 7) -> None:
    """صفحاتٌ مصوَّرةٌ مصطنعة: نصٌّ من corpus (نصٌّ عربيٌّ عامّ، كنصوص OpenITI) بحركاتٍ عشوائيّة (٠ و٣٥ و٧٠ و٩٥٪)،
    وحاشيةٌ بخطٍّ أصغر تحت خطّ فصل، بخطّ أميري؛ ثمّ (إلّا مع --clean) تشويهُ الطبعات القديمة: حبرٌ منتشر، وميل، وضباب،
    واصفرارٌ وظلُّ كعب، وما نفذ من الوجه الآخر، وتشويش. والنصُّ الصحيحُ في NN.txt: المتنُ سطرًا ثمّ الحواشي."""
    import numpy as np
    import pymupdf as fitz
    from PIL import Image, ImageFilter
    fonts = "/usr/share/fonts/opentype/fonts-hosny-amiri"
    css = ("@font-face{font-family:A;src:url(Amiri-Regular.ttf);} "
           "body{font-family:A;direction:rtl;text-align:justify;line-height:1.45;margin:0}")
    words = []
    for line in open(corpus, encoding="utf-8"):
        if not line.startswith("#META"):
            words += WORD.findall(re.sub(r"PageV\d+P\d+|ms\d+", " ", line))
        if len(words) > 45000:
            break
    words = words[5000:]
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(seed)
    marks, pos, meta = ["َ", "ِ", "ُ", "ْ"], 0, []

    def vowel(w, p):
        s = []
        for i, ch in enumerate(w):
            s.append(ch)
            if ch in "اوىآ" or rnd.random() > p:
                continue
            if rnd.random() < 0.12:
                s.append("ّ")
            s.append(rnd.choice(marks) if i < len(w) - 1 else rnd.choice(marks[:3] + ["ً", "ٍ", "ٌ"]))
        return "".join(s)

    for k in range(n):
        vp = [0.0, 0.35, 0.7, 0.95][k % 4]
        bpt, fpt = rnd.choice([(13, 10), (14, 10), (12, 9)])
        nb = rnd.randint(190, 240)
        body = " ".join(vowel(w, vp) for w in words[pos:pos + nb])
        fw = words[pos + nb:pos + nb + 70]
        pos += nb + 70
        notes, i, j = [], 0, 1
        while i < len(fw):
            c = rnd.randint(9, 16)
            notes.append("(%s) %s" % ("٠١٢٣٤٥٦٧٨٩"[j], " ".join(fw[i:i + c])))
            i, j = i + c, j + 1
        doc = fitz.open()
        pg = doc.new_page(width=420, height=620)
        arch = fitz.Archive(fonts)
        spare, _ = pg.insert_htmlbox(fitz.Rect(36, 40, 384, 470), '<p style="font-size:%dpt">%s</p>' % (bpt, body),
                                     css=css, archive=arch)
        y = 40 + (430 - spare) if spare > 0 else 470
        pg.draw_line((250, y + 12), (384, y + 12), width=0.7)
        pg.insert_htmlbox(fitz.Rect(36, y + 18, 384, 600),
                          "".join('<p style="font-size:%dpt;margin:0">%s</p>' % (fpt, x) for x in notes), css=css, archive=arch)
        dpi = rnd.choice([150, 180, 200, 240]) if not clean_pages else 300
        pix = doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        if not clean_pages:
            g = np.random.default_rng(seed * 100 + k)
            im = Image.fromarray(img)
            if rnd.random() < 0.5:
                im = im.filter(ImageFilter.MinFilter(3))
            im = im.rotate(rnd.uniform(-0.6, 0.6), fillcolor=255, resample=Image.BILINEAR)
            im = im.filter(ImageFilter.GaussianBlur(rnd.uniform(0.5, 1.1)))
            a_ = np.asarray(im).astype(np.float32) / 255.0
            paper = rnd.uniform(195, 235) - np.linspace(0, rnd.uniform(0, 45), a_.shape[1])[None, :]
            ink = rnd.uniform(25, 70)
            bleed = 1.0
            if rnd.random() < 0.6:
                bleed = 1 - (1 - np.roll(np.fliplr(a_), rnd.randint(-20, 20), axis=0)) * rnd.uniform(0.08, 0.18)
            img = np.clip(ink + (paper - ink) * a_ * bleed + g.normal(0, rnd.uniform(6, 14), a_.shape), 0, 255)
            img = img.astype(np.uint8)
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, "PNG" if clean_pages else "JPEG", **({} if clean_pages else {"quality": rnd.randint(55, 80)}))
        d2 = fitz.open()
        p2 = d2.new_page(width=420, height=620)
        p2.insert_image(p2.rect, stream=buf.getvalue())
        gid = "%02d" % (k + 1)
        d2.save(out / (gid + ".pdf"))
        (out / (gid + ".txt")).write_text(body + "\n" + "\n".join(notes), encoding="utf-8")
        meta.append({"id": gid, "kind": "مصطنعة، تشكيل %d%%" % (vp * 100),
                     "category": "modern_print" if clean_pages else "old_print"})
    (out / "pages.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print("كُتبت %d صفحات في %s" % (n, out))


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default=VARIANTS)
    ap.add_argument("--save")
    ap.add_argument("--book")
    ap.add_argument("--pages", default="1-10")
    ap.add_argument("--sim", type=pathlib.Path)
    ap.add_argument("--make-sim", nargs=2, metavar=("CORPUS", "DIR"))
    ap.add_argument("--clean", action="store_true")
    a = ap.parse_args()
    if a.make_sim:
        make_sim(a.make_sim[0], a.make_sim[1], a.clean)
        return 0
    if a.sim:
        os.environ.setdefault("BUGHYA_HOME", tempfile.mkdtemp(prefix="bughya-prep-"))
        eng = Tess()
        a.dir = a.sim
    else:
        from readers.ocr import engine
        eng = engine()
        a.dir = GOLD
        if not eng.ok:
            print("القراءةُ الآليّة غير متاحة: %s\nوفي لينكس: --make-sim ثمّ --sim." % eng.reason)
            return 1
    return book(a, eng) if a.book else gold(a, eng)


if __name__ == "__main__":
    sys.exit(main())
