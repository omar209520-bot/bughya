#!/usr/bin/env python3
"""قياسُ اقتراح القاموس للكلمة التي سقط منها حرفٌ أو زاد فيها حرفٌ أو تبدّل نقطُها، بالمحاكاة (تعمل على أيّ جهاز).

    python tests/measure_near.py كتاب1.txt,كتاب2.txt كتاب_الاختبار.txt [--save اسم]

القاموسُ وفهرسُ الأزواج من الكتب الأولى (نصوصٌ عربيّةٌ عامّة، كنصوص OpenITI)، في مجلّدٍ مؤقّت لا يمسّ مكتبتك.
ثمّ تُفسَد كلماتٌ من كتاب الاختبار، كلٌّ بخطأٍ واحد: حرفٌ يسقط (نصفُها)، أو نقطٌ يتبدّل (ثلاثةُ أعشار)، أو حرفٌ يزيد،
وتُعلَّم بين جارتيها الصحيحتين كما تعلّمها الصفحة (lexicon.marks مع alts)، ويُقابَل الاقتراحُ بالكلمة الأصليّة:
  - الكلمةُ التي صارت مجهولة (_near): اقتراحٌ صحيح، أو خاطئ، أو لا اقتراح؛
  - والتي صارت كلمةً أخرى معروفة (_odd): عُلّمت باقتراحٍ صحيح، أو خاطئ، أو لم تُعلَّم؛
  - وفي نصٍّ سليم: كم كلمةً صحيحةً عُلّمت غريبةً (علاماتٌ كاذبة)، وكم كلمةً صحيحةً لا يعرفها القاموس اقتُرح لها بديل.
"""
import argparse
import collections
import json
import os
import pathlib
import random
import re
import sys
import tempfile
import time

os.environ["BUGHYA_HOME"] = tempfile.mkdtemp(prefix="bughya-near-")       # قبل استيراد common
ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "app"))
import arabic  # noqa: E402
import common  # noqa: E402
import lexicon  # noqa: E402

WORD = re.compile("[ء-ي]+")


def words_of(path: str) -> list:
    out = []
    for line in open(path, encoding="utf-8"):
        if not line.startswith("#META"):
            out += WORD.findall(re.sub(r"PageV\d+P\d+|ms\d+", " ", line))
    return [arabic.normalize(w) for w in out]


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("test")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--save")
    ap.add_argument("--before", action="store_true", help="كما كان قبل الحرف الساقط: لا اقتراحَ للمجهولة، ولا حرفَ ساقطًا في السياق")
    a = ap.parse_args()
    if a.before:
        lexicon._near = lambda *x, **y: None
        lexicon.GAP_SIDES = 3
    words, chains = collections.Counter(), []
    for f in a.lib.split(","):
        chains.append(words_of(f))
    index = lexicon._Index(sum(len(w) + 1 for ws in chains for w in ws))
    for ws in chains:
        for k in range(0, len(ws), 300):
            index.chain(ws[k:k + 300])
        words.update(w for w in ws if len(w) > 1)
    index.write()
    common.write_json(lexicon.PATH, {"words": dict(words), "lib": len(words)})
    lex = lexicon._load()
    test = words_of(a.test)[3000:]
    rnd = random.Random(a.seed)
    unknown = {op: collections.Counter() for op in ("سقط", "زاد", "نقط")}
    known = {op: collections.Counter() for op in ("سقط", "زاد", "نقط")}
    n = 0
    for j in rnd.sample(range(1, len(test) - 1), min(20000, len(test) - 2)):
        w = test[j]
        if len(w) < 3 or not lexicon._known(w, lex):
            continue
        r = rnd.random()
        if r < 0.5:
            i = rnd.randrange(len(w))
            bad, op = w[:i] + w[i + 1:], "سقط"
        elif r < 0.8:
            opts = [w[:i] + d + w[i + 1:] for i, c in enumerate(w) for d in lexicon._DOT.get(c, "") if d != c]
            if not opts:
                continue
            bad, op = rnd.choice(opts), "نقط"
        else:
            i = rnd.randrange(len(w) + 1)
            bad, op = w[:i] + rnd.choice(lexicon.LETTERS) + w[i:], "زاد"
        alts = [None] * 3
        m = lexicon.marks([test[j - 1], bad, test[j + 1]], alts=alts)
        sug = "".join(WORD.findall(arabic.normalize(lexicon.suggest(bad, alts[1])))) if alts[1] else None
        if m[1] == 1:
            unknown[op]["لا اقتراح" if sug is None else "صحيح" if sug == w else "خاطئ"] += 1
        else:
            known[op]["لم تُعلَّم" if m[1] == 0 or sug is None else "صحيح" if sug == w else "خاطئ"] += 1
        n += 1
        if n >= 6000:
            break
    clean = collections.Counter()
    for k in range(0, min(len(test), 30000), 200):
        toks = test[k:k + 200]
        alts = [None] * len(toks)
        for mm, al, t in zip(lexicon.marks(toks, alts=alts), alts, toks):
            clean["كلمات"] += 1
            if mm == 2:
                clean["علاماتٌ كاذبة"] += 1
            if mm == 1 and len(t) >= 3:
                clean["مجهولةٌ صحيحة"] += 1
                clean["اقتُرح لها بديل"] += bool(al)
    pc = lambda c, k: "%d%%" % round(100 * c.get(k, 0) / max(1, sum(c.values())))
    print("القاموس: %d كلمة" % len(words))
    for title, res, keys in (("كلماتٌ صارت مجهولة", unknown, ("صحيح", "خاطئ", "لا اقتراح")),
                             ("كلماتٌ صارت كلمةً أخرى معروفة", known, ("صحيح", "خاطئ", "لم تُعلَّم"))):
        print(title)
        for op, c in res.items():
            print("  %s (%d): %s" % (op, sum(c.values()), "، ".join("%s %s" % (k, pc(c, k)) for k in keys)))
    print("نصٌّ سليم (%d كلمة): علاماتٌ كاذبة %d؛ ومن %d كلمةٍ صحيحةٍ لا يعرفها القاموس اقتُرح لـ%d بديل"
          % (clean["كلمات"], clean["علاماتٌ كاذبة"], clean["مجهولةٌ صحيحة"], clean["اقتُرح لها بديل"]))
    if a.save:
        (ROOT / "results" / (a.save + ".json")).write_text(json.dumps(
            {"date": time.strftime("%Y-%m-%d %H:%M"), "lexicon_words": len(words), "seed": a.seed,
             "unknown": {k: dict(v) for k, v in unknown.items()}, "known": {k: dict(v) for k, v in known.items()},
             "clean": dict(clean), "near_min": lexicon.NEAR_MIN, "near_lead": lexicon.NEAR_LEAD,
             "gap_sides": lexicon.GAP_SIDES, "before": a.before}, ensure_ascii=False, indent=1), encoding="utf-8")
        print("حُفظ: tests/results/%s.json" % a.save)
    return 0


if __name__ == "__main__":
    sys.exit(main())
