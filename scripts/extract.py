#!/usr/bin/env python3
"""修論のファイル（docx / pdf / txt / md）を、章ごとのテキストに分ける。

使い方:  python3 scripts/extract.py 修論.pdf [--out 添削]
出力:    添削/本文/00_概要.txt, 01_第1章_序論.txt, …
         添削/取り出しの報告.md（文字数、章、確かめたほうがよい所）
         添削/紙面.txt（pdf のときだけ。目次、表、脚注を含む全ページの文字）

- docx と txt / md は、Python の標準の機能だけで読める。pdf は PyMuPDF が要る（pip install pymupdf）。
- 元のファイルは読むだけで、書き換えない。
- pdf では、本文と違う大きさの文字（図表の中、脚注）と、ヘッダー、ページ番号、目次を外す。
"""
import argparse
import collections
import re
import statistics
import sys
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

CJK = r"\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef"
KANJI_NUM = "0-9０-９一二三四五六七八九十"
CHAPTER = re.compile(rf"^第\s*[{KANJI_NUM}]+\s*[章部編]")
SECTION = re.compile(r"^[0-9０-９]+(?:\s*[.．\-－‐]\s*[0-9０-９]+)+[.．]?(?![0-9０-９%])")
NUM_HEAD = re.compile(r"^[0-9０-９]{1,2}\s*[.．]?\s*[^\s0-9０-９.．,，%％年月日件人棟]")
NAMED = re.compile(
    r"^(概要|要旨|論文概要|論文要旨|梗概|abstract|はじめに|序論|序章|結論|終章|おわりに|謝辞|参考文献|引用文献|"
    r"参考文献一覧|付録|付属資料|補注|図表一覧|図表目次)$", re.I)
CONTENTS = re.compile(r"^(目次|図目次|表目次|図表目次|contents)$", re.I)
CAPTION = re.compile(r"^(図|表|写真|Fig\.?|Figure|Table)\s*[-－‐]?\s*[0-9０-９]", re.I)
LEADER = re.compile(r"[.．・·･…‥]{4,}|…{2,}|(?:\. ){4,}|\t\s*[0-9]+$")


def nfkc(s):
    return unicodedata.normalize("NFKC", s)


def kana(s):
    return len(re.findall(r"[ぁ-んァ-ヶ]", s))


def tidy(s):
    """日本語の字の隣にある空白（組版で入るもの）を除く。英単語の間の空白は残す。"""
    s = s.replace("\u00a0", " ").replace("\u200b", "")
    s = re.sub(r"[\u2e80-\u2fdf]", lambda m: nfkc(m.group(0)), s)  # PDF に混ざる部首の字（⽂ → 文）
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(rf"(?<=[{CJK}]) (?=\S)|(?<=\S) (?=[{CJK}])", "", s)
    return s.strip()


def join(a, b):
    """行をつなぐ。英単語どうしの切れ目にだけ空白を入れる。"""
    a, b = a.rstrip(), b.lstrip()
    if re.search(r"[A-Za-z,;]$", a) and re.match(r"[A-Za-z(]", b):
        return a + " " + b
    return a + b


# ---------------------------------------------------------------- docx

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
SKIP_TAGS = {W + "pPr", W + "rPr", W + "del", W + "moveFrom", W + "txbxContent", W + "instrText",
             "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"}


def docx_text(node):
    out = []
    for c in node:
        if c.tag in SKIP_TAGS:
            continue
        if c.tag == W + "r":
            v = c.find(f"{W}rPr/{W}vanish")  # 隠し文字
            if v is not None and v.get(W + "val") not in ("0", "false"):
                continue
        if c.tag in (W + "t", M + "t"):
            out.append(c.text or "")
        elif c.tag == W + "tab":
            out.append("\t")
        elif c.tag in (W + "br", W + "cr"):
            out.append(" ")
        elif c.tag == W + "noBreakHyphen":
            out.append("-")
        else:
            out.append(docx_text(c))
    return "".join(out)


def docx_styles(z):
    """段落のスタイルごとに、見出しの段（1〜9）・目次か・自動の番号が付くかを調べる。"""
    info = {}
    if "word/styles.xml" not in z.namelist():
        return info
    raw = {}
    for s in ET.fromstring(z.read("word/styles.xml")).iter(W + "style"):
        name = s.find(W + "name")
        name = (name.get(W + "val") if name is not None else "").lower()
        based = s.find(W + "basedOn")
        lvl = s.find(f"{W}pPr/{W}outlineLvl")
        num = s.find(f"{W}pPr/{W}numPr/{W}numId")
        m = re.match(r"(?:heading|見出し)\s*([1-9])$", name)
        level = int(m.group(1)) if m else (int(lvl.get(W + "val")) + 1 if lvl is not None else None)
        raw[s.get(W + "styleId")] = (level, name, num.get(W + "val") if num is not None else None,
                                     based.get(W + "val") if based is not None else None)

    def resolve(sid, depth=0):
        if sid not in raw or depth > 12:
            return None, "", None
        level, name, num, based = raw[sid]
        if level is None or num is None:
            blevel, _, bnum = resolve(based, depth + 1)
            level = blevel if level is None else level
            num = bnum if num is None else num
        return level, name, num

    for sid in raw:
        info[sid] = resolve(sid)
    return info


def read_docx(path):
    lines, notes = [], []
    with zipfile.ZipFile(path) as z:
        styles = docx_styles(z)
        root = ET.fromstring(z.read("word/document.xml"))
    boxes = sum(1 for _ in root.iter(W + "txbxContent"))
    changed = sum(1 for t in (W + "ins", W + "del") for _ in root.iter(t))
    counter = [0] * 10

    def walk(node):
        for el in node:
            if el.tag == W + "p":
                para(el)
            elif el.tag == W + "tbl":
                for tr in el.iter(W + "tr"):
                    cells = [tidy(" ".join(docx_text(p) for p in tc.iter(W + "p"))) for tc in tr.findall(W + "tc")]
                    if any(cells):
                        lines.append("| " + " | ".join(c.replace("|", "｜") for c in cells) + " |")
                lines.append("")
            elif el.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "moveTo"):
                walk(el)

    def para(p):
        text = tidy(docx_text(p))
        if not text:
            return
        st = p.find(f"{W}pPr/{W}pStyle")
        level, name, num = styles.get(st.get(W + "val") if st is not None else "", (None, "", None))
        own = p.find(f"{W}pPr/{W}numPr/{W}numId")
        num = own.get(W + "val") if own is not None else num
        if name.startswith(("toc", "目次")) or LEADER.search(docx_text(p)):
            return
        plain = nfkc(text)
        if CAPTION.match(plain) and len(plain) < 160 and not plain.endswith("。"):
            lines.append(text)
        elif level and level <= 6 and len(plain) < 100:
            if num and num != "0" and not (CHAPTER.match(plain) or SECTION.match(plain)):
                counter[level] += 1
                for i in range(level + 1, 10):
                    counter[i] = 0
                text = (f"第{counter[1]}章" if level == 1 else ".".join(str(c) for c in counter[1:level + 1])) + "　" + text
            lines.append("#" * level + " " + text)
        elif not level and (CHAPTER.match(plain) or NAMED.match(plain)) and len(plain) < 45 and "。" not in plain:
            lines.append("# " + text)
        elif not level and SECTION.match(plain) and len(plain) < 60 and "。" not in plain:
            lines.append("## " + text)
        else:
            lines.append(text)

    walk(root.find(W + "body"))
    if boxes:
        notes.append(f"テキストボックスの中の文字（{boxes}か所）は取り出していない。図の中の文字は Word か PDF で見る。")
    if changed:
        notes.append(f"変更履歴が残っている（{changed}か所）。追加した文字は含め、削除した文字は外した。")
    return lines, notes


# ---------------------------------------------------------------- pdf

def pdf_rows(page):
    """同じ高さに並ぶ文字のまとまりを、1行にまとめる。"""
    frags = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            if abs(l["dir"][0] - 1) > 0.01:
                continue
            spans = [s for s in l["spans"] if s["text"].strip()]
            if spans:
                frags.append(dict(x0=min(s["bbox"][0] for s in spans), x1=max(s["bbox"][2] for s in spans),
                                  y0=l["bbox"][1], y1=l["bbox"][3], spans=spans))
    return frags


def merge_rows(frags, size):
    frags = sorted(frags, key=lambda f: ((f["y0"] + f["y1"]) / 2, f["x0"]))
    rows = []
    for f in frags:
        mid = (f["y0"] + f["y1"]) / 2
        if rows and abs(rows[-1]["mid"] - mid) < 0.35 * size:
            rows[-1]["parts"].append(f)
        else:
            rows.append(dict(mid=mid, parts=[f]))
    out = []
    for r in rows:
        parts = sorted(r["parts"], key=lambda f: f["x0"])
        text, gap, last = "", 0.0, None
        count = collections.Counter()
        for f in parts:
            if last is not None:
                g = f["x0"] - last
                gap = max(gap, g)
                text += "　" if g > 0.8 * size else ""
            text += "".join(s["text"] for s in f["spans"])
            last = f["x1"]
            for s in f["spans"]:
                # かなを重く数える（行の中の小さい文献番号に引きずられないように）
                count[round(s["size"] * 2) / 2] += len(s["text"].strip()) + 20 * kana(s["text"])
        out.append(dict(x0=parts[0]["x0"], x1=parts[-1]["x1"], y0=min(f["y0"] for f in parts),
                        y1=max(f["y1"] for f in parts), text=text, size=count.most_common(1)[0][0], gap=gap))
    return out


def read_pdf(path):
    try:
        import fitz
    except ImportError:
        sys.exit("PDF を読むには PyMuPDF が要ります。次を実行してからやり直してください: pip install pymupdf\n"
                 "入れられない場合は、Word のファイル（.docx）か、テキスト（.txt）を渡してください。")
    try:
        doc = fitz.open(path)
    except Exception as e:
        sys.exit(f"PDF を開けません（{e}）。ファイルが空か、壊れている可能性があります。")
    if doc.needs_pass:
        sys.exit("PDF にパスワードがかかっています。外したものを渡してください。")
    notes, sizes = [], collections.Counter()
    pages = [pdf_rows(p) for p in doc]
    vertical = 0
    for p, frags in zip(doc, pages):
        for f in frags:
            for s in f["spans"]:
                sizes[round(s["size"] * 2) / 2] += kana(s["text"])
        vertical += sum(1 for b in p.get_text("dict")["blocks"] for l in b.get("lines", []) if abs(l["dir"][0]) < 0.1)
    if not sizes or sum(sizes.values()) < 20 * len(doc):
        sys.exit("この PDF からは文字をほとんど読めません（画像の PDF の可能性があります）。"
                 "Word のファイル（.docx）か、テキスト（.txt）を渡してください。")
    size = sizes.most_common(1)[0][0]
    # 概要だけ文字の大きさが違う論文があるので、ページごとの本文の大きさも求める
    psize = []
    for frags in pages:
        c = collections.Counter()
        for f in frags:
            for s in f["spans"]:
                c[round(s["size"] * 2) / 2] += kana(s["text"])
        top = c.most_common(1)[0] if c else (size, 0)
        ok = top[1] >= 150 and top[1] >= 0.7 * sum(c.values()) and size - 0.6 <= top[0] <= size + 2.5
        psize.append(top[0] if ok else size)
    if vertical > 5 * len(doc):
        notes.append("縦書きの文字が多い。縦書きの行は取り出していない。")

    # 2段組みか：本文の行の幅がページの半分より狭い行が大半なら2段とみなす
    widths = [(f["x1"] - f["x0"]) / p.rect.width for p, fr in zip(doc, pages) for f in fr
              if abs(f["spans"][0]["size"] - size) < 0.6 and kana("".join(s["text"] for s in f["spans"])) >= 8]
    two = bool(widths) and statistics.quantiles(widths, n=10)[8] < 0.48 if len(widths) > 10 else False
    if two:
        notes.append("2段組みとして読んだ。段の継ぎ目で文が切れていないかを確かめる。")

    rows = []
    for pi, (p, frags) in enumerate(zip(doc, pages)):
        cols = [frags]
        shift = psize[pi] - size
        if two:
            mid = p.rect.width / 2
            cols = [[f for f in frags if (f["x0"] + f["x1"]) / 2 < mid], [f for f in frags if (f["x0"] + f["x1"]) / 2 >= mid]]
        for ci, col in enumerate(cols):
            for r in merge_rows(col, size):
                r.update(page=pi, col=ci, top=r["y0"] / p.rect.height, bottom=r["y1"] / p.rect.height)
                r["size"] -= shift
                r["text"] = tidy(r["text"])
                r["plain"] = nfkc(r["text"]).strip()
                if r["plain"]:
                    rows.append(r)

    # ヘッダーとフッター：ページの上下の端にあり、数字だけの行か、多くのページで繰り返される行
    edge = collections.Counter(re.sub(r"\d+", "#", r["plain"]) for r in rows if r["top"] < 0.09 or r["bottom"] > 0.91)
    many = max(3, 0.15 * len(doc))

    def is_edge(r):
        if not (r["top"] < 0.09 or r["bottom"] > 0.91):
            return False
        return bool(re.fullmatch(r"[-‐–—\s]*([0-9]+|[ivxl]+)[-‐–—\s]*", r["plain"], re.I)) \
            or edge[re.sub(r"\d+", "#", r["plain"])] >= many

    # 目次のページ：点線の行が5行以上あるか、「目次」の題のあるページ
    lead = collections.Counter(r["page"] for r in rows if LEADER.search(r["text"]))
    skip = {pg for pg, n in lead.items() if n >= 5}
    skip |= {r["page"] for r in rows if CONTENTS.match(re.sub(r"\s", "", r["plain"])) and r["size"] >= size}

    # 点線のない目次：章や節の題が4行以上あり、句点のある行がないページ
    heads, stops = collections.Counter(), collections.Counter()
    for r in rows:
        heads[r["page"]] += bool((CHAPTER.match(r["plain"]) or SECTION.match(r["plain"])) and len(r["plain"]) < 70)
        stops[r["page"]] += "。" in r["plain"]
    skip |= {pg for pg, n in heads.items() if n >= 4 and not stops[pg]}

    body = [r for r in rows if abs(r["size"] - size) <= 0.6 and r["page"] not in skip and kana(r["plain"]) >= 8]
    left, right = {}, {}
    for ci in {r["col"] for r in body}:
        # 奇数ページと偶数ページで余白が違う場合があるので、ページの偶奇ごとに求める
        for odd in (0, 1):
            sel = [r for r in body if r["col"] == ci and r["page"] % 2 == odd]
            if not sel:
                continue
            w = statistics.quantiles([r["x1"] - r["x0"] for r in sel], n=10)[7] if len(sel) > 9 else max(r["x1"] - r["x0"] for r in sel)
            full = [r for r in sel if r["x1"] - r["x0"] >= 0.85 * w]
            left[ci, odd] = collections.Counter(round(r["x0"]) for r in full).most_common(1)[0][0]
            right[ci, odd] = statistics.median(r["x1"] for r in full)

    lines, held, para, cap = [], [], "", None
    small, dropped_pages, last_full, head_size, prev_off = 0, set(), False, 0.0, 0.0

    def flush():
        nonlocal para
        if para:
            lines.append(tidy(para))
            para = ""
        lines.extend(held)
        held.clear()

    for r in rows:
        if r["page"] in skip or is_edge(r):
            continue
        key = (r["col"], r["page"] % 2)
        t, plain = r["text"], r["plain"]
        bare = re.sub(r"\s", "", plain)
        big = r["size"] >= size + 1.0
        if CAPTION.match(plain) and len(plain) < 160 and "。" not in plain and abs(r["size"] - size) <= 1.6:
            held.append(t)
            cap = r
            continue
        same = abs(r["size"] - size) <= 0.6
        short = len(plain) < 60 and "。" not in plain and not plain.endswith("、")
        if key not in left or not (same or big):
            small += len(plain)
            dropped_pages.add(r["page"] + 1)
            continue
        off = r["x0"] - left[key]
        # 図表の題の2行目：題のすぐ下で、中央に寄せてある短い行
        if cap and held and cap["page"] == r["page"] and 0 < r["y0"] - cap["y0"] < 2 * size and abs(r["size"] - cap["size"]) <= 0.3 \
                and off > 1.5 * size and "。" not in plain and abs((r["x0"] + r["x1"]) - (cap["x0"] + cap["x1"])) < 2 * size:
            held[-1] = join(held[-1], t)
            cap = r
            continue
        cap = None
        ends_short = r["x1"] < right[key] - 2 * size
        if short and (CHAPTER.match(plain) or NAMED.match(bare)) and (big or ends_short) and not re.search(r"(で|に)は", plain[:8]):
            flush()
            lines.append("# " + t)
            head_size = r["size"]
        elif short and SECTION.match(plain) and (big or ends_short) and kana(plain) + len(re.findall(r"[一-龥A-Za-z]", plain)) >= 2:
            flush()
            depth = min(6, 1 + len(re.findall(r"[.．\-－‐]\s*[0-9０-９]", SECTION.match(plain).group(0))))
            lines.append("#" * depth + " " + t)
            head_size = r["size"]
        elif short and big and NUM_HEAD.match(plain):
            flush()
            lines.append("# " + t)
            head_size = r["size"]
        elif big:
            if short and lines and lines[-1].startswith("#") and not para and abs(r["size"] - head_size) <= 0.6:
                lines[-1] = join(lines[-1], t)  # 2行にわたる見出し
                head_size = r["size"]
            else:
                flush()
                lines.append(t)
        elif -4 <= off <= 6 * size and (kana(plain) >= 1 or para) and r["gap"] < 3 * size:
            # 直前の行より字下げされているか、短い行で文が終わっていれば、段落の切れ目とみなす
            closed = bool(re.search(r"[。）)」](?:\s*[\[［（(〔]?[0-9,，、\-–\s]+[\]］）)〕]?)*\s*$", para))
            if para and ((off - prev_off > 0.5 * size and (closed or not last_full)) or (closed and not last_full)):
                flush()
            prev_off = off
            para = join(para, t) if para else t
            last_full = not ends_short
        else:
            small += len(plain)
            dropped_pages.add(r["page"] + 1)
    flush()
    notes.append(f"本文の文字の大きさは {size}pt とみなした。図表の中、脚注など、本文と違う大きさか位置の文字 {small:,}字は外した"
                 f"（{len(dropped_pages)}ページ）。用語の定義の表など、外れた文字は「紙面.txt」で見る。")
    notes.append("PDF から取り出したテキストなので、字の抜けや誤字に見える所は、「紙面.txt」か PDF の紙面で確かめてから指摘する。")
    if skip:
        notes.append("目次とみなして外したページ：" + "、".join(str(p + 1) for p in sorted(skip)))
    paper = "\n\n".join(f"===== PDF の{i + 1}ページ目 =====\n{p.get_text('text', sort=True).strip()}" for i, p in enumerate(doc))
    return lines, notes, paper


# ---------------------------------------------------------------- txt / md

def read_text(path):
    data = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp932", "utf-16"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        sys.exit("テキストの文字コードを読めません。UTF-8 で保存し直してください。")
    raw = [l.rstrip() for l in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    if any(re.match(r"#{1,6} ", l) for l in raw):
        return raw, []
    out = []
    for l in raw:
        p = nfkc(l).strip()
        if len(p) < 60 and "。" not in p and not LEADER.search(l):
            if CHAPTER.match(p) or NAMED.match(p):
                l = "# " + l.strip()
            elif SECTION.match(p):
                l = "## " + l.strip()
        out.append(l)
    notes = []
    body = [l for l in out if kana(l) > 5]
    if body and sum(1 for l in body if not l.endswith(("。", "」", "）", "|"))) > 0.5 * len(body):
        notes.append("文の途中で改行されている行が多い。PDF から写したテキストの場合は、元の Word か PDF を渡すほうが正確になる。")
    return out, notes


# ---------------------------------------------------------------- 共通

def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="修論のファイルを章ごとのテキストに分ける")
    ap.add_argument("file")
    ap.add_argument("--out", default="添削")
    a = ap.parse_args()
    src = Path(a.file)
    if not src.exists():
        sys.exit(f"ファイルが見つかりません: {src}")
    kind = src.suffix.lower()
    paper = ""
    if kind == ".docx":
        lines, notes = read_docx(src)
    elif kind == ".pdf":
        lines, notes, paper = read_pdf(src)
    elif kind in (".txt", ".md"):
        lines, notes = read_text(src)
    else:
        sys.exit("読めるのは .docx / .pdf / .txt / .md です。.doc は Word で .docx に保存し直してください。")

    parts, cur = [], ["（表紙など）", []]
    for l in lines:
        if l.startswith("# "):
            parts.append(cur)
            cur = [l[2:].strip(), [l]]
        else:
            cur[1].append(l)
    parts.append(cur)
    parts = [(t, b) for t, b in parts if "".join(b).strip()]

    out = Path(a.out) / "本文"
    if out.exists() and any(out.glob("*.txt")):
        k = 1
        while (out.parent / f"本文_前回{k}").exists():
            k += 1
        out.rename(out.parent / f"本文_前回{k}")
        notes.append(f"前に作った本文は「本文_前回{k}」に移した。")
    out.mkdir(parents=True, exist_ok=True)
    table = []
    for i, (title, body) in enumerate(parts):
        name = f"{i:02d}_" + (re.sub(r'[\s　/\\:*?"<>|（）()]+', "_", title).strip("_")[:40] or "無題") + ".txt"
        text = re.sub(r"\n{3,}", "\n\n", "\n\n".join(x for x in body if x is not None) if kind in (".pdf", ".docx") else "\n".join(body))
        text = re.sub(r"(\|)\n\n(?=\|)", r"\1\n", text).strip() + "\n"
        (out / name).write_text(text, encoding="utf-8")
        secs = sum(1 for l in body if re.match(r"#{2,6} ", l))
        table.append((name, len(re.sub(r"\s", "", text)), secs))
    chapters = sum(1 for t, _ in parts if CHAPTER.match(nfkc(t)) or NUM_HEAD.match(nfkc(t)))
    if chapters < 2:
        notes.append("章の見出しをほとんど見つけられなかった。章の題の書き方を本人に聞き、本文のファイルの章の行の頭に「# 」を付けて、そのファイルをもう一度この手順にかける。")
    big = [n for n, c, _ in table if c > 15000]
    if big:
        notes.append("1万5千字を超える章がある。節で2つ以上に切って見る：" + "、".join(big))

    rep = [f"# 取り出しの報告（{src.name}）", "", "| ファイル | 字数 | 節の数 |", "|---|---|---|"]
    rep += [f"| {n} | {c:,} | {s} |" for n, c, s in table]
    rep += ["", "## 確かめること", ""] + [f"- {n}" for n in notes] + ["- 章の数と題が、元のファイルの目次と合っているか。"]
    if paper:
        (Path(a.out) / "紙面.txt").write_text(paper + "\n", encoding="utf-8")
    (Path(a.out) / "取り出しの報告.md").write_text("\n".join(rep) + "\n", encoding="utf-8")
    print("\n".join(rep))


if __name__ == "__main__":
    main()
