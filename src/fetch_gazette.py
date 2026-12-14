"""Fetch each fund rule's 修正總說明 from 行政院公報資訊網 into data/fund_gazette.json.

For every 收支保管及運用辦法 in data/laws_json (current and former names), the
gazette is searched by title; each 令 found gives its date and 文號 (from Eg.htm)
and, where the gazette carries one, the 總說明 text, taken verbatim from the
「總說明及對照表」 attachment PDF (or from the 令 itself in older issues).
graph_builder.py attaches each item to the 修正沿革 entry with the same 文號.

The gazette is slow and is not part of the weekly Action; run this by hand:
  python3 src/fetch_gazette.py           # only laws not yet in fund_gazette.json
  python3 src/fetch_gazette.py --all     # search every law again
Needs pdftotext (poppler: brew install poppler).
"""

import argparse
import html
import http.cookiejar
import json
import re
import subprocess
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

from citation_resolver import chinese_to_arabic

ROOT = Path(__file__).resolve().parent.parent
LAWS_DIR = ROOT / "data" / "laws_json"
OUT = ROOT / "data" / "fund_gazette.json"
SITE = "https://gazette.nat.gov.tw"
FILES = "https://gazette2.nat.gov.tw"  # the same files, served without the bot wall
FUND_SUFFIX = "收支保管及運用辦法"
HEADERS = {"User-Agent": "Mozilla/5.0 (LawsGraphify)"}

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def fetch(url: str, data: dict | None = None, tries: int = 3) -> bytes:
    body = urllib.parse.urlencode(data, doseq=True).encode() if data else None
    for attempt in range(tries):
        try:
            time.sleep(1)  # be polite
            with opener.open(urllib.request.Request(url, body, HEADERS), timeout=120) as resp:
                content = resp.read()
            if b"challenge-platform" in content or b"Just a moment" in content:
                raise RuntimeError(f"bot check at {url}")  # stop, never work around it
            return content
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            if attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(5)
    raise AssertionError


def search(name: str) -> list[dict]:
    """Every 令 whose gazette title quotes this name (預告 and 草案 skipped)."""
    form = {"action": "doQuery", "log": "advanced", "eachpage": "50", "pageNo": "1",
            "keywords": [name, "", ""], "fields": ["title"] * 3, "logics": ["AND"] * 3}
    page = fetch(f"{SITE}/egFront/advancedSearchResult.do", form).decode("utf-8", "replace")
    items = []
    for block in page.split('class="List_Item"')[1:]:
        m = re.search(r'href="detail\.do\?metaid=(\d+)[^"]*">([^<]+)</a>', block)
        pdf = re.search(r'(/EG_FileManager/eguploadpub/[^&"]+)/Eg\.pdf', block)
        issue = re.search(r"<h4>([\d-]+)　([^<]+)</h4>", block)
        if not (m and pdf and issue):
            continue
        title = html.unescape(m.group(2)).strip()
        if f"「{name}」" not in title or "令" not in title.split("：")[0] or re.search("預告|草案", title):
            continue
        items.append({"metaid": m.group(1), "title": title, "issue_date": issue.group(1),
                      "issue": issue.group(2).strip(), "dir": pdf.group(1)})
    return items


def decode(page: bytes) -> str:
    """Older issues are Big5; the page's own meta tag says which."""
    m = re.search(rb"charset=[\"']?([\w-]+)", page[:2000])
    charset = m.group(1).decode().lower() if m else "utf-8"
    return page.decode("cp950" if "big" in charset else charset, "replace")


def plain(text: str) -> str:
    """PDFs often carry compatibility forms (U+F90A 金, U+F96F 說, ⼤ radicals): use the plain ideograph."""
    return re.sub("[\uf900-\ufaff\u2f00-\u2fdf]", lambda m: unicodedata.normalize("NFKC", m.group()), text)


def text_of(page: str) -> str:
    page = re.sub(r"<(style|script).*?</\1>", "", page, flags=re.S)
    return plain(html.unescape(re.sub(r"<[^>]+>", "", page)))


def order_info(text: str) -> tuple[str, str]:
    """The 令's date (ISO) and 文號 (e.g. 1060200684A) from the order's text."""
    flat = re.sub(r"\s+", "", text)
    date = ""
    if m := re.search(r"中華民國(\d+)年(\d+)月(\d+)日", flat):
        y, mo, d = map(int, m.groups())
        date = f"{y + 1911:04d}-{mo:02d}-{d:02d}"
    elif m := re.search("中華民國([零一二三四五六七八九十百]+)年([零一二三四五六七八九十]+)月([零一二三四五六七八九十]+)日", flat):
        y, mo, d = map(chinese_to_arabic, m.groups())
        date = f"{y + 1911:04d}-{mo:02d}-{d:02d}"
    number = m.group(1) if (m := re.search(r"字第([0-9A-Za-z]+)號", flat)) else ""
    return date, number


CJK = r"[　-鿿＀-￯]"
LINE_START = re.compile(r"(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|[０-９\d]+、)")


def rejoin(lines: list[str]) -> str:
    """Undo hard wrapping: a line joins the one before unless it starts a list item
    or an indented paragraph after a finished sentence."""
    paras: list[str] = []
    for raw in lines:
        indented = raw.startswith(("　", "  "))
        line = re.sub(rf"(?<={CJK})\s+(?={CJK})", "", raw.strip())
        line = re.sub(r"\s+", " ", line)
        if not line:
            continue
        if not paras or LINE_START.match(line) or (indented and paras[-1].endswith(("。", "：", "；"))):
            paras.append(line)
        else:
            paras[-1] += line
    return "\n".join(paras)


# a table row opens «第一條 為…» or «第一條» alone: the article, then a column gap or
# the line's end (prose has «第十一條，» or «第三條規定»)
ARTICLE_ROW = re.compile(r"第\s*[一二三四五六七八九十百]+\s*條(\s*之\s*[一二三四五六七八九十]+)?(\s+\S|$)")


def summary_of(text: str, names: list[str]) -> str:
    """This law's 總說明, between its heading and the 條文對照表 (or the end), verbatim.
    One 令 can amend several laws, each with its own 總說明: take the one whose
    heading (or opening) names this law."""
    lines = text.replace("\f", "\n").splitlines()
    flat = [re.sub(r"\s", "", l) for l in lines]
    # a heading ends in 總說明, sometimes wrapped as «…辦法總» / «說明» or «…總說» / «明»
    def is_heading(i):
        return flat[i].endswith("總說明") or (0 < len(flat[i]) <= 2 and i and (flat[i - 1] + flat[i]).endswith("總說明"))

    sections = []
    for start in (i for i in range(len(lines)) if is_heading(i)):
        end = start + 1
        # it ends at the 對照表 or 逐條說明 table (its heading, or its first «第一條 …» row) or the next 總說明
        while end < len(lines) and not ("對照" in flat[end] or ARTICLE_ROW.match(lines[end].strip()) or is_heading(end)):
            end += 1
        body = lines[start + 1:end]
        # drop a table heading caught ahead of it: the 總說明 itself ends in a sentence or a «（第N條）»
        while body and not re.search("[。；：）)]$", body[-1].strip()):
            body.pop()
        heading = "".join(flat[max(0, start - 2):start + 1])
        sections.append((heading, rejoin(body)))
    for named in (lambda h, b: any(n in h for n in names), lambda h, b: any(n in b[:200] for n in names)):
        if match := next((b for h, b in sections if named(h, b)), None):
            return match
    return sections[0][1] if len(sections) == 1 else ""


def pdf_text(url: str) -> str:
    pdf = fetch(url)
    return plain(subprocess.run(["pdftotext", "-", "-"], input=pdf, capture_output=True, check=True).stdout.decode("utf-8", "replace"))


def read_item(item: dict, names: list[str]) -> dict:
    base = FILES + item["dir"]
    try:
        page = decode(fetch(f"{base}/Eg.htm"))
    except urllib.error.HTTPError:
        page = ""
    order = text_of(page) if page else pdf_text(f"{base}/Eg.pdf")
    date, number = order_info(order)
    summary = summary_of(order, names)
    if not summary:
        for href, label in re.findall(r'href="([^"]+\.pdf)"[^>]*>(.*?)</a>', page, re.S):
            context = page[max(0, page.find(href) - 400):page.find(href)]
            if "說明" in text_of(context + label):
                summary = summary_of(pdf_text(urllib.parse.urljoin(f"{base}/Eg.htm", href)), names)
                if summary:
                    break
    return {"date": date or item["issue_date"], "number": number, "title": item["title"],
            "issue": f"{item['issue_date']} {item['issue']}",
            "url": f"{SITE}/egFront/detail.do?metaid={item['metaid']}&log=detailLog",
            "summary": summary}


def names_of(law: dict) -> list[str]:
    # two laws share a name and are told apart by a «（76.06.26訂定）» suffix the gazette lacks
    names = [re.sub(r"（[\d.]+訂定）$", "", law["name"])]
    for entry in law.get("history", []):
        names += re.findall(r"原名稱：([^；）]+)", entry["text"])
    return list(dict.fromkeys(names))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="search every law again")
    ap.add_argument("--only", help="just this law name")
    args = ap.parse_args()

    out = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    laws = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(LAWS_DIR.glob("*.json"))]
    laws = [l for l in laws if FUND_SUFFIX in l["name"] and l.get("history")]
    if args.only:
        laws = [l for l in laws if l["name"] == args.only]
    fetch(SITE + "/")  # the site sets its cookie on the home page
    for n, law in enumerate(laws, 1):
        if law["name"] in out and not (args.all or args.only):
            continue
        found = {}
        try:
            names = names_of(law)
            for name in names:
                for item in search(name):
                    if item["metaid"] not in found:
                        found[item["metaid"]] = read_item(item, names)
        except Exception as e:  # keep what is done; the next run picks this law up again
            print(f"[{n}/{len(laws)}] {law['name']}: stopped ({e})", flush=True)
            continue
        out[law["name"]] = sorted(found.values(), key=lambda i: i["date"])
        print(f"[{n}/{len(laws)}] {law['name']}: {len(found)} 則，{sum(1 for i in found.values() if i['summary'])} 則有總說明", flush=True)
        OUT.write_text(json.dumps(dict(sorted(out.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
