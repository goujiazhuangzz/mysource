#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""littrack.py — deterministic literature incremental-tracking engine.

Pure standard library. No network access. All facts come from local source
snapshot files provided inside the case. Every decision is logged with a
rule id, a human-readable reason and a source pointer so a third party can
replay it.

Subcommands:
  run       full pipeline: ingest -> normalize -> dedup/identity merge ->
            incremental diff vs prior state -> window routing -> alerts
            (merged + suppressed, idempotent delivery) -> evidence + state
  ingest    only normalize source files to JSONL (debug helper)
  selftest  run a built-in synthetic demo (clearly marked EXAMPLE) and
            assert core invariants (dedup, version merge, late indexing,
            retraction, idempotent rerun)

Exit codes: 0 ok; 2 config/input error; 3 selftest failure.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ENGINE_VERSION = "1.0.0"

# ---------------------------------------------------------------- utilities

def utcnow_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(value):
    """Return (iso_utc_or_None, precision) precision in {day,month,year,none}."""
    if value is None:
        return None, "none"
    if isinstance(value, (int, float)):
        return None, "none"
    s = str(value).strip()
    if not s:
        return None, "none"
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            d = datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc)
            return d.strftime("%Y-%m-%dT00:00:00Z"), "day"
        except ValueError:
            return None, "none"
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if m:
        return "%s-%s-01T00:00:00Z" % (m[1], m[2]), "month"
    m = re.match(r"^(\d{4})$", s)
    if m:
        return "%s-01-01T00:00:00Z" % m[1], "year"
    return None, "none"


def date_parts_to_iso(parts):
    if not parts:
        return None, "none"
    p = [x for x in parts if isinstance(x, int)]
    if len(p) >= 3:
        return parse_date("%04d-%02d-%02d" % (p[0], p[1], p[2]))
    if len(p) == 2:
        return parse_date("%04d-%02d" % (p[0], p[1]))
    if len(p) == 1:
        return parse_date("%04d" % p[0])
    return None, "none"


def norm_doi(doi):
    if not doi:
        return None
    s = str(doi).strip().lower()
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s)
    s = re.sub(r"^doi:\s*", "", s)
    s = s.strip().rstrip(".")
    return s or None


ARXIV_RE = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?", re.I)
ARXIV_OLD_RE = re.compile(r"([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?")


def extract_arxiv(*candidates):
    """Return (arxiv_id_without_version, version_int_or_None)."""
    for c in candidates:
        if not c:
            continue
        s = str(c)
        m = ARXIV_RE.search(s)
        if m and ("arxiv" in s.lower() or "48550" in s):
            v = int(m[2][1:]) if m[2] else None
            return m[1], v
        m = ARXIV_OLD_RE.search(s)
        if m and "arxiv" in s.lower():
            v = int(m[2][1:]) if m[2] else None
            return m[1], v
    return None, None


def norm_title(title):
    if not title:
        return ""
    s = unicodedata.normalize("NFKC", str(title))
    s = s.casefold()
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def first_author_last(authors):
    if not authors:
        return ""
    a = authors[0].strip()
    if "," in a:
        return norm_title(a.split(",")[0])
    parts = a.split()
    return norm_title(parts[-1]) if parts else ""


def sha1_12(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


# ---------------------------------------------------------------- ingestion

RETRACT_TITLE_RE = re.compile(r"^\s*(retracted\s*:|retraction\s*:|retracted article)", re.I)
CORRECT_TITLE_RE = re.compile(r"^\s*(correction\s*:|erratum\s*:|corrigendum\s*:)", re.I)


def base_record():
    return {
        "title": None, "doi": None, "arxiv_id": None, "arxiv_version": None,
        "authors": [], "year": None, "pub_date": None, "pub_date_precision": "none",
        "indexed_date": None, "container": None, "type": None,
        "retracted": False, "is_retraction_notice": False,
        "is_correction_notice": False, "updates": [], "url": None,
        "source": None, "source_file": None, "pointer": None, "raw_id": None,
        "abstract": None,
    }


def detect_and_extract(obj, path):
    """Yield (pointer, raw_record, kind) from a parsed JSON document."""
    if isinstance(obj, dict):
        if isinstance(obj.get("message"), dict) and isinstance(obj["message"].get("items"), list):
            for i, it in enumerate(obj["message"]["items"]):
                yield "/message/items/%d" % i, it, "crossref"
            return
        if isinstance(obj.get("items"), list) and obj.get("items") and isinstance(obj["items"][0], dict) \
                and ("DOI" in obj["items"][0] or "indexed" in obj["items"][0]):
            for i, it in enumerate(obj["items"]):
                yield "/items/%d" % i, it, "crossref"
            return
        if isinstance(obj.get("resultList"), dict) and isinstance(obj["resultList"].get("result"), list):
            for i, it in enumerate(obj["resultList"]["result"]):
                yield "/resultList/result/%d" % i, it, "europepmc"
            return
        if isinstance(obj.get("records"), list):
            for i, it in enumerate(obj["records"]):
                yield "/records/%d" % i, it, "generic"
            return
        if "title" in obj or "DOI" in obj or "doi" in obj:
            yield "", obj, "generic"
            return
    if isinstance(obj, list):
        for i, it in enumerate(obj):
            if isinstance(it, dict):
                kind = "crossref" if "DOI" in it else ("europepmc" if "authorString" in it else "generic")
                yield "/%d" % i, it, kind
        return
    raise ValueError("unrecognized JSON structure")


def from_crossref(raw, rec):
    rec["raw_id"] = raw.get("DOI")
    rec["doi"] = norm_doi(raw.get("DOI"))
    t = raw.get("title") or []
    rec["title"] = t[0] if isinstance(t, list) and t else (t if isinstance(t, str) else None)
    rec["authors"] = [("%s %s" % (a.get("given", ""), a.get("family", ""))).strip()
                      for a in raw.get("author", []) if isinstance(a, dict)]
    best, prec = None, "none"
    for key in ("published-online", "published-print", "published", "issued", "created"):
        d, p = date_parts_to_iso((raw.get(key) or {}).get("date-parts", [[]])[0])
        if d and (best is None or key in ("published-online", "published-print")):
            best, prec = d, p
            if key in ("published-online", "published-print"):
                break
    rec["pub_date"], rec["pub_date_precision"] = best, prec
    rec["year"] = int(best[:4]) if best else None
    rec["indexed_date"], _ = parse_date((raw.get("indexed") or {}).get("date-time"))
    ct = raw.get("container-title") or []
    rec["container"] = ct[0] if isinstance(ct, list) and ct else None
    rec["type"] = raw.get("type")
    rec["url"] = raw.get("URL")
    rec["abstract"] = raw.get("abstract")
    for up in raw.get("update-to", []) or []:
        u = {"type": up.get("type"), "doi": norm_doi(up.get("DOI")), "label": up.get("label")}
        rec["updates"].append(u)
        if str(up.get("type", "")).lower() in ("retraction", "removal"):
            rec["retracted"] = True
        if str(up.get("type", "")).lower() in ("correction", "erratum", "corrigendum", "expression_of_concern"):
            rec["is_correction_notice"] = True
    rel = raw.get("relation") or {}
    for k, vals in rel.items():
        for v in vals or []:
            if k in ("is-retracted-by", "has-retraction"):
                rec["retracted"] = True
            if v.get("id-type") == "doi" and v.get("id"):
                rec["updates"].append({"type": k, "doi": norm_doi(v["id"]), "label": None})
    if rec["type"] == "journal-article" and rec["title"] and RETRACT_TITLE_RE.match(rec["title"]):
        rec["is_retraction_notice"] = True
    return rec


def from_europepmc(raw, rec):
    rec["raw_id"] = raw.get("id")
    rec["doi"] = norm_doi(raw.get("doi"))
    rec["title"] = raw.get("title")
    astr = raw.get("authorString") or ""
    rec["authors"] = [a.strip() for a in astr.split(",") if a.strip()]
    d, p = parse_date(raw.get("firstPublicationDate"))
    rec["pub_date"], rec["pub_date_precision"] = d, p
    rec["year"] = int(raw["pubYear"]) if str(raw.get("pubYear", "")).isdigit() else (int(d[:4]) if d else None)
    rec["indexed_date"], _ = parse_date(raw.get("firstIndexDate"))
    ji = raw.get("journalInfo") or {}
    rec["container"] = (ji.get("journal") or {}).get("title") or raw.get("journalTitle")
    types = raw.get("pubTypeList", {}).get("pubType", []) or []
    if isinstance(types, str):
        types = [types]
    rec["type"] = ";".join(types) if types else None
    for t in types:
        tl = str(t).lower()
        if "retracted publication" in tl:
            rec["retracted"] = True
        if "retraction of publication" in tl:
            rec["is_retraction_notice"] = True
        if tl in ("correction", "erratum", "corrigendum", "published erratum"):
            rec["is_correction_notice"] = True
    rec["abstract"] = raw.get("abstractText")
    rec["url"] = "https://europepmc.org/article/%s/%s" % (raw.get("source", ""), raw.get("id", ""))
    return rec


def from_generic(raw, rec):
    for k in ("doi", "DOI"):
        if raw.get(k):
            rec["doi"] = norm_doi(raw[k])
            break
    rec["raw_id"] = raw.get("id") or raw.get("DOI") or raw.get("doi")
    title = raw.get("title")
    rec["title"] = title[0] if isinstance(title, list) and title else title
    authors = raw.get("authors") or raw.get("author") or []
    if isinstance(authors, str):
        authors = [a.strip() for a in authors.split(",") if a.strip()]
    out = []
    for a in authors:
        if isinstance(a, dict):
            out.append(a.get("name") or ("%s %s" % (a.get("given", ""), a.get("family", ""))).strip())
        else:
            out.append(str(a))
    rec["authors"] = out
    for k in ("pub_date", "published", "publication_date", "issued"):
        if raw.get(k):
            d, p = parse_date(raw[k] if not isinstance(raw[k], dict) else None)
            if d:
                rec["pub_date"], rec["pub_date_precision"] = d, p
                break
    if not rec["pub_date"] and raw.get("year"):
        d, p = parse_date(str(raw["year"]))
        rec["pub_date"], rec["pub_date_precision"] = d, p
    rec["year"] = int(rec["pub_date"][:4]) if rec["pub_date"] else None
    rec["indexed_date"], _ = parse_date(raw.get("indexed_date") or raw.get("indexed"))
    rec["container"] = raw.get("journal") or raw.get("container")
    rec["type"] = raw.get("type")
    rec["retracted"] = bool(raw.get("retracted", False))
    rec["is_retraction_notice"] = bool(raw.get("is_retraction_notice", False))
    rec["is_correction_notice"] = bool(raw.get("is_correction_notice", False))
    rec["updates"] = raw.get("updates", []) or []
    rec["url"] = raw.get("url")
    rec["abstract"] = raw.get("abstract")
    aid, aver = extract_arxiv(raw.get("arxiv_id"), raw.get("id"), raw.get("url"), rec["doi"])
    rec["arxiv_id"], rec["arxiv_version"] = aid, aver
    return rec


def from_arxiv_atom(path):
    ns = {"a": "http://www.w3.org/2005/Atom"}
    tree = ET.parse(path)
    root = tree.getroot()
    entries = root.findall("a:entry", ns) or root.findall("entry")
    recs = []
    for i, e in enumerate(entries):
        rec = base_record()
        rec["source"] = "arxiv"
        rec["source_file"] = path
        rec["pointer"] = "/feed/entry/%d" % i
        get = lambda tag: (e.findtext("a:" + tag, default="", namespaces=ns)
                           or e.findtext(tag) or "").strip()
        idurl = get("id")
        rec["raw_id"] = idurl
        rec["url"] = idurl
        aid, aver = extract_arxiv(idurl)
        rec["arxiv_id"], rec["arxiv_version"] = aid, aver
        rec["title"] = re.sub(r"\s+", " ", get("title"))
        rec["abstract"] = re.sub(r"\s+", " ", get("summary"))
        authors = e.findall("a:author/a:name", ns) or e.findall("author/name")
        rec["authors"] = [a.text.strip() for a in authors if a.text]
        d, p = parse_date(get("published"))
        rec["pub_date"], rec["pub_date_precision"] = d, p
        rec["year"] = int(d[:4]) if d else None
        upd, _ = parse_date(get("updated"))
        rec["indexed_date"] = upd or d
        rec["type"] = "preprint"
        recs.append(finalize_record(rec))
    return recs


def finalize_record(rec):
    if not rec["arxiv_id"]:
        cands = [rec.get("doi"), rec.get("url"), rec.get("raw_id")]
        for up in rec.get("updates") or []:
            if isinstance(up, dict) and up.get("doi"):
                cands.append(up["doi"])
        aid, aver = extract_arxiv(*cands)
        if aid:
            rec["arxiv_id"], rec["arxiv_version"] = aid, aver
    if rec["title"]:
        if RETRACT_TITLE_RE.match(rec["title"]):
            rec["is_retraction_notice"] = True
        if CORRECT_TITLE_RE.match(rec["title"]):
            rec["is_correction_notice"] = True
    tk = norm_title(rec["title"])
    fal = first_author_last(rec["authors"])
    year = str(rec["year"]) if rec["year"] else ""
    if rec["doi"]:
        rec["dedup_key"], rec["dedup_key_type"] = "doi:" + rec["doi"], "doi"
    elif rec["arxiv_id"]:
        rec["dedup_key"], rec["dedup_key_type"] = "arxiv:" + rec["arxiv_id"], "arxiv"
    else:
        rec["dedup_key"] = "weak:" + sha1_12(tk + "|" + year + "|" + fal)
        rec["dedup_key_type"] = "weak"
    rec["title_key"] = tk
    rec["first_author_last"] = fal
    rec["weak_key"] = "weak:" + sha1_12(tk + "|" + year + "|" + fal) if tk else None
    return rec


def ingest_sources(sources, errors):
    """sources: list of {path, kind?, name?}. Returns normalized records."""
    records = []
    for src in sources:
        path = src["path"]
        kind = (src.get("kind") or "auto").lower()
        try:
            if kind == "arxiv" or (kind == "auto" and path.lower().endswith((".xml", ".atom"))):
                records.extend(from_arxiv_atom(path))
                continue
            obj = read_json(path)
            for pointer, raw, detected in detect_and_extract(obj, path):
                use = kind if kind in ("crossref", "europepmc", "generic") else detected
                rec = base_record()
                rec["source"] = src.get("name") or use
                rec["source_file"] = path
                rec["pointer"] = pointer
                if use == "crossref":
                    rec = from_crossref(raw, rec)
                elif use == "europepmc":
                    rec = from_europepmc(raw, rec)
                else:
                    rec = from_generic(raw, rec)
                records.append(finalize_record(rec))
        except Exception as exc:  # keep going; report honestly
            errors.append({"source_file": path, "error": "%s: %s" % (type(exc).__name__, exc)})
    return records


# ------------------------------------------------------- identity merging

class UnionFind:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def merge_identities(records):
    """Strong keys (doi / arxiv) union directly; weak key unions only when
    title_key AND year AND first-author-last all present and equal."""
    uf = UnionFind(len(records))
    seen = {}
    for i, r in enumerate(records):
        keys = []
        if r["doi"]:
            keys.append("doi:" + r["doi"])
        if r["arxiv_id"]:
            keys.append("arxiv:" + r["arxiv_id"])
        if r["weak_key"] and r["title_key"] and r["year"] and r["first_author_last"]:
            keys.append(r["weak_key"])
        for k in keys:
            if k in seen:
                uf.union(i, seen[k])
            else:
                seen[k] = i
    groups = {}
    for i, r in enumerate(records):
        groups.setdefault(uf.find(i), []).append(i)
    identities = {}
    for root, idxs in groups.items():
        dois = sorted({records[i]["doi"] for i in idxs if records[i]["doi"]})
        arx = sorted({records[i]["arxiv_id"] for i in idxs if records[i]["arxiv_id"]})
        if dois:
            iid = "id:doi:" + dois[0]
        elif arx:
            iid = "id:arxiv:" + arx[0]
        else:
            iid = "id:" + records[idxs[0]]["dedup_key"]
        versions = [records[i]["arxiv_version"] for i in idxs if records[i]["arxiv_version"]]
        identities[iid] = {
            "identity_id": iid,
            "dois": dois, "arxiv_ids": arx,
            "titles": sorted({records[i]["title"] for i in idxs if records[i]["title"]}),
            "title_keys": sorted({records[i]["title_key"] for i in idxs if records[i]["title_key"]}),
            "weak_keys": sorted({records[i]["weak_key"] for i in idxs
                                 if records[i]["weak_key"] and records[i]["year"] and records[i]["first_author_last"]}),
            "max_arxiv_version": max(versions) if versions else None,
            "has_preprint": any(records[i]["arxiv_id"] for i in idxs),
            "has_formal_doi": any(d and not d.startswith("10.48550/") for d in dois),
            "retracted": any(records[i]["retracted"] for i in idxs),
            "is_retraction_notice": any(records[i]["is_retraction_notice"] for i in idxs),
            "is_correction_notice": any(records[i]["is_correction_notice"] for i in idxs),
            "record_indexes": idxs,
            "pub_date": min([records[i]["pub_date"] for i in idxs if records[i]["pub_date"]], default=None),
            "indexed_date": min([records[i]["indexed_date"] for i in idxs if records[i]["indexed_date"]], default=None),
        }
    for i, r in enumerate(records):
        r["identity_id"] = next(iid for iid, g in identities.items() if i in g["record_indexes"])
    return identities


# ------------------------------------------------------- incremental diff

def load_prior_state(path, errors):
    if not path:
        return None
    if not os.path.exists(path):
        errors.append({"source_file": path, "error": "prior state file not found; cold start"})
        return None
    try:
        st = read_json(path)
        # organizer-provided import states may be a bare identity/key list
        if isinstance(st, list):
            ids = {}
            for it in st:
                if isinstance(it, str):
                    ids[it] = {"identity_id": it}
                elif isinstance(it, dict):
                    k = it.get("identity_id") or it.get("dedup_key") or it.get("doi") or it.get("arxiv_id")
                    if k:
                        if k.startswith("10.") :
                            k = "id:doi:" + norm_doi(k)
                        ids[k] = it
            return {"schema": "littrack-state/1", "identities": ids,
                    "watermark": None, "delivered_alerts": {}, "runs": []}
        if isinstance(st, dict) and "identities" in st:
            return st
        if isinstance(st, dict):
            return {"schema": "littrack-state/1", "identities": st,
                    "watermark": None, "delivered_alerts": {}, "runs": []}
    except Exception as exc:
        errors.append({"source_file": path, "error": "prior state unreadable: %s" % exc})
    return None


def prior_lookup(prior, ident):
    if not prior:
        return None
    ids = prior.get("identities", {})
    if ident["identity_id"] in ids:
        return ids[ident["identity_id"]]
    for d in ident["dois"]:
        if "id:doi:" + d in ids:
            return ids["id:doi:" + d]
    for a in ident["arxiv_ids"]:
        if "id:arxiv:" + a in ids:
            return ids["id:arxiv:" + a]
    wk = set(ident.get("weak_keys") or [])
    if wk:
        for entry in ids.values():
            if wk & set(entry.get("weak_keys") or []):
                return entry
    return None


def classify(ident, prior_entry, window, lookback_days):
    """Return (event, rule_id, reason). Deterministic, explainable."""
    ws, we = window["start"], window["end"]
    pub, idx = ident["pub_date"], ident["indexed_date"]
    ev_date = idx or pub
    if ident["is_retraction_notice"] or ident["retracted"]:
        if prior_entry is None:
            return ("retraction", "R-RETRACT-NEW",
                    "撤稿相关记录（显式标记/标题前缀），首次出现在本快照")
        if not prior_entry.get("retracted") and not prior_entry.get("is_retraction_notice"):
            return ("retraction", "R-RETRACT-STATE-CHANGE",
                    "同一身份的撤稿状态相对上一快照由未撤稿变为撤稿/出现撤稿通知")
        return ("duplicate", "R-DUP-KNOWN", "撤稿状态与上一快照一致，无新变化")
    if ident["is_correction_notice"]:
        if prior_entry is None:
            return ("correction", "R-CORRECT-NEW", "更正/勘误通知（显式标记/标题前缀），首次出现")
        return ("duplicate", "R-DUP-KNOWN", "更正通知已在上一快照中存在")
    if prior_entry is None:
        if ev_date is None:
            return ("date_missing", "R-DATE-MISSING",
                    "新身份但出版与入库日期均缺失，保留并标注不确定性，不判定新旧")
        if pub and pub < ws and idx and ws <= idx < we:
            return ("late_indexed", "R-LATE-INDEX",
                    "出版日期 %s 早于窗口起点 %s，但入库日期 %s 落在本窗：属延迟入库的旧文献，补抓入账、降级提醒" % (pub[:10], ws[:10], idx[:10]))
        if ev_date >= we:
            return ("out_of_window", "R-WINDOW-FUTURE",
                    "事件日期 %s 不早于窗口终点 %s，留给下一窗口处理" % (ev_date[:10], we[:10]))
        if ev_date < ws and not (idx and ws <= idx < we):
            return ("late_indexed", "R-BACKFILL",
                    "事件日期 %s 早于窗口起点且此前快照未收录：按补抓规则计入 late_indexed，避免整段漏检" % (ev_date[:10],))
        return ("new", "R-NEW-IN-WINDOW",
                "身份首见且事件日期 %s 落在窗口 [%s, %s) 内" % (ev_date[:10], ws[:10], we[:10]))
    # known identity: check version-chain / formal publication / metadata
    had_preprint = prior_entry.get("has_preprint", False)
    had_formal = prior_entry.get("has_formal_doi", False)
    if had_preprint and ident["has_formal_doi"] and not had_formal:
        return ("version_update", "R-PREPRINT-TO-PUBLISHED",
                "同一身份由预印本出现正式 DOI（%s）：版本链推进，不是新发现" % ",".join(ident["dois"]))
    pv = prior_entry.get("max_arxiv_version")
    cv = ident["max_arxiv_version"]
    if pv and cv and cv > pv:
        return ("version_update", "R-ARXIV-VERSION-BUMP",
                "arXiv 版本 v%s -> v%s" % (pv, cv))
    changed = []
    if sorted(ident.get("title_keys") or []) != sorted(prior_entry.get("title_keys") or []):
        changed.append("title_keys")
    for f in ("dois", "arxiv_ids"):
        if sorted(ident.get(f) or []) != sorted(prior_entry.get(f) or []):
            changed.append(f)
    if changed:
        return ("metadata_update", "R-META-CHANGE",
                "元数据字段变化：%s（默认抑制提醒，保留记录）" % ",".join(changed))
    return ("duplicate", "R-DUP-KNOWN", "身份与元数据均与上一快照一致，重复条目抑制")


def lexical_relevance(ident, records, terms):
    if not terms:
        return None
    text = " ".join(filter(None,
                           ident["titles"] + [records[i].get("abstract") or "" for i in ident["record_indexes"]]))
    text = norm_title(text)
    hits = [t for t in terms if norm_title(t) and norm_title(t) in text]
    return {"score": round(len(hits) / max(1, len(terms)), 4), "matched_terms": hits,
            "note": "词面重合预筛分，非语义相关性结论"}


# ---------------------------------------------------------------- pipeline

def run_pipeline(config, state_path, out_dir):
    errors = []
    window = config.get("window") or {}
    ws, wp = parse_date(window.get("start"))
    we, ep = parse_date(window.get("end"))
    if not ws or not we or ws >= we:
        raise SystemExit("config error: window.start/window.end must be valid ISO dates with start < end")
    win = {"start": ws, "end": we, "tz": window.get("tz", "UTC")}
    lookback = int(config.get("lookback_days", 30))
    sources = config.get("sources") or []
    records = ingest_sources(sources, errors)
    identities = merge_identities(records)
    prior = load_prior_state(config.get("prior_state") or state_path, errors)
    cold_start = prior is None
    if cold_start:
        prior = {"schema": "littrack-state/1", "identities": {}, "watermark": None,
                 "delivered_alerts": {}, "runs": []}
    # rerun detection: same window already recorded in state runs
    rerun = any(r.get("window") == win and r.get("config_hash") == config_hash(config)
                for r in prior.get("runs", []))
    # preserve pre-run state so any later reviewer can replay this exact diff
    os.makedirs(out_dir, exist_ok=True)
    write_json(os.path.join(out_dir, "state_before.json"), prior)
    events, evidence = [], []
    evidence.append({"kind": "query", "subscription_id": config.get("subscription_id"),
                     "topic": config.get("topic"), "query_terms": config.get("query_terms", []),
                     "window": win, "sources": sources, "engine_version": ENGINE_VERSION,
                     "run_at": utcnow_iso()})
    alert_map = {}
    suppress = set(config.get("alert_rules", {}).get("suppress",
                   ["duplicate", "metadata_update", "out_of_window"]))
    for iid, ident in sorted(identities.items()):
        pe = prior_lookup(prior, ident)
        event, rule, reason = classify(ident, pe, win, lookback)
        rel = lexical_relevance(ident, records, config.get("query_terms", []))
        ev = {
            "identity_id": iid, "event": event, "rule_id": rule, "reason": reason,
            "dedup_keys": sorted({records[i]["dedup_key"] for i in ident["record_indexes"]}),
            "dois": ident["dois"], "arxiv_ids": ident["arxiv_ids"],
            "titles": ident["titles"], "pub_date": ident["pub_date"],
            "indexed_date": ident["indexed_date"],
            "prior_seen": pe is not None, "cold_start": cold_start,
            "lexical_relevance": rel,
            "provenance": [{"source_file": records[i]["source_file"],
                            "pointer": records[i]["pointer"],
                            "source": records[i]["source"]} for i in ident["record_indexes"]],
            "window": win,
        }
        events.append(ev)
        evidence.append({"kind": "decision", **ev})
        if event not in suppress:
            a = alert_map.setdefault(iid, {
                "identity_id": iid, "events": [], "titles": ident["titles"],
                "dois": ident["dois"], "arxiv_ids": ident["arxiv_ids"],
                "priority": "normal", "window": win,
            })
            a["events"].append(event)
            if event == "retraction":
                a["priority"] = "high"
            if event in ("late_indexed", "date_missing"):
                a["priority"] = "low"
    alerts, delivered_now = [], []
    for iid, a in sorted(alert_map.items()):
        a["events"] = sorted(set(a["events"]))
        aid = "alert:" + sha1_12(iid + "|" + win["start"] + "|" + win["end"] + "|" + ",".join(a["events"]))
        a["alert_id"] = aid
        if aid in prior.get("delivered_alerts", {}):
            a["delivery"] = "suppressed_already_delivered"
        else:
            a["delivery"] = "delivered"
            delivered_now.append(aid)
            prior.setdefault("delivered_alerts", {})[aid] = {"delivered_at": utcnow_iso(), "window": win}
        alerts.append(a)
        evidence.append({"kind": "alert", "alert_id": aid, "identity_id": iid,
                         "delivery": a["delivery"], "events": a["events"]})
    # update state identities (merge, keep first_seen)
    for iid, ident in identities.items():
        old = prior["identities"].get(iid, {})
        entry = {k: ident[k] for k in ("identity_id", "dois", "arxiv_ids", "titles",
                                       "title_keys", "weak_keys",
                                       "max_arxiv_version", "has_preprint", "has_formal_doi",
                                       "retracted", "is_retraction_notice", "is_correction_notice",
                                       "pub_date", "indexed_date")}
        entry["first_seen_window"] = old.get("first_seen_window") or win
        prior["identities"][iid] = entry
    run_rec = {"window": win, "config_hash": config_hash(config), "run_at": utcnow_iso(),
               "records_ingested": len(records), "identities": len(identities),
               "events_count": len(events), "alerts_delivered": len(delivered_now),
               "idempotent_rerun": rerun, "cold_start": cold_start}
    prior["runs"].append(run_rec)
    prior["watermark"] = we if (prior.get("watermark") is None or we > prior["watermark"]) else prior["watermark"]
    counts = {}
    for ev in events:
        counts[ev["event"]] = counts.get(ev["event"], 0) + 1
    report = {
        "engine_version": ENGINE_VERSION, "run": run_rec, "window": win,
        "event_counts": counts, "errors": errors,
        "idempotent_rerun": rerun,
        "notes": ("重跑同窗同配置：判定可复算，已投递提醒全部抑制，不产生二次推送" if rerun
                  else "首次执行本窗口"),
    }
    os.makedirs(out_dir, exist_ok=True)
    write_jsonl(os.path.join(out_dir, "normalized.jsonl"), records)
    write_jsonl(os.path.join(out_dir, "events.jsonl"), events)
    write_jsonl(os.path.join(out_dir, "evidence.jsonl"), evidence)
    write_json(os.path.join(out_dir, "alerts.json"), alerts)
    write_json(os.path.join(out_dir, "run_report.json"), report)
    write_json(state_path, prior)
    return report


def config_hash(config):
    core = {k: config.get(k) for k in ("subscription_id", "window", "sources", "query_terms")}
    return sha1_12(json.dumps(core, sort_keys=True, ensure_ascii=False))


# ---------------------------------------------------------------- selftest

def selftest():
    """Synthetic EXAMPLE data (not a formal case). Asserts core invariants."""
    import tempfile
    ok = True
    with tempfile.TemporaryDirectory(prefix="littrack-demo-") as td:
        w1 = {"start": "2026-11-01", "end": "2026-11-08"}
        w2 = {"start": "2026-11-08", "end": "2026-11-15"}
        cr1 = {"message": {"items": [
            {"DOI": "10.1000/abc", "title": ["Deep Learning for Protein Folding"],
             "author": [{"given": "Alice", "family": "Smith"}],
             "published-online": {"date-parts": [[2026, 11, 2]]},
             "indexed": {"date-time": "2026-11-03T00:00:00Z"},
             "container-title": ["J. Demo"], "type": "journal-article"},
            {"DOI": "10.1000/old", "title": ["An Older Study of Enzymes"],
             "author": [{"given": "Bob", "family": "Lee"}],
             "published-print": {"date-parts": [[2026, 9, 10]]},
             "indexed": {"date-time": "2026-11-04T00:00:00Z"},
             "container-title": ["J. Demo"], "type": "journal-article"},
        ]}}
        ep1 = {"resultList": {"result": [
            {"id": "111", "source": "MED", "doi": "10.1000/ABC",
             "title": "Deep learning for protein folding.",
             "authorString": "Smith A.", "pubYear": "2026",
             "firstPublicationDate": "2026-11-02", "firstIndexDate": "2026-11-03"},
        ]}}
        ax1 = ("<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'>"
               "<entry><id>http://arxiv.org/abs/2411.00002v1</id>"
               "<title>Graph Networks for Catalyst Discovery</title>"
               "<summary>example</summary><author><name>Carol Zhang</name></author>"
               "<published>2026-11-05T00:00:00Z</published>"
               "<updated>2026-11-05T00:00:00Z</updated></entry></feed>")
        cr2 = {"message": {"items": [
            {"DOI": "10.1000/abc", "title": ["Deep Learning for Protein Folding"],
             "author": [{"given": "Alice", "family": "Smith"}],
             "published-online": {"date-parts": [[2026, 11, 2]]},
             "indexed": {"date-time": "2026-11-03T00:00:00Z"},
             "container-title": ["J. Demo"], "type": "journal-article"},
            {"DOI": "10.1000/xyz", "title": ["Graph Networks for Catalyst Discovery"],
             "author": [{"given": "Carol", "family": "Zhang"}],
             "published-online": {"date-parts": [[2026, 11, 9]]},
             "indexed": {"date-time": "2026-11-10T00:00:00Z"},
             "container-title": ["Nature Demo"], "type": "journal-article",
             "relation": {"is-preprint-of": [{"id-type": "doi", "id": "10.48550/arXiv.2411.00002"}]}},
            {"DOI": "10.1000/ret", "title": ["Retracted: Faultful Crystal Predictions"],
             "author": [{"given": "Dan", "family": "Wu"}],
             "published-online": {"date-parts": [[2026, 11, 11]]},
             "indexed": {"date-time": "2026-11-12T00:00:00Z"},
             "type": "journal-article"},
            {"DOI": "10.1000/new2", "title": ["Quantum Sensing with NV Centers"],
             "author": [{"given": "Eve", "family": "Chen"}],
             "published-online": {"date-parts": [[2026, 11, 12]]},
             "indexed": {"date-time": "2026-11-13T00:00:00Z"},
             "type": "journal-article"},
        ]}}
        def dump(name, obj):
            p = os.path.join(td, name)
            write_json(p, obj)
            return p
        p_cr1, p_ep1, p_cr2 = dump("cr1.json", cr1), dump("ep1.json", ep1), dump("cr2.json", cr2)
        p_ax1 = os.path.join(td, "ax1.xml")
        with open(p_ax1, "w", encoding="utf-8") as f:
            f.write(ax1)
        state = os.path.join(td, "state.json")
        def cfg(win, srcs):
            return {"subscription_id": "demo", "topic": "example tracking demo",
                    "query_terms": ["protein", "catalyst", "quantum"],
                    "window": win, "sources": srcs}
        c1 = cfg(w1, [{"path": p_cr1, "kind": "crossref"}, {"path": p_ep1, "kind": "europepmc"},
                      {"path": p_ax1, "kind": "arxiv"}])
        r1 = run_pipeline(c1, state, os.path.join(td, "out1"))
        c2 = cfg(w2, [{"path": p_cr2, "kind": "crossref"}])
        r2 = run_pipeline(c2, state, os.path.join(td, "out2"))
        r2b = run_pipeline(c2, state, os.path.join(td, "out2b"))
        checks = [
            ("W1 ingested 4 records", r1["run"]["records_ingested"] == 4),
            ("W1 dedup merged cross-source duplicate (3 identities)", r1["run"]["identities"] == 3),
            ("W1 new == 2", r1["event_counts"].get("new") == 2),
            ("W1 late_indexed == 1", r1["event_counts"].get("late_indexed") == 1),
            ("W2 preprint->published merged as version_update",
             r2["event_counts"].get("version_update") == 1),
            ("W2 retraction detected", r2["event_counts"].get("retraction") == 1),
            ("W2 new == 1", r2["event_counts"].get("new") == 1),
            ("W2 duplicate suppressed", r2["event_counts"].get("duplicate") == 1),
            ("rerun idempotent flag", r2b["idempotent_rerun"] is True),
            ("rerun delivers no new alerts", r2b["run"]["alerts_delivered"] == 0),
        ]
        for name, passed in checks:
            print(("PASS " if passed else "FAIL ") + name)
            ok = ok and passed
        print("selftest report W1:", json.dumps(r1["event_counts"], ensure_ascii=False))
        print("selftest report W2:", json.dumps(r2["event_counts"], ensure_ascii=False))
        print("NOTE: selftest uses synthetic EXAMPLE data, not formal case results.")
    return 0 if ok else 3


# -------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="deterministic literature incremental tracker (local, no network)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--config", required=True)
    p_run.add_argument("--state", required=True)
    p_run.add_argument("--out", required=True)
    p_ing = sub.add_parser("ingest")
    p_ing.add_argument("--sources", nargs="+", required=True)
    p_ing.add_argument("--out", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "selftest":
        sys.exit(selftest())
    if args.cmd == "ingest":
        errors = []
        recs = ingest_sources([{"path": p, "kind": "auto"} for p in args.sources], errors)
        write_jsonl(args.out, recs)
        print(json.dumps({"ingested": len(recs), "errors": errors}, ensure_ascii=False))
        return
    config = read_json(args.config)
    report = run_pipeline(config, args.state, args.out)
    print(json.dumps({"event_counts": report["event_counts"],
                      "alerts_delivered": report["run"]["alerts_delivered"],
                      "idempotent_rerun": report["idempotent_rerun"],
                      "errors": report["errors"], "out": args.out}, ensure_ascii=False))


if __name__ == "__main__":
    main()