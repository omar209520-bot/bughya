"""رفُّ «كتبي»: يجمع ملفّات الكتاب الواحد (أجزاءه) في بطاقةٍ واحدة. للعرض وحده؛ لا يغيّر عنوانًا ولا عزوًا ولا بحثًا.

يُجمع ما كان في مجلّدٍ واحد من: ملفّاتٍ لا تختلف أسماؤها إلّا بالأرقام («MAT01»، «MAT02»)، أو ملفّاتٍ لها العنوانُ نفسه.
والأسماءُ التي لا حروفَ فيها («01»، «02») لا تُجمع إلّا إن كانت هي المجلّدَ كلَّه؛ فاسمُ المجلّد حينئذٍ اسمُ الكتاب.
وقد يخطئ الجمعُ (طبعتان بعنوانٍ واحد)، فللمستخدم أن يفصل، ويُحفظ ما فصله في raff.json.
"""
import collections
import re
from pathlib import PureWindowsPath

import arabic
import common
import store

FILE = common.DATA / "raff.json"


def split_ids() -> list:
    v = common.read_json(FILE, [])
    return [i for i in v if isinstance(i, int)] if isinstance(v, list) else []


def set_split(ids, on: bool) -> None:
    now = set(split_ids())
    now = now | set(ids) if on else now - set(ids)
    common.write_json(FILE, sorted(now))


def _nums(s: str) -> list:
    return [int(x) for x in re.findall(r"\d+", s)]


def _clean(name: str) -> str:
    """اسمُ المجلّد عنوانًا: بلا رمز التنزيل في أوّله، ولا مدى الأجزاء في آخره."""
    n = re.sub(r"^[A-Za-z]+\d+\s*", "", name)
    n = re.sub(r"[-–\s]*\d+\s*[-–]\s*\d+\s*$", "", n).strip(" -–")
    return n or name


def groups(rows, keep_split: bool = True) -> dict:
    """{رقم الكتاب: (مفتاح المجموعة، اسمُها، ترتيبُه فيها، أاسمُها غيرُ واضح)} لما جُمع وحده."""
    skip = set(split_ids()) if keep_split else set()
    rows = [r for r in rows if r["state"] != "duplicate"]
    info, size = {}, collections.Counter()
    for r in rows:
        p = PureWindowsPath(r["path"] or "")
        info[r["id"]] = (str(p.parent), p.parent.name, p.stem)
        size[str(p.parent)] += 1
    sets = collections.defaultdict(list)
    for r in rows:
        folder, _, stem = info[r["id"]]
        if r["series"]:
            key = ("سلسلة", "", r["series"])
        elif store.unclear_title(r):
            key = ("ملفّات", folder, re.sub(r"\d+", "#", stem))
        else:
            key = ("عنوان", folder, r["title"] or "")
        sets[key].append(r)
    out = {}
    for key, v in sets.items():
        kind, folder, stem = key
        unclear, name = False, stem
        if len(v) < 2:
            continue
        if kind == "ملفّات":
            whole = size[folder] - len(v) <= 1
            if whole:
                name = _clean(info[v[0]["id"]][1])
                rest = [r for r in rows if info[r["id"]][0] == folder and r not in v]     # جزءٌ سُمّي وحده بعنوان الكتاب
                for r in rest:
                    t = arabic.normalize(re.sub(r"\(.*?\)", "", r["title"] or "")).strip()
                    if len(t) > 5 and t in arabic.normalize(name):
                        v = v + [r]
            elif not re.search(r"[^\W\d_]", stem):
                continue
            unclear = not any("\u0600" <= c <= "\u06ff" for c in name)
            if unclear:
                name = stem.replace("#", "").strip(" -_") or stem
        v = [r for r in v if r["id"] not in skip]
        if len(v) < 2:
            continue
        v.sort(key=lambda r: (r["volume"] or 0, _nums(info[r["id"]][2]), r["id"]))
        for i, r in enumerate(v):
            out[r["id"]] = ("م%d" % min(x["id"] for x in v), name, i, unclear)
    return out
