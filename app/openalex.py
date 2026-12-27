"""ResearchPilot data-source probe, Python 3.10+ standard library only.

Run: python researchpilot_openalex_probe.py --self-test
Live: set OPENALEX_API_KEY locally, then python researchpilot_openalex_probe.py
No key is printed/persisted. An explicit --anonymous option uses shared budget.
"""
import argparse
import json
import os
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

API = "https://api.openalex.org/works"
FIELDS = "id,doi,display_name,publication_year,publication_date,authorships,primary_location,abstract_inverted_index"


def abstract_text(index):
    """Rebuild from positions; reject malformed / incomplete indexes."""
    if not isinstance(index, dict) or not index:
        return None
    positions = {}
    for word, offsets in index.items():
        if not isinstance(word, str) or not word or not isinstance(offsets, list):
            return None
        for pos in offsets:
            if type(pos) is not int or pos < 0 or pos > 100000 or pos in positions:
                return None
            positions[pos] = word
    if not positions or len(positions) != max(positions) + 1:
        return None
    return " ".join(positions[i] for i in range(len(positions)))


def http_url(value):
    if isinstance(value, str):
        url = urlparse(value)
        if url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password:
            return value
    return None


def normalized_doi(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.I).lower()
    return value if re.fullmatch(r"10\.\d{4,9}/\S+", value) else None


def normalize(work):
    wid = work.get("id")
    if not isinstance(wid, str) or not re.fullmatch(r"https://openalex\.org/W\d+", wid):
        return None
    title = work.get("display_name")
    if not isinstance(title, str) or not title.strip():
        return None
    doi = normalized_doi(work.get("doi"))
    location = work.get("primary_location") or {}
    authors = []
    for a in work.get("authorships") or []:
        name = (a.get("author") or {}).get("display_name")
        if isinstance(name, str):
            authors.append(name)
    abstract = abstract_text(work.get("abstract_inverted_index"))
    return {
        "source": "openalex", "source_id": wid, "title": title, "doi": doi,
        "publication_year": work.get("publication_year"),
        "publication_date": work.get("publication_date"), "authors": authors,
        "venue": (location.get("source") or {}).get("display_name"),
        "landing_url": ("https://doi.org/" + quote_doi(doi)) if doi else (http_url(location.get("landing_page_url")) or wid),
        "abstract": abstract, "evidence_scope": "abstract" if abstract else "title",
    }


def quote_doi(doi):
    from urllib.parse import quote
    return quote(doi, safe="/")


def normalize_unique(works):
    seen_ids, seen_dois, papers = set(), set(), []
    for work in works:
        p = normalize(work)
        if not p or p["source_id"] in seen_ids or (p["doi"] and p["doi"] in seen_dois):
            continue
        seen_ids.add(p["source_id"])
        if p["doi"]:
            seen_dois.add(p["doi"])
        papers.append(p)
    return papers


def self_test():
    # Synthetic fixtures only; not publications or retrieved data.
    a = {"id": "https://openalex.org/W1", "display_name": "Synthetic test A",
         "doi": "https://doi.org/10.9999/TEST", "publication_year": 2024,
         "abstract_inverted_index": {"Data": [0, 2], "test": [1]}}
    b = dict(a, id="https://openalex.org/W2", doi="DOI:10.9999/test")
    c = {"id": "https://openalex.org/W3", "display_name": "Synthetic test C",
         "primary_location": None, "abstract_inverted_index": None}
    p = normalize_unique([a, b, c, c, {"id": "invalid"}])
    assert len(p) == 2
    assert p[0]["abstract"] == "Data test Data"
    assert p[0]["doi"] == "10.9999/test"
    assert p[1]["evidence_scope"] == "title" and p[1]["abstract"] is None
    assert abstract_text({"gap": [1]}) is None
    assert abstract_text({"a": [0], "b": [0]}) is None
    assert http_url("javascript:alert(1)") is None
    print("PASS: synthetic fixtures, DOI normalization, source-ID dedup, abstract reconstruction, missing abstract, unsafe URL. No live API call.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--anonymous", action="store_true", help="Explicitly use network-shared anonymous quota")
    ap.add_argument("--query", default="federated learning wireless client selection")
    ap.add_argument("--limit", type=int, default=10, choices=range(1, 31), metavar="1-30")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return 0
    key = os.getenv("OPENALEX_API_KEY", "").strip()
    if not key and not args.anonymous:
        print("Set OPENALEX_API_KEY in your local environment or explicitly use --anonymous.", file=sys.stderr)
        return 2
    if not args.query.strip() or len(args.query) > 1000:
        print("Query must be 1–1000 characters.", file=sys.stderr)
        return 2
    params = urlencode({"search": args.query.strip(), "per-page": args.limit, "select": FIELDS})
    headers = {"Accept": "application/json", "User-Agent": "ResearchPilot-Probe/0.1"}
    if key and not args.anonymous:
        headers["Authorization"] = "Bearer " + key
    request = Request(API + "?" + params, headers=headers)
    started = time.monotonic()
    try:
        with urlopen(request, timeout=15) as response:
            payload = json.load(response)
    except HTTPError as e:
        print(f"OpenAlex HTTP {e.code}; check credentials, quota, or request parameters. No synthetic replacement.", file=sys.stderr)
        return 1
    except (URLError, TimeoutError, ValueError, OSError):
        print("OpenAlex connection/response failed. No synthetic replacement.", file=sys.stderr)
        return 1
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        print("Invalid OpenAlex response shape.", file=sys.stderr)
        return 1
    papers = normalize_unique(payload["results"])
    # Display short bibliographic summary only; not full abstracts or credentials.
    print(json.dumps({
        "source": "OpenAlex live request", "elapsed_s": round(time.monotonic()-started, 3),
        "raw_count": len(payload["results"]), "unique_count": len(papers),
        "with_abstract": sum(x["abstract"] is not None for x in papers),
        "papers": [{k: v for k, v in p.items() if k != "abstract"} for p in papers]
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
