#!/usr/bin/env python3
"""Build the barcode -> recall index used by the Recall Check app.

Source: Government of Canada "Recalls and Safety Alerts" open data. That dataset
has no barcodes, so each recall's public page is read once to extract its
"Affected products" table. Pages are cached, so later runs only fetch what changed.

Standard library only.  Usage: python3 build_index.py
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import html
from html.parser import HTMLParser
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "cache", "pages.json")
OUT = os.path.join(ROOT, "site", "data", "recalls.json")
BASE = "https://recalls-rappels.canada.ca"
DATASET = BASE + "/sites/default/files/opendata-donneesouvertes/HCRSAMOpenData.json"
UA = {"User-Agent": "recall-index-builder/1.0"}

# Organization -> (short label, how many years back to include). Vehicles and
# hospital devices are left out: they are not things you scan in a shop.
SCOPE = {
    "CFIA": ("Food", 5),
    "Consumer product safety": ("Consumer product", 8),
    "Drugs and health products": ("Health product", 4),
    "Marketed health products": ("Health product", 4),
    "Communications and Public Affairs Branch": ("Health Canada alert", 4),
    "Controlled substances and cannabis": ("Cannabis", 4),
}
MAX_ROWS = 400
CODE_LABEL = re.compile(r"\bUPC|GTIN|\bEAN\b|bar\s?code|universal product", re.I)


# ---------- barcode handling ----------

def check_digit(body):
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body)))
    return str(-total % 10)


def valid(code):
    return code.isdigit() and check_digit(code[:-1]) == code[-1]


def expand_upce(c):
    """8-digit UPC-E -> 12-digit UPC-A, or None."""
    if len(c) != 8 or c[0] not in "01":
        return None
    n, x, last = c[0], c[1:7], c[6]
    if last in "012":
        body = n + x[:2] + last + "0000" + x[2:5]
    elif last == "3":
        body = n + x[:3] + "00000" + x[3:5]
    elif last == "4":
        body = n + x[:4] + "00000" + x[4]
    else:
        body = n + x[:5] + "0000" + last
    return body + c[7] if check_digit(body) == c[7] else None


def classify(digits):
    """Return (exact, inferred) lists of canonical 13-digit codes."""
    n = len(digits)
    if not digits.strip("0"):
        return [], []
    if n in (12, 13) and valid(digits):
        return [digits.zfill(13)], []
    if n in (12, 13):  # printed with a wrong check digit: what the package would carry
        return [], [(digits[:-1] + check_digit(digits[:-1])).zfill(13)]
    if n == 14 and valid(digits):
        if digits[0] == "0":
            return [digits[1:]], []
        body = digits[1:13]  # shipping-case code: derive the unit inside
        return [], [body + check_digit(body)]
    if n == 8:
        exact = [digits.zfill(13)] if valid(digits) else []
        upca = expand_upce(digits)
        return exact + ([upca.zfill(13)] if upca else []), []
    if n == 11:
        if valid(digits):  # leading zero dropped
            return [], [digits.zfill(13)]
        return [], [("0" + digits) + check_digit("0" + digits)]  # check digit missing
    if n == 10:  # both missing
        return [], ["00" + digits + check_digit("00" + digits)]
    return [], []


def split_codes(segment):
    """Digit strings in a segment, joining groups such as '0 61200 01988 9'."""
    out = []
    for run in re.findall(r"\d(?:[\d \t\-\u2010-\u2015\u00a0]*\d)?", segment):
        groups = re.findall(r"\d+", run)
        joined = "".join(groups)
        if len(joined) <= 14:
            out.append(joined)
            continue
        i = 0  # several codes separated only by spaces
        while i < len(groups):
            for j in range(len(groups), i, -1):
                cand = "".join(groups[i:j])
                if len(cand) in (12, 13, 14) and valid(cand):
                    out.append(cand)
                    i = j
                    break
            else:
                i += 1
    return out


def extract_codes(text, labelled):
    """Codes from text. labelled=True when the text is a UPC column."""
    exact, inferred, prefixes = set(), set(), set()
    text = re.sub(r"((?:start|begin)\w*(?:\s+with)?\s*:?)\s*\n", r"\1 ", text, flags=re.I)
    for seg in re.split(r"[\n;,/()]|\band\b|\bor\b", text):
        if labelled and re.search(r"start|begin", seg, re.I):
            for d in split_codes(seg):
                if 6 <= len(d) <= 11:
                    prefixes.add(d if d.startswith("02") else "0" + d)
            continue
        for d in split_codes(seg):
            if not labelled and not (len(d) in (12, 13, 14) and valid(d)):
                continue
            e, h = classify(d)
            exact.update(e)
            inferred.update(h)
    # In-store weighed items (UPC-A starting with 2) embed the price or weight,
    # so only the first digits identify the product.
    for c in list(exact | inferred):
        if c.startswith("02"):
            prefixes.add(c[:7])
    return exact, inferred - exact, prefixes


# ---------- page parsing ----------

class SectionParser(HTMLParser):
    """Collects table rows [(label, text)] and the prose outside tables."""
    BREAKS = {"p", "br", "li", "div", "tr", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.prose = [], []
        self.row = self.cell = None
        self.label, self.heads, self.in_head = "", [], False
        self.depth = 0

    def _emit(self, s):
        if self.cell is not None:
            self.cell.append(s)
        elif not self.depth:
            self.prose.append(s)

    def _close_cell(self):
        if self.cell is not None and self.row is not None:
            self.row.append((self.label, clean("".join(self.cell))))
        self.cell = None

    def _close_row(self):
        self._close_cell()
        if self.row:
            self.rows.append(self.row)
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            self.heads = []
        elif tag == "th":
            self.in_head = True
            self.heads.append("")
        elif tag == "tr":
            self._close_row()
            self.row = []
        elif tag == "td":
            self._close_cell()
            self.cell = []
            n = len(self.row or [])
            label = dict(attrs).get("data-label") or (self.heads[n] if n < len(self.heads) else "")
            self.label = " ".join(html.unescape(label).split())
        elif tag in self.BREAKS:
            self._emit("\n")

    def handle_endtag(self, tag):
        if tag == "table":
            self._close_row()
            self.depth = max(0, self.depth - 1)
        elif tag == "tr":
            self._close_row()
        elif tag == "td":
            self._close_cell()
        elif tag == "th":
            self.in_head = False
        elif tag in self.BREAKS:
            self._emit("\n")

    def handle_data(self, data):
        if self.in_head:
            self.heads[-1] += data
        else:
            self._emit(data)


INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")


def clean(s):
    s = INVISIBLE.sub("", s)
    lines = (" ".join(x.split()) for x in s.replace("\u00a0", " ").split("\n"))
    return "\n".join(x for x in lines if x)


def parse_page(page):
    start = page.find("ar-affected-products")
    if start >= 0:
        start = page.find(">", start) + 1
        section = page[start:page.find("</section>", start)]
    else:  # layout used before mid-2021
        old = re.search(r"<h2[^>]*>\s*Affected products\s*</h2>(.*?)(?:Hazard identified|<h2|</main>)", page, re.S)
        if not old:
            return {"rows": [], "text": ""}
        section = old.group(1)
    p = SectionParser()
    p.feed(section)
    p.close()
    prose = re.sub(r"^Affected products\n?", "", clean("".join(p.prose)))

    rows = [[[label, text[:3000]] for label, text in cells if text] for cells in p.rows[:MAX_ROWS]]
    return {"rows": [r for r in rows if r], "text": prose[:4000]}


def index_rows(page):
    """Rows for the app: visible cells plus g=exact, h=inferred, x=prefix codes."""
    out = []
    for cells in page["rows"]:
        found = [set(), set(), set()]
        for label, text in cells:
            is_code = bool(CODE_LABEL.search(label))
            if is_code or CODE_LABEL.search(text):
                for total, new in zip(found, extract_codes(text, is_code)):
                    total |= new
        info = [[clean(label), clean(text)[:300]] for label, text in cells
                if text.lower() not in ("none", "n/a", "-", "aucun")]
        if info:
            out.append(row_dict(info, *found))
    if CODE_LABEL.search(page["text"]):
        found = extract_codes(page["text"], False)
        # "... identified by UPC code 74891 01400": trust digits right after the word UPC
        for m in re.finditer(r"(?:UPC|GTIN|\bEAN)\b[^\d\n]{0,40}(\d[\d \-]{8,20}\d)", page["text"]):
            for total, new in zip(found, extract_codes(m.group(1), True)):
                total |= new
        if any(found):
            out.append(row_dict([], *found))
    return out


def row_dict(info, exact, inferred, prefixes):
    r = {"c": info}
    for key, val in (("g", exact), ("h", inferred - exact), ("x", prefixes)):
        if val:
            r[key] = sorted(val)
    return r


# ---------- fetching ----------

def fetch(url, tries=3):
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410) or n == tries - 1:
                raise
        except (urllib.error.URLError, OSError):
            if n == tries - 1:
                raise
        time.sleep(2 * (n + 1))


def page_record(url, page):
    """Dataset-style record built from a recall page, or None if out of scope."""
    start = page.find("<main")
    lines = clean(html.unescape(re.sub(r"<[^>]+>", "\n", page[start:page.find("</main>")]))).split("\n")

    def after(label, stop=None):
        if label not in lines:
            return ""
        i = lines.index(label) + 1
        end = lines.index(stop, i) if stop in lines[i:] else i + 1
        return " - ".join(lines[i:end])

    category = after("Category")
    org = next((o for start, o in (
        ("Food", "CFIA"), ("Consumer products", "Consumer product safety"),
        ("Health products - Medical", ""), ("Medical", ""), ("Health products", "Drugs and health products"),
        ("Drugs", "Drugs and health products"), ("Cannabis", "Controlled substances and cannabis"),
    ) if category.startswith(start)), "")
    nid = re.search(r"\bRA-(\d+)", page)
    title = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    if not (org and nid and title):
        return None
    return {"NID": nid.group(1), "Title": clean(html.unescape(re.sub(r"<[^>]+>", "", title.group(1)))),
            "URL": url, "Organization": org, "Product": after("Product"), "Issue": after("Issue", "What to do"),
            "Category": category, "Recall class": after("Recall class"),
            "Last updated": after("Last updated"), "Archived": "0"}


def newest(known):
    """Recalls on the public listing that the dataset does not have yet (it lags by days)."""
    out = []
    for n in range(8):
        listing = fetch("%s/en/search/site?page=%d" % (BASE, n))
        paths = dict.fromkeys(re.findall(r'href="(/en/alert-recall/[^"#?]+)"', listing))
        if n == 0 and not paths:
            raise ValueError("listing page layout has changed")
        fresh = [BASE + p for p in paths if BASE + p not in known]
        for url in fresh:
            rec = page_record(url, fetch(url))
            if rec and re.match(r"\d{4}-\d\d-\d\d$", rec["Last updated"]):
                out.append(rec)
        if not fresh:
            break
    return out


def select(records, today):
    keep = []
    for raw in records:
        r = {k: (v or "") for k, v in raw.items()}
        scope = SCOPE.get(r["Organization"])
        if not scope or r["Archived"] == "1" or not r["URL"].startswith(BASE + "/"):
            continue
        if r["Last updated"] >= str(today.year - scope[1]) + today.strftime("-%m-%d"):
            keep.append(r)
    return keep


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def write_index(records, cache, source_date):
    recalls = []
    for r in records:
        page = cache.get(r["NID"], {"rows": [], "text": ""})
        recalls.append({
            "id": r["NID"], "t": " ".join(clean(r["Title"]).split()), "u": r["URL"][len(BASE):],
            "k": SCOPE[r["Organization"]][0], "p": " ".join(clean(r["Product"]).split())[:200],
            "s": r["Issue"], "cl": r["Recall class"].replace("--", ""),
            "d": r["Last updated"], "r": index_rows(page), "x": page["text"][:600],
        })
    recalls.sort(key=lambda r: r["d"], reverse=True)
    save(OUT, {"built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "sourceDate": source_date, "base": BASE, "recalls": recalls})
    return recalls


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workers", type=int, default=8, help="parallel page requests (be polite)")
    ap.add_argument("--reparse", action="store_true", help="ignore the page cache")
    a = ap.parse_args()

    dataset = json.loads(fetch(DATASET))
    try:
        extra = newest({r["URL"] for r in dataset})
        print("%d newer recalls added from the public listing" % len(extra), flush=True)
    except Exception as e:  # the dataset alone is still useful
        extra = []
        print("WARNING: could not read the newest recalls: %s" % e, flush=True)
    records = select(dataset + extra, dt.date.today())
    if len(records) < 500:
        sys.exit("Only %d recalls in the source data; refusing to overwrite the index." % len(records))
    source_date = max(r["Last updated"] for r in records)
    cache = {}
    if os.path.exists(CACHE) and not a.reparse:
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    todo = [r for r in records if cache.get(r["NID"], {}).get("d") != r["Last updated"]]
    print("%d recalls in scope, %d pages to read" % (len(records), len(todo)), flush=True)

    failed = []

    def work(r):
        return dict(parse_page(fetch(r["URL"])), d=r["Last updated"])

    with cf.ThreadPoolExecutor(a.workers) as ex:
        jobs = {ex.submit(work, r): r for r in todo}
        for n, job in enumerate(cf.as_completed(jobs), 1):
            r = jobs[job]
            try:
                cache[r["NID"]] = job.result()
            except Exception as e:  # keep going; the next run retries this page
                failed.append(r["URL"])
                print("  could not read %s: %s" % (r["URL"], e), flush=True)
            if n % 200 == 0:
                save(CACHE, cache)
                print("  %d/%d" % (n, len(todo)), flush=True)

    ids = {r["NID"] for r in records}
    save(CACHE, {k: v for k, v in cache.items() if k in ids})
    recalls = write_index(records, cache, source_date)
    coded = sum(any(set(row) & {"g", "h", "x"} for row in r["r"]) for r in recalls)
    print("Wrote %d recalls (%d with barcodes, %d pages failed), source data to %s, %.1f MB"
          % (len(recalls), coded, len(failed), source_date, os.path.getsize(OUT) / 1e6))
    if len(failed) > max(20, len(todo) // 5):
        sys.exit("Too many pages failed; index may be incomplete.")


if __name__ == "__main__":
    main()
