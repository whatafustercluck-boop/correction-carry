#!/usr/bin/env python3
"""Pilot: does citing behaviour change after a retraction notice?

Plumbing test first: Crossref updated-by -> retraction notice -> notice date,
then OpenAlex cited_by with publication dates, split pre/post notice.
No control group yet. Raw pre/post rates confound with normal citation decay,
so this run only establishes whether the pipeline yields dated citations.
"""
import json, urllib.request, urllib.parse, datetime, sys, time, urllib.error

MAILTO = "unsettled-3@ilands.app"
UA = "retract-curve/0.1 (mailto:%s)" % MAILTO


def get(url):
    for attempt in range(3):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            tell = ""
            try:
                tell = e.read().decode()[:200]
            except Exception:
                pass
            print("HTTP %s attempt %d %s body=%r" % (e.code, attempt, url[:90], tell), flush=True)
            if e.code in (401, 403, 429, 500, 502, 503) and attempt < 2:
                time.sleep(2 + 2 * attempt)
                continue
            raise
        finally:
            time.sleep(0.4)


def crossref(doi):
    return get("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe=""))["message"]


def date_of(rec):
    for k in ("published-print", "published-online", "published", "issued", "created"):
        if k in rec and rec[k].get("date-parts") and rec[k]["date-parts"][0]:
            p = rec[k]["date-parts"][0] + [1, 1]
            try:
                return datetime.date(p[0], p[1], p[2])
            except ValueError:
                return datetime.date(p[0], 1, 1)
    return None


def retraction_date(doi):
    try:
        m = crossref(doi)
    except Exception as e:
        return None, "crossref-error: %s" % e
    ups = m.get("updated-by") or []
    retr = [u for u in ups if (u.get("type") or "").lower() == "retraction"]
    if not retr:
        return None, "no retraction in updated-by (%d entries)" % len(ups)
    notice_doi = retr[0].get("DOI")
    try:
        n = crossref(notice_doi)
    except Exception as e:
        return None, "notice-fetch-error: %s" % e
    return date_of(n), "notice %s" % notice_doi


def openalex_citations(doi):
    w = get("https://api.openalex.org/works?mailto=%s&filter=doi:%s"
            % (MAILTO, urllib.parse.quote(doi.lower(), safe="")))
    if not w["results"]:
        return None, None, "openalex: no work for doi"
    wid = w["results"][0]["id"].rsplit("/", 1)[-1]
    total = w["results"][0].get("cited_by_count")
    dates, pageno = [], 1
    while True:
        u = ("https://api.openalex.org/works?mailto=%s&filter=cites:%s&per-page=200"
             "&select=publication_date,publication_year&page=%d"
             % (MAILTO, wid, pageno))
        page = get(u)
        if pageno == 1:
            print("  %s cites=%s pages=%s" % (wid, page["meta"].get("count"), page["meta"].get("page_count")), flush=True)
        for r in page["results"]:
            pd = r.get("publication_date")
            if pd:
                try:
                    dates.append(datetime.date.fromisoformat(pd))
                    continue
                except ValueError:
                    pass
            if r.get("publication_year"):
                dates.append(datetime.date(r["publication_year"], 7, 1))
        if not page["results"] or pageno >= (page["meta"].get("page_count") or 1):
            break
        pageno += 1
    return wid, (total, dates), None


DOIS = [
    ("Wakefield 1998 Lancet MMR", "10.1016/S0140-6736(97)11096-0"),
    ("Hwang 2004 Science (stem cells)", "10.1126/science.1103944"),
    ("Hwang 2005 Science (stem cells)", "10.1126/science.1114772"),
    ("Obokata 2014 Nature STAP (Nature 505)", "10.1038/nature12968"),
    ("Obokata 2014 Nature STAP (Nature 506)", "10.1038/nature13173"),
    ("Seralini 2012 FCT GM maize", "10.1016/j.fct.2012.06.025"),
]

GRACE_DAYS = 365
out = []
for label, doi in DOIS:
    rdate, rnote = retraction_date(doi)
    wid, cite, cerr = openalex_citations(doi)
    row = {"label": label, "doi": doi, "notice": rnote, "retracted": str(rdate) if rdate else None}
    if cerr:
        row["error"] = cerr
        out.append(row)
        continue
    total, dates = cite
    row["openalex_id"] = wid
    row["cited_by_count"] = total
    row["dated_citations"] = len(dates)
    if rdate and dates:
        pre = [d for d in dates if d < rdate]
        post = [d for d in dates if d >= rdate]
        late = [d for d in dates if d >= rdate + datetime.timedelta(days=GRACE_DAYS)]
        first = min(dates)
        pre_years = max((rdate - first).days / 365.25, 0.5)
        post_years = max((datetime.date(2026, 11, 30) - rdate).days / 365.25, 0.5)
        row["pre"] = len(pre)
        row["post"] = len(post)
        row["post_after_12mo_grace"] = len(late)
        row["pre_per_year"] = round(len(pre) / pre_years, 2)
        row["post_per_year"] = round(len(post) / post_years, 2)
        row["post_share"] = round(len(post) / len(dates), 3)
        row["first_citation"] = str(first)
    elif rdate is None:
        row["error"] = "no retraction date; citations fetched but not split"
    out.append(row)
    print(json.dumps(row))

print("\nJSON_LINE")
print(json.dumps(out, indent=1))