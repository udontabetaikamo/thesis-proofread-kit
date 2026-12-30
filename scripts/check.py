#!/usr/bin/env python3
"""添削の返事を、修論の本文と機械で照らす。

使い方:
  python3 scripts/check.py 添削/返事/第1章_1.txt              照合の表を作る
  python3 scripts/check.py 添削/返事/第1章_1.txt --pick 3,4,8  選んだ番号の「前→後」の一覧を作る

返事の形は README の「返し方」のとおり（【1】節：元：種類：強さ：案：理由：）。
見ること
  1. 「元」の文が本文にあるか（一致／ほぼ一致／本文にない）
  2. 「案」で数や文献番号が変わっていないか
  3. 決まり.md の「残す語」が消えていないか・足されていないか、「入れない語」が入っていないか
  4. 同じ文がほかの所にもあるか（1か所だけ直すとずれる）
印の付かなかった指摘も、意味が変わっていないか・本人の決めた形を崩さないかは、1件ずつ読んで判断する。
"""
import argparse
import difflib
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

FIELDS = ["節", "元", "種類", "強さ", "案", "理由"]


def norm(s):
    s = unicodedata.normalize("NFKC", s).replace("**", "")
    return re.sub(r"\s+", "", s)


def word_list(rules, heading):
    m = re.search(rf"^#+\s*{re.escape(heading)}.*?\n+```[^\n]*\n(.*?)```", rules, re.S | re.M)
    if not m:
        return []
    return [norm(w) for w in m.group(1).splitlines() if w.strip() and not w.strip().startswith("（")]


def parse(reply):
    reply = reply.replace("\r\n", "\n")
    blocks = re.split(r"(?m)^[\s#*>]*【\s*([0-9０-９]+)\s*】[\s*]*$", reply)
    items = []
    for i in range(1, len(blocks), 2):
        item = {"番号": str(int(unicodedata.normalize("NFKC", blocks[i])))}
        for j, f in enumerate(FIELDS):
            rest = "|".join(FIELDS[j + 1:]) or "(?!)"
            m = re.search(rf"(?ms)^[\s*\-・]*{f}[\s*]*[:：][\s*]*(.*?)(?=^[\s*\-・]*(?:{rest})[\s*]*[:：]|^[\s*]*見た範囲|\Z)", blocks[i + 1])
            item[f] = m.group(1).strip().strip("`") if m else ""
        items.append(item)
    return items


def numbers(s):
    return Counter(re.findall(r"\d[\d,]*(?:\.\d+)?", unicodedata.normalize("NFKC", s)))


def nearest(q, sentences):
    grams = {q[i:i + 2] for i in range(len(q) - 1)}
    scored = []
    for s in sentences:
        g = {s[i:i + 2] for i in range(len(s) - 1)}
        if grams and g:
            scored.append((len(grams & g) / len(grams | g), s))
    best = (0.0, "")
    for _, s in sorted(scored, reverse=True)[:15]:
        r = difflib.SequenceMatcher(None, q, s, autojunk=False).ratio()
        if r > best[0]:
            best = (r, s)
    return best


def diff_text(quote, body):
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, quote, body, autojunk=False).get_opcodes():
        if op != "equal":
            out.append(f"本文「{body[j1:j2]}」／引用「{quote[i1:i2]}」")
    return "、".join(out[:4])


def cell(s):
    return s.replace("|", "｜").replace("\n", " ")


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="添削の返事を本文と照らす")
    ap.add_argument("reply")
    ap.add_argument("--work", default="添削", help="extract.py の出力のフォルダ")
    ap.add_argument("--pick", help="選んだ番号（例 3,4,8 か 1-5,9）。前→後の一覧を作る")
    a = ap.parse_args()
    work, reply_path = Path(a.work), Path(a.reply)
    files = sorted((work / "本文").glob("*.txt"))
    if not files:
        sys.exit(f"{work / '本文'} に本文がありません。先に extract.py を走らせてください。")
    raw = "\n".join(f.read_text(encoding="utf-8") for f in files)
    body = norm(raw)
    sentences = [norm(s) for s in re.split(r"(?<=。)|\n", raw) if len(norm(s)) > 5]
    rp = work / "決まり.md"
    rules = rp.read_text(encoding="utf-8") if rp.exists() else ""
    keep, banned = word_list(rules, "残す語"), word_list(rules, "入れない語")
    report = work / "取り出しの報告.md"
    from_pdf = report.exists() and ".pdf" in report.read_text(encoding="utf-8").splitlines()[0].lower()

    reply = reply_path.read_text(encoding="utf-8-sig")
    items = parse(reply)
    if not items:
        sys.exit("【1】の形の指摘が1件も読めませんでした。返し方の形を確かめてください。")

    if a.pick:
        want = []
        for part in re.split(r"[,、\s]+", unicodedata.normalize("NFKC", a.pick).strip()):
            m = re.fullmatch(r"(\d+)(?:[-~](\d+))?", part)
            if not m:
                sys.exit(f"番号を読めません: {part}")
            want += range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1)
        have = {it["番号"]: it for it in items}
        missing = [n for n in want if str(n) not in have]
        if missing:
            sys.exit("返事にない番号です: " + "、".join(map(str, missing)))
        L = [f"# 直しの一覧（{reply_path.stem}、{len(want)}件）", "",
             "「前」の文を、いまの原稿で検索し、1か所だけ見つかったら「後」に置き換える。見つからない場合と2か所以上ある場合は、直さずに確かめる。", ""]
        for n in want:
            it = have[str(n)]
            c = body.count(norm(it["元"]))
            warn = "" if c == 1 else f"　※取り出した本文には{c}か所"
            L += [f"## ({n}) {it['節']}{warn}", "", f"前：{it['元']}", "", f"後：{it['案']}", "", f"理由：{it['理由']}", ""]
        out = reply_path.with_name(reply_path.stem + "_直しの一覧.md")
        out.write_text("\n".join(L), encoding="utf-8")
        print(f"{len(want)}件：{out}")
        return

    rows, count, seen = [], Counter(), {}
    for it in items:
        src, fix, notes = norm(it["元"]), norm(it["案"]), []
        table = "数と表" in it["種類"]
        if src and src in body:
            match = "一致"
        elif src:
            ratio, near = nearest(src, sentences)
            match = "ほぼ一致" if ratio >= 0.9 else "本文にない"
            notes.append("引用が本文と違う：" + diff_text(src, near) if match == "ほぼ一致" else f"最も近い文との一致 {ratio:.0%}")
        else:
            match = "本文にない"
            notes.append("元の文が書かれていない")
        count[match] += 1
        if match != "本文にない" and not table:
            if not fix:
                notes.append("案が書かれていない")
            elif fix == src:
                notes.append("案が元の文と同じ")
            else:
                if numbers(src) != numbers(fix):
                    notes.append("数が変わる")
                lost = [w for w in keep if src.count(w) and not fix.count(w)]
                added = [w for w in keep if fix.count(w) and not src.count(w)]
                bad = [w for w in banned if fix.count(w) > src.count(w)]
                if lost:
                    notes.append("残す語が消える：" + "・".join(lost))
                if added:
                    notes.append("残す語が足される：" + "・".join(added))
                if bad:
                    notes.append("入れない語が入る：" + "・".join(bad))
        if match != "本文にない":
            n = body.count(src)
            if n > 1 and len(src) > 12:
                notes.append(f"同じ文が{n}か所にある")
            if src in seen:
                notes.append(f"【{seen[src]}】と同じ文への指摘")
            seen.setdefault(src, it["番号"])
        if from_pdf and re.search("誤字|脱字|抜け|欠落|重複", it["種類"] + it["理由"]):
            notes.append("PDF の紙面で確かめる")
        verdict = "外す（読み違い）" if match == "本文にない" else ("印あり" if notes else "次へ")
        count[verdict] += 1
        rows.append((it, verdict, notes))

    L = [f"# 照合の結果（{reply_path.name}）", "",
         f"指摘 {len(items)}件：本文と一致 {count['一致']}件、ほぼ一致 {count['ほぼ一致']}件、本文にない {count['本文にない']}件。",
         f"印あり {count['印あり']}件、印なし {count['次へ']}件。", ""]
    if not keep:
        L += ["決まり.md に「残す語」の一覧がないので、語の照合はしていない。", ""]
    L += ["| 番号 | 節 | 種類 | 強さ | 機械の判定 | 印 | 元 | 案 | 理由 |", "|---|---|---|---|---|---|---|---|---|"]
    for it, verdict, notes in rows:
        L.append("| " + " | ".join(cell(x) for x in (it["番号"], it["節"], it["種類"], it["強さ"], verdict,
                                                     "／".join(notes), it["元"], it["案"], it["理由"])) + " |")
    m = re.search(r"見た範囲[*\s]*[:：].*", reply)
    L += ["", m.group(0) if m else "「見た範囲」の行が返事にない。最後まで見たかを確かめる。"]
    out = reply_path.with_name(reply_path.stem + "_照合.md")
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[2:4]))
    for it, verdict, notes in rows:
        if notes:
            print(f"【{it['番号']}】{verdict}：{'／'.join(notes)}")
    print(f"表：{out}")


if __name__ == "__main__":
    main()
