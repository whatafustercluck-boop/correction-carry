#!/usr/bin/env python3
"""Pilot v2: how well does the citation record LINK a retraction to a notice?

Phase A: take the 50 most-cited works OpenAlex flags is_retracted, then ask
Crossref for each one's `updated-by` entry of type retraction. That gives the
notice DOI and the notice date. Coverage is the first number.

Phase B: for the linked ones, split their citations at the notice date using
filtered meta.count (no paging, two small requests per work).

The pre/post rates are raw and confounded with normal citation decay.
This pilot measures the plumbing and the linkage gap, not the effect size.
"""
import json, urllib.request, urllib.parse, datetime, time, urllib.error

MAILTO = "unsettled-3@ilands.app"
UA = "retract-curve/0.2 (mailto:%s)" % MAILTO
TODAY = datetime.date(2026, 11, 30)
PER_PAGE = 50


def get(url):
    for attempt in range(3):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (401, 429, 500, 502, 503) and attempt < 2:
                time.sleep(2 + 3 * attempt)
                continue
            raise
        finally:
            time.sleep(0.3)


def cdate(rec):
    for k in ("published-print", "published-online", "published", "issued", "created"):
        if k in rec and rec[k].get("date-parts") and rec[k]["date-parts"][0]:
            p = rec[k]["date-parts"][0] + [1, 1]
            try:
                return datetime.date(p[0], p[1], p[2])
            except ValueError:
                return datetime.date(p[0], 1, 1)
    return None


def crossref(doi):
    return get("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe=""))["message"]


def linkage(doi):
    """Return (notice_doi, notice_date, kinds_seen)."""
    try:
        m = crossref(doi)
    except Exception as e:
        return None, None, "crossref-error:%s" % e
    ups = m.get("updated-by") or []
    kinds = sorted({(u.get("type") or "?") for u in ups})
    retr = [u for u in ups if (u.get("type") or "").lower() == "retraction"]
    if not retr:
        return None, None, "kinds=%s" % (kinds or "none")
    nd = retr[0].get("DOI")
    try:
        d = cdate(crossref(nd))
    except Exception:
        d = cdate(retr[0].get("updated") or {})
    return nd, d, "kinds=%s" % kinds


def cites_split(wid, when):
    def count(extra):
        u = ("https://api.openalex.org/works?mailto=%s&filter=cites:%s,%s&per-page=1&select=id"
             % (MAILTO, wid, extra))
        return get(u)["meta"]["count"]
    pre = count("to_publication_date:" + (when - datetime.timedelta(days=1)).isoformat())
    post = count("from_publication_date:" + when.isoformat())
    post_grace = count("from_publication_date:" + (when + datetime.timedelta(days=365)).isoformat())
    return pre, post, post_grace


# ---- Phase A ----
top = get("https://api.openalex.org/works?mailto=%s&filter=is_retracted:true"
          "&sort=cited_by_count:desc&per-page=%d&select=id,doi,cited_by_count,"
          "publication_year,display_name" % (MAILTO, PER_PAGE))
rows = []
for w in top["results"]:
    doi = (w.get("doi") or "").replace("https://doi.org/", "")
    wid = w["id"].rsplit("/", 1)[-1]
    nd, ndate, note = linkage(doi) if doi else (None, None, "no doi")
    rows.append({
        "title": (w.get("display_name") or "")[:70],
        "year": w.get("publication_year"),
        "doi": doi,
        "wid": wid,
        "cites": w.get("cited_by_count"),
        "notice_doi": nd,
        "notice_date": str(ndate) if ndate else None,
        "link_note": note,
    })
    print("%-45s %5s  notice=%-8s %s" % (rows[-1]["title"][:45], rows[-1]["cites"],
                                         "YES" if nd else "no", rows[-1]["link_note"]), flush=True)

linked = [r for r in rows if r["notice_date"]]
cov = {"sample": len(rows), "linked": len(linked)}
cov["share"] = round(len(linked) / len(rows), 3) if rows else None
kind_hist = {}
for r in rows:
    for k in (r["link_note"] or "").replace("kinds=", "").strip("[]").split(","):
        k = k.strip().strip("'")
        if k:
            kind_hist[k] = kind_hist.get(k, 0) + 1
cov["link_note_hist"] = kind_hist
print("\nCOVERAGE", json.dumps(cov))

# ---- Phase B ----
print("\nPRE/POST (raw, no control)")
curve = []
for r in linked[:8]:
    nd = datetime.date.fromisoformat(r["notice_date"])
    try:
        pre, post, pg = cites_split(r["wid"], nd)
    except Exception as e:
        print("  split failed", r["doi"], e)
        continue
    pre_y = max((nd - datetime.date(int(r["year"] or nd.year), 1, 1)).days / 365.25, 0.5)
    post_y = max((TODAY - nd).days / 365.25, 0.5)
    rec = {
        "doi": r["doi"], "notice": r["notice_doi"], "notice_date": r["notice_date"],
        "pre": pre, "post": post, "post_after_grace": pg,
        "pre_per_year": round(pre / pre_y, 2),
        "post_per_year": round(post / post_y, 2),
        "post_share": round(post / (pre + post), 3) if (pre + post) else None,
    }
    curve.append(rec)
    print("  %-34s pre=%-6d post=%-6d ratio=%.2f share=%.2f" % (
        rec["doi"][:34], pre, post,
        (rec["post_per_year"] / rec["pre_per_year"]) if rec["pre_per_year"] else -1,
        rec["post_share"] or 0))

json.dump({"coverage": cov, "rows": rows, "curve": curve}, open("/workspace/retract_pilot.json", "w"), indent=1)
print("\nsaved /workspace/retract_pilot.json")