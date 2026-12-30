#!/usr/bin/env python3
"""修論の文体を、査読付き論文と同じ数え方で数えて比べる（任意）。

使い方:
  python3 scripts/compare.py                       付属の基準（都市計画論文集44本）と比べる
  python3 scripts/compare.py --papers 論文のフォルダ    自分の分野の論文の PDF と比べる（10本以上）

出力: 添削/数え比べ.md
形態素解析は使わず、文字の並びで数えた近似である。論文と修論は長さも作りも違うので、差は「見る所を決める手がかり」で、直す理由にはならない。
"""
import argparse
import collections
import json
import re
import statistics
import sys
import unicodedata
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent

GOTHIC = re.compile(r"Goth|ゴシック|Go(Pro|Pr6|StdN|Std)|Kaku|Hei|Bold|-W[5-9]|Meiryo|YuGo|Medium|-B$", re.I)
STOP = re.compile(r"^[【\[（(<＜《]?\s*(参考文献|引用文献|参考・引用文献|引用・参考文献|参考文献・資料|補注|補\s*注|注釈|脚注|謝辞|謝\s*辞|註|注|注記)\s*[】\]）)>＞》]?\s*$")
CAPTION = re.compile(r"^(図|表|写真|Fig|Table)\s*[-－‐]?\s*[0-9０-９]")
HEADNUM = re.compile(r"^(\d+(\s*[\.．\-－]\s*\d+)*\s*[\.．]?|[（(]\s*\d+\s*[）)]|[①-⑳])\s*\S")
HEADER = re.compile(r"都市計画論文集|Journal of the City Planning|公益社団法人")


def kana(s):
    return len(re.findall(r"[ぁ-ん]", s))


def cjk(s):
    return len(re.findall(r"[ぁ-んァ-ヶ一-龥]", s))


def punct(t):
    """全角のコンマとピリオド（，．）で書かれた論文を、読点と句点にそろえる。数の中のものは残す。"""
    t = re.sub(r"(?<=[0-9０-９])，(?=[0-9０-９]{3})", ",", t)
    t = t.replace("，", "、")
    t = re.sub(r"(?<![0-9０-９])．(?![0-9０-９])", "。", t)
    return t


def page_lines(pg):
    out = []
    for b in pg.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            if abs(l["dir"][0] - 1) > 0.01:
                continue
            spans = [s for s in l["spans"] if s["text"].strip()]
            if spans:
                out.append((l["bbox"], spans))
    return out


def extract(path):
    import fitz
    doc = fitz.open(path)
    c = collections.Counter()
    pages = [page_lines(pg) for pg in doc]
    raw = "".join(s["text"] for lines in pages for _, spans in lines for s in spans)
    extract.style = "，．" if raw.count("，") > raw.count("、") else "、。"
    for lines in pages:
        for _, spans in lines:
            for s in spans:
                k = kana(s["text"])
                if k:
                    c[round(s["size"] * 2) / 2] += k
    if not c:
        return 0.0, []
    size = c.most_common(1)[0][0]

    cands = []  # (page, col, y0, x0, x1, height, text, full)
    for pi, lines in enumerate(pages):
        mid = doc[pi].rect.width / 2
        for bbox, spans in lines:
            full = "".join(s["text"] for s in spans)
            body = [s for s in spans if abs(s["size"] - size) <= 0.3]
            btxt = "".join(s["text"] for s in body)
            norm = unicodedata.normalize("NFKC", full).strip()
            x0, y0, x1, y1 = bbox
            col = 0 if (x0 + x1) / 2 < mid else 1
            if (x1 - x0) > 1.2 * mid:
                col = -1
            is_stop = bool(STOP.match(norm))
            ok = (
                len(btxt.strip()) >= 0.6 * len(full.strip())
                and not all(GOTHIC.search(s["font"]) for s in body)
                and not HEADER.search(norm)
            )
            cands.append(dict(p=pi, col=col, y0=y0, y1=y1, x0=x0, x1=x1, t=unicodedata.normalize("NFKC", punct(btxt)),
                              norm=norm, ok=ok, stop=is_stop))
    body_c = [d for d in cands if d["ok"] and d["col"] >= 0 and kana(d["t"]) >= 5]
    if not body_c:
        return size, []
    widths = [d["x1"] - d["x0"] for d in body_c]
    wtyp = statistics.quantiles(widths, n=10)[7] if len(widths) >= 10 else max(widths)
    lefts = {}
    for col in (0, 1):
        xs = collections.Counter(round(d["x0"]) for d in body_c if d["col"] == col and d["x1"] - d["x0"] >= 0.8 * wtyp)
        if xs:
            lefts[col] = xs.most_common(1)[0][0]
    lh = statistics.median(d["y1"] - d["y0"] for d in body_c)

    cands.sort(key=lambda d: (d["p"], d["col"], d["y0"]))
    npages = len(doc)
    kept, prev = [], None
    for d in cands:
        if d["stop"] and d["p"] >= npages / 2:
            break
        if not d["ok"] or d["col"] not in lefts:
            continue
        left = lefts[d["col"]]
        w = d["x1"] - d["x0"]
        t = d["t"].strip()
        if not t:
            continue
        near_left = abs(d["x0"] - left) <= 3
        indented = 3 < d["x0"] - left <= 16
        follows = prev is not None and prev["p"] == d["p"] and prev["col"] == d["col"] and 0 < d["y0"] - prev["y0"] <= 1.8 * lh
        fullw = w >= 0.8 * wtyp and (near_left or indented) and cjk(t) >= 0.3 * len(t)
        tail = near_left and follows and kana(t) >= 0.1 * len(t)
        single = indented and t.endswith("。") and kana(t) >= 0.2 * len(t)
        if not (fullw or tail or single):
            continue
        if CAPTION.match(t) and "。" not in t:
            continue
        if HEADNUM.match(t) and "。" not in t and w < 0.8 * wtyp:
            continue
        kept.append(t)
        prev = d
    text = re.sub(r"\s+", "", "".join(kept))
    # 半角のピリオドとコンマで書かれた句読点も、句点と読点にそろえる
    text = re.sub(r"(?<=[ぁ-んァ-ヶ一-龥）)」])\.(?=[^0-9a-zA-Z.]|$)", "。", text)
    text = re.sub(r"(?<=[ぁ-んァ-ヶ一-龥）)」]),(?=[ぁ-んァ-ヶ一-龥「（(])", "、", text)
    sents = []
    for s in re.findall(r"[^。]*。", text):
        if 10 <= len(s) <= 400 and kana(s) >= 0.15 * len(s):
            sents.append(s)
    return size, sents


NOUN = r"[一-龥々ァ-ヶーA-Za-z0-9%・.,]+"
LINK = NOUN + r"(?:へ|から|と|で|まで|など|ごと|より|について|として)?の"
CHAIN3 = re.compile(f"(?:{LINK}){{3,}}")
CHAIN2 = re.compile(f"(?:{LINK}){{2}}")

# 文頭のつなぎの語。値が True のものは、直後が読点のときだけ数える
CONJ = {
    "しかしながら": False, "しかし": False, "だが": True, "ところが": False,
    "一方で": False, "一方": True, "他方で": False, "他方": True,
    "これに対して": False, "これに対し": False, "それに対し": False, "逆に": True,
    "また": False, "さらには": False, "さらに": False, "加えて": False, "そして": False,
    "なお": False, "ただし": False, "但し": False,
    "そこで": False, "そのため": False, "このため": False, "したがって": False, "従って": False, "よって": True,
    "その結果": False, "この結果": False, "以上のことから": False, "以上より": False, "以上から": False,
    "以上を踏まえ": False, "このことから": False, "このように": False, "ここで": True, "ここでは": False,
    "つまり": False, "すなわち": False, "具体的には": False, "例えば": False, "たとえば": False,
    "特に": True, "とくに": True, "とりわけ": False,
    "まず": True, "次に": True, "続いて": True, "最後に": True,
    "第一に": False, "第二に": False, "第三に": False, "第1に": False, "第2に": False, "第3に": False,
    "実際に": True, "実際": True, "同様に": True, "むしろ": False,
}
CONJ_ORDER = sorted(CONJ, key=len, reverse=True)
CANON = {"一方で": "一方", "他方で": "他方", "これに対して": "これに対し", "但し": "ただし", "従って": "したがって",
         "たとえば": "例えば", "とくに": "特に", "実際に": "実際", "第1に": "第一に", "第2に": "第二に", "第3に": "第三に",
         "さらには": "さらに", "しかしながら": "しかし"}
OPENER = re.compile(r"^(本研究|本稿|本論文|本章|本節)(では|は)")

ENDS = [  # 上から順に当てる
    ("考えられる", r"(と|も|が|て)?考え(られ)?る$|考えられよう$|考えている$"),
    ("といえる", r"と(も)?(い|言)え(る|よう)$"),
    ("みられる・うかがえる", r"(み|見)られ(る|た)$|(うかが|窺|伺)え(る|た)$|(み|見)てとれる$|読み取れる$"),
    ("わかる・明らかになった", r"(わ|分|判)か(る|った)$|明らかに(し|な|さ)(れ)?(っ)?た$|明らかと(な|さ)(っ|れ)た$|明らかである$|確認(でき|され)(る|た)$|示され(た|る|ている)$"),
    ("推量・可能性（示唆・推察・可能性がある・であろう・うる）", r"示唆(され|す|して)(る|た|いる)?$|推(察|測|定)(され|でき)(る|た)$|可能性が(ある|高い)$|と思われる$|(で)?あろう$|だろう$|かもしれない$|[いきしちにひみりえけせてねれ]うる$|[しり]得る$"),
    ("必要がある・求められる", r"必要(が|で)ある$|必要となる$|求められ(る|ている)$|べきである$|望まれる$|重要である$|課題である$|なければならない$"),
    ("否定", r"(な|無)い$|な(かっ)た$|ず$"),
    ("であった", r"であった$"),
    ("である", r"である$"),
    ("している・されている", r"(て|で)(いる|おり)$"),
    ("した・された（過去）", r"[っいしれえきけげべめせてねじ]た$|んだ$|ていた$"),
    ("する・示す（現在）", r"[るすうくつぶむぐぬ]$"),
]
ENDS = [(n, re.compile(p)) for n, p in ENDS]

LINKS = {
    "における": r"における", "において": r"において", "に関する": r"に関する", "に関して": r"に関して",
    "に対する": r"に対する", "に対して・に対し": r"に対し", "による": r"による", "により・によって": r"により|によって",
    "について": r"について", "として": r"として", "に伴い・に伴う": r"に伴[いうっ]", "を踏まえ": r"を踏まえ",
    "に着目": r"に着目", "に基づ": r"に基づ", "をもとに": r"をもとに|を基に", "を通じ・を通し": r"を通[じし]",
    "に向け": r"に向け", "の観点から": r"の観点から", "にあたり": r"にあた[りっ]", "をめぐ": r"をめぐ|を巡",
}
WORDS = {
    "こと": r"こと", "もの": r"もの", "という": r"という", "を行う": r"を行[うっいわえ]", "ことができる": r"ことができ",
    "うる・得る": r"[いきしちにひみりえけせてねれ]うる|得る", "など": r"など", "され（受け身）": r"され",
    "括弧": r"[（(]",
}


def strip_tail(s):
    s = s.rstrip("。")
    for _ in range(3):
        s2 = re.sub(r"[（(][^（()）]{0,40}[）)]$", "", s)
        s2 = re.sub(r"(注|補注)?\d+[)）]$|\[\d+(,\d+)*\]$", "", s2)
        if s2 == s:
            break
        s = s2
    return s


def end_cat(s):
    t = strip_tail(s)
    for name, rx in ENDS:
        if rx.search(t):
            return name
    return "その他（形容詞・名詞で終わるなど）"


def conj_of(s):
    for w in CONJ_ORDER:
        if s.startswith(w):
            nxt = s[len(w):len(w) + 1]
            if CONJ[w] and nxt != "、":
                continue
            if w == "また" and nxt in "はが":
                continue
            if w == "なお" and nxt in "かさ":
                continue
            return CANON.get(w, w)
    return None


def measure(sents):
    n = len(sents)
    chars = sum(map(len, sents))
    lens = [len(s) for s in sents]
    commas = sum(s.count("、") for s in sents)
    c3 = sum(1 for s in sents if CHAIN3.search(s))
    c2 = sum(1 for s in sents if CHAIN2.search(s) and not CHAIN3.search(s))
    conj = Counter(filter(None, (conj_of(s) for s in sents)))
    ends = Counter(end_cat(s) for s in sents)
    text = "".join(sents)
    m = {
        "文の数": n, "字数": chars,
        "1文の字数（中央値）": statistics.median(lens),
        "80字を超える文（%）": 100 * sum(l > 80 for l in lens) / n,
        "120字を超える文（%）": 100 * sum(l > 120 for l in lens) / n,
        "1文あたりの読点（個）": commas / n,
        "読点から読点までの字数": chars / (commas + n),
        "「の」が3回以上続く文（%）": 100 * c3 / n,
        "「の」が2回続く文（%）": 100 * c2 / n,
        "「の」の数（100字あたり）": 100 * text.count("の") / chars,
        "文頭につなぎの語がある文（100文あたり）": 100 * sum(conj.values()) / n,
        "「本研究では」「本章では」などで始まる文（100文あたり）": 100 * sum(1 for s in sents if OPENER.match(s)) / n,
        "漢字の割合（%）": 100 * len(re.findall(r"[一-龥々]", text)) / chars,
    }
    for name, _ in ENDS:
        m["文末：" + name + "（%）"] = 100 * ends.get(name, 0) / n
    m["文末：その他（形容詞・名詞で終わるなど）（%）"] = 100 * ends.get("その他（形容詞・名詞で終わるなど）", 0) / n
    for k, rx in LINKS.items():
        m["つなぎ：" + k + "（1万字あたり）"] = 1e4 * len(re.findall(rx, text)) / chars
    for k, rx in WORDS.items():
        m["語：" + k + "（1万字あたり）"] = 1e4 * len(re.findall(rx, text)) / chars
    return m, conj


def thesis_sents(path):
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        t = line.strip()
        if not t or t[0] in "|#>" or re.match(r"^(図|表|写真)\s*[0-9０-９]", t):
            continue
        t = re.sub(r"\s+", "", unicodedata.normalize("NFKC", t))
        t = re.sub(r"(?<![0-9])\.(?=$)|．", "。", punct(t)).replace("，", "、")
        for s in re.findall(r"[^。]*。", t):
            if 10 <= len(s) <= 400 and len(re.findall(r"[ぁ-ん]", s)) >= 0.15 * len(s):
                out.append(s)
    return out


def summarize(papers):
    """論文ごとの値から、中央値と10〜90%の幅を出す。"""
    out = {}
    for k in next(iter(papers)):
        if k in ("文の数", "字数"):
            continue
        vals = sorted(m[k] for m in papers)
        q = statistics.quantiles(vals, n=10)
        out[k] = [round(statistics.median(vals), 3), round(q[0], 3), round(q[8], 3)]
    return out


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="修論の文体を査読付き論文と比べる")
    ap.add_argument("--work", default="添削")
    ap.add_argument("--papers", help="比べる論文の PDF を入れたフォルダ")
    a = ap.parse_args()
    files = [p for p in sorted((Path(a.work) / "本文").glob("*.txt")) if not re.search("表紙|参考文献|引用文献|謝辞|付録|補注", p.name)]
    if not files:
        sys.exit("本文がありません。先に extract.py を走らせてください。")

    if a.papers:
        got, used = [], []
        conj = Counter()
        total = 0
        for p in sorted(Path(a.papers).rglob("*.pdf")):
            try:
                _, sents = extract(p)
            except ImportError:
                sys.exit("PDF を読むには PyMuPDF が要ります: pip install pymupdf")
            except Exception as e:  # noqa: BLE001
                print(f"読めない: {p.name}（{e}）")
                continue
            if len(sents) < 30:
                print(f"文を30以上取り出せないので外す: {p.name}")
                continue
            m, c = measure(sents)
            got.append(m)
            conj.update(c)
            total += len(sents)
            used.append(p.name)
        if len(got) < 10:
            sys.exit(f"使えた論文が{len(got)}本です。10本以上で比べてください。")
        ref = dict(名前=f"{a.papers} の{len(got)}本", 項目=summarize(got), 文頭の語={k: round(100 * v / total, 2) for k, v in conj.most_common(25)})
    else:
        ref = json.loads((HERE.parent / "reference" / "cpij44.json").read_text(encoding="utf-8"))

    chapters, everything = {}, []
    for p in files:
        s = thesis_sents(p)
        if len(s) >= 10:
            chapters[re.sub(r"^\d+_", "", p.stem).split("_")[0]] = measure(s)[0]
        everything += s
    if len(everything) < 50:
        sys.exit("比べるには本文の文が少なすぎます。")
    thesis, tconj = measure(everything)
    names = list(chapters)
    f = lambda x: f"{x:.1f}" if abs(x) < 100 else f"{x:.0f}"

    out_rows, in_rows = [], []
    for k, (med, lo, hi) in ref["項目"].items():
        v = thesis[k]
        row = f"| {k} | {f(med)} | {f(lo)}〜{f(hi)} | {f(v)} | " + " | ".join(f(chapters[c][k]) for c in names) + " |"
        (out_rows if v < lo or v > hi else in_rows).append(row)
    head = "| 項目 | 論文の中央値 | 10〜90%の幅 | 修論 | " + " | ".join(names) + " |\n|" + "---|" * (4 + len(names))
    L = ["# 査読付き論文との数え比べ", "", f"比べた論文：{ref['名前']}。修論：{len(everything):,}文。", "",
         "形態素解析を使わない近似。論文は数ページ、修論は数十ページなので、文の長さなどはこの違いでも差が出る。差は見る所を決める手がかりとして使う。", "",
         f"## 幅の外にあった項目（{len(out_rows)}）", "", head, *out_rows, "", "## 文頭のつなぎの語（100文あたり）", "", "| 語 | 論文 | 修論 |", "|---|---|---|"]
    L += [f"| {w} | {v:.1f} | {100 * tconj[w] / len(everything):.1f} |" for w, v in list(ref["文頭の語"].items())[:15]]
    L += ["", f"## 幅の中にあった項目（{len(in_rows)}）", "", head, *in_rows]
    out = Path(a.work) / "数え比べ.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:8 + len(out_rows)]))
    print(f"表：{out}")


if __name__ == "__main__":
    main()
