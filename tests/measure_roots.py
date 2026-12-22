#!/usr/bin/env python3
"""قياسُ البحث بالجذر: دقّةُ الجذر على tests/roots_gold.tsv، وزمنُ بناء جدول الجذور، وزمنُ البحث.

    python tests/measure_roots.py كتاب1.txt كتاب2.txt …

تُقسم النصوصُ صفحاتٍ (بعلامات PageV في نصوص OpenITI، وإلّا كلَّ ٣٠٠ كلمة) في مخزنٍ مؤقّت؛ فلا تُمسّ مكتبةُ المستخدم.
ولا يُكتب في النتيجة شيءٌ من نصّ الكتب: أرقامٌ، وكلماتُ العيّنة وحدها.
"""
import os
import pathlib
import re
import sys
import tempfile
import time

TMP = pathlib.Path(tempfile.mkdtemp(prefix="bughya-roots-"))
os.environ["BUGHYA_HOME"] = str(TMP / "home")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import bahth  # noqa: E402
import judhur  # noqa: E402
import store  # noqa: E402

GOLDS = [ROOT / "tests" / "roots_fresh.tsv", ROOT / "tests" / "roots_heldout.tsv", ROOT / "tests" / "roots_gold.tsv"]
QUERIES = ["قال", "الصلاة", "العلم", "يرى", "الاتفاق", "محمد"]


def pages_of(path: pathlib.Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    text = "\n".join(l for l in text.splitlines() if not l.startswith(("#META#", "######")))
    parts = re.split(r"PageV\d+P\d+", text)
    if len(parts) < 5:
        words = text.split()
        parts = [" ".join(words[i:i + 300]) for i in range(0, len(words), 300)]
    for p in parts:
        p = re.sub(r"[~#|%]+", " ", p).strip()
        if p:
            yield p


def gold(path):
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "\t" in line:
            w, r = line.split("\t")[:2]
            rows.append((w.strip(), {judhur._root_form(x.strip()) for x in r.split("|")}))
    return rows


def accuracy(con, st, path) -> None:
    g = gold(path)
    ok_t = ok_v = 0
    wrong = []
    for w, r in g:
        st.light_stem(judhur.strip(w))
        if judhur._root_form(st.get_root()) in r:
            ok_t += 1
        got = judhur.roots_of(con, w)
        if r & set(got):
            ok_v += 1
        else:
            wrong.append("%s: %s بدل %s" % (w, "، ".join(got) or "—", "|".join(sorted(r))))
    print(path.name, "— الدقّة على العيّنة (%d كلمة): Tashaphyne وحده %d (%.0f٪)، والطريقة كلّها %d (%.0f٪)"
          % (len(g), ok_t, 100 * ok_t / len(g), ok_v, 100 * ok_v / len(g)))
    print("الأخطاء:", "؛ ".join(wrong) or "لا شيء")


def main() -> int:
    from common import setup_io
    setup_io()
    con = store.connect()
    judhur.ensure(con)
    t = time.time()
    n_pages = 0
    for i, f in enumerate(sys.argv[1:], 1):
        con.execute("INSERT INTO books(id, path, title, state) VALUES (?, ?, ?, 'done')", (i, str(i), "كتاب %d" % i))
        for k, p in enumerate(pages_of(pathlib.Path(f)), 1):
            store.add_page(con, i, k, None, "text", None, "", p, "")
            n_pages += 1
    con.commit()
    words = sum(len(r[0].split()) for r in con.execute("SELECT body FROM pages"))
    print("المخزن: %d كتب، %d صفحة، %d كلمة (%.0f ث للإدخال)" % (len(sys.argv) - 1, n_pages, words, time.time() - t))

    t = time.time()
    judhur.build(con)
    forms = con.execute("SELECT COUNT(DISTINCT form) FROM roots").fetchone()[0]
    roots = con.execute("SELECT COUNT(DISTINCT root) FROM roots").fetchone()[0]
    print("جدول الجذور: %d صيغة، %d جذرًا، في %.1f ث" % (forms, roots, time.time() - t))

    st, _ = judhur._tools()
    for path in GOLDS:
        accuracy(con, st, path)

    for q in QUERIES:
        t = time.time()
        fs, rs, cut = judhur.forms(con, q)
        toks = bahth.query_tokens(q)
        expr, seqs = bahth.build("words", toks, False, False, root=True, con=con)
        hits = bahth.search(con, expr, seqs, False)
        print("بحث «%s» بالجذر %s: %d صيغة%s، %d صفحة، %.2f ث؛ أكثرُ الصيغ: %s" % (
            q, "، ".join(rs) or "(بلا جذر)", len(fs), " (قُطعت)" if cut else "", len(hits), time.time() - t,
            "، ".join(fs[:12])))
        t = time.time()
        e2, s2 = bahth.build("words", toks, False, False)
        h2 = bahth.search(con, e2, s2, False)
        print("    وبلا جذر (السوابق): %d صفحة، %.2f ث" % (len(h2), time.time() - t))
    return 0


if __name__ == "__main__":
    sys.exit(main())
