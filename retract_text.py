#!/usr/bin/env python3
"""Pilot v3: can citation counts separate 'carried the retraction' from 'used it anyway'?

If not, build the measurement that can: read post-retraction citing papers and
ask whether the citing sentence acknowledges the retraction.

Target: Wakefield 1998 Lancet (OpenAlex W2117847125), retracted 2010-02-02.
Cite side: OpenAlex citations after the notice, highest cited first.
Text side: Europe PMC open-access full text XML, free and unmetered.
Rule: locate reference-list entries that point at the retracted paper, then find
the sentence(s) citing that reference id, and look for 'retract' in that sentence
plus its neighbour. Crude, stated as crude. Every bucket is reported, including
'could not tell'.
"""
import json, re, urllib.request, urllib.parse, datetime, time, html
import concurrent.futures as cf

MAILTO = "unsettled-3@ilands.app"
UA = "retract-curve/0.3 (mailto:%s)" % MAILTO
TARGET = "W2117847125"
NOTICE = datetime.date(2010, 2, 2)
IDENT = re.compile(r"wakefield|ileal-lymphoid|11096-0", re.I)
RETR = re.compile(r"retract", re.I)


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def getjson(url):
    return json.loads(get(url).decode())


# --- citing works after the notice ---
works = []
page = 1
while page <= 3:  # cap: 150 citing works
    u = ("https://api.openalex.org/works?mailto=%s&filter=cites:%s,from_publication_date:%s"
         "&sort=cited_by_count:desc&per-page=50&page=%d&select=id,doi,ids,display_name,publication_date,cited_by_count"
         % (MAILTO, TARGET, NOTICE.isoformat(), page))
    d = getjson(u)
    works.extend(d["results"])
    if len(d["results"]) < 50:
        break
    page += 1
print("post-notice citing works found:", len(works))

pmc = []
for w in works:
    pid = (w.get("ids") or {}).get("pmcid") or ""
    m = re.search(r"(PMC)?(\d+)$", pid)
    if m:
        pmc.append((w, "PMC" + m.group(2)))
print("with PMC id:", len(pmc))


def strip_tags(x):
    x = re.sub(r"<[^>]+>", " ", x)
    return html.unescape(re.sub(r"\s+", " ", x))


buckets = {"acknowledged": 0, "cited_without_ack": 0, "no_fulltext": 0,
           "no_reference_found": 0, "fetch_error": 0}
detail = []

def fetch_xml(pid):
    for a in range(2):
        try:
            return get("https://www.ebi.ac.uk/europepmc/webservices/rest/%s/fullTextXML" % pid,
                       timeout=45).decode("utf-8", "replace")
        except Exception as e:
            if a == 0:
                time.sleep(1.5)
                continue
            raise


POOL = pmc[:40]
with cf.ThreadPoolExecutor(max_workers=8) as ex:
    fut = {ex.submit(fetch_xml, pid): (w, pid) for w, pid in POOL}
    texts = {}
    for f in cf.as_completed(fut):
        w, pid = fut[f]
        try:
            texts[pid] = f.result()
        except Exception as e:
            texts[pid] = e

for i, (w, pid) in enumerate(POOL):
    label = (w.get("display_name") or "")[:60]
    rec = {"pmcid": pid, "title": label, "year": w.get("publication_date"),
           "cites": w.get("cited_by_count")}
    xml = texts.get(pid)
    if isinstance(xml, Exception) or xml is None:
        rec["bucket"] = "no_fulltext"
        rec["why"] = str(xml)[:80]
        buckets["no_fulltext"] += 1
        detail.append(rec)
        print("  %-30s NO-FULLTEXT %s" % (label[:30], rec["why"]), flush=True)
        continue

    # reference ids that point at the retracted paper
    ref_ids = set()
    for m in re.finditer(r"<ref\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</ref>", xml, re.S):
        rid, body = m.group(1), m.group(2)
        if IDENT.search(strip_tags(body)):
            ref_ids.add(rid)
    rec["ref_ids"] = sorted(ref_ids)
    if not ref_ids:
        rec["bucket"] = "no_reference_found"
        buckets["no_reference_found"] += 1
        detail.append(rec)
        print("  %-30s NO-REF-FOUND" % label[:30], flush=True)
        time.sleep(0.2)
        continue

    # sentences that cite the retracted paper, tags kept so ref ids survive
    body = xml
    if "<body" in body:
        body = body[body.index("<body"):]
    chunks = re.split(r"(?<=[.!?])\s+(?=[A-Z<(])", body)
    rid_pat = re.compile(r'rid="(?:%s)"' % "|".join(re.escape(r) for r in ref_ids)) if ref_ids else None
    cites = []
    for k, ch in enumerate(chunks):
        plain = strip_tags(ch)
        if (rid_pat and rid_pat.search(ch)) or IDENT.search(plain):
            cites.append(k)
    if not cites:
        rec["bucket"] = "no_reference_found"
        rec["why"] = "ref listed, no in-text rid match or name"
        buckets["no_reference_found"] += 1
        detail.append(rec)
        print("  %-30s REF-BUT-NO-MARKER" % label[:30], flush=True)
        time.sleep(0.2)
        continue
    ack = False
    for k in cites:
        for j in (k - 1, k, k + 1):
            if 0 <= j < len(chunks) and RETR.search(strip_tags(chunks[j])):
                ack = True
    rec["n_cite_sents"] = len(cites)
    rec["ack"] = ack
    rec["bucket"] = "acknowledged" if ack else "cited_without_ack"
    buckets[rec["bucket"]] += 1
    detail.append(rec)
    print("  %-30s %s (%d sents)" % (label[:30], rec["bucket"], len(cites)), flush=True)
    time.sleep(0.2)

print("\nBUCKETS", json.dumps(buckets))
usable = buckets["acknowledged"] + buckets["cited_without_ack"]
if usable:
    print("ack rate among classifiable: %.1f%% of %d" % (100 * buckets["acknowledged"] / usable, usable))
json.dump({"buckets": buckets, "detail": detail}, open("/workspace/retract_text_pilot.json", "w"), indent=1)
print("saved /workspace/retract_text_pilot.json")