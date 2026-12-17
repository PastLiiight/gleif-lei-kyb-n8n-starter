import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GLEIF_API_URL = "https://api.gleif.org/api/v1/lei-records"
GLEIF_WEB_BASE = "https://search.gleif.org/#/record"
USER_AGENT = "PastLight-GLEIFKybCLI/1.0 (+https://pastlight.dev/)"
APIFY_ACTOR_URL = "https://apify.com/zhengheee/gleif-lei-kyb-diff"
PASTLIGHT_URL = "https://pastlight.dev/"

RISK_REG_STATUSES = {"LAPSED", "RETIRED", "MERGED", "ANNULLED", "DUPLICATE"}
OPAQUE_EXCEPTIONS = {
    "LEGAL_OBSTACLES",
    "NON_PUBLIC",
    "CONSENT_NOT_OBTAINED",
    "BINDING_LEGAL_COMMITMENTS",
    "DETRIMENT_NOT_EXCLUDED",
    "DISCLOSURE_DETRIMENTAL",
}
PRIORITY_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}


def clean_text(val):
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def normalize_iso_date(raw):
    s = clean_text(raw)
    if s and re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    return None


def compute_days_until(iso_date, now_dt=None):
    if not iso_date or not re.match(r"^\d{4}-\d{2}-\d{2}$", iso_date):
        return None
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    today = datetime(now_dt.year, now_dt.month, now_dt.day, tzinfo=timezone.utc)
    try:
        target = datetime.strptime(iso_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int((target - today).days)


def compute_snapshot_sha256(record):
    canonical = {
        "lei": record["lei"],
        "legal_name": record["legal_name"],
        "entity_status": record["entity_status"],
        "registration_status": record["registration_status"],
        "conformity_flag": record["conformity_flag"],
        "jurisdiction": record["jurisdiction"],
        "registered_as": record["registered_as"],
        "bic_codes": record["bic_codes"],
        "direct_parent_lei": record["direct_parent_lei"],
        "direct_parent_exception": record["direct_parent_exception"],
        "ultimate_parent_lei": record["ultimate_parent_lei"],
        "ultimate_parent_exception": record["ultimate_parent_exception"],
        "last_update_date": record["last_update_date"],
        "next_renewal_date": record["next_renewal_date"],
    }
    encoded = json.dumps(canonical, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def classify_entity(record, now_dt=None):
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    flags = []
    if record["entity_status"] != "ACTIVE" or (record["registration_status"] or "") in RISK_REG_STATUSES:
        flags.append("STATUS_ALERT")
    if record["conformity_flag"] == "NON_CONFORMING":
        flags.append("NON_CONFORMING")
    if (record["direct_parent_exception"] or "") in OPAQUE_EXCEPTIONS or (
        record["ultimate_parent_exception"] or ""
    ) in OPAQUE_EXCEPTIONS:
        flags.append("OPAQUE_OWNERSHIP_EXCEPTION")
    if record["ultimate_parent_lei"]:
        flags.append("ULTIMATE_PARENT_LINKED")
    if record["has_direct_children"]:
        flags.append("PARENT_HOLDING_ENTITY")
    if record["bic_codes"]:
        flags.append("SWIFT_BIC_LINKED")
    if record["days_until_renewal"] is not None and record["days_until_renewal"] <= 30:
        flags.append("RENEWAL_DUE_SOON")
    if record["last_update_date"]:
        try:
            upd = datetime.strptime(record["last_update_date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if (now_dt - upd).days <= 7:
                flags.append("RECENTLY_UPDATED")
        except ValueError:
            pass

    priority = "LOW"
    if (
        "STATUS_ALERT" in flags
        or "NON_CONFORMING" in flags
        or "OPAQUE_OWNERSHIP_EXCEPTION" in flags
        or ("ULTIMATE_PARENT_LINKED" in flags and "SWIFT_BIC_LINKED" in flags)
    ):
        priority = "HIGH"
    elif any(
        f in flags
        for f in ("ULTIMATE_PARENT_LINKED", "PARENT_HOLDING_ENTITY", "SWIFT_BIC_LINKED", "RENEWAL_DUE_SOON")
    ):
        priority = "MEDIUM"
    return priority, flags


def resolve_rel(rel_obj, included_map, parent_map):
    ref = rel_obj.get("data") if isinstance(rel_obj, dict) else None
    if not isinstance(ref, dict):
        return None, None, None, None
    rtype = ref.get("type")
    rid = ref.get("id")
    if rtype == "reporting-exceptions":
        inc = included_map.get(rid) or {}
        reason = clean_text((inc.get("attributes") or {}).get("reason")) or "REPORTING_EXCEPTION"
        return None, None, None, reason
    if rtype == "lei-records" and rid:
        p = parent_map.get(rid) or {}
        pent = (p.get("attributes") or {}).get("entity") or {}
        pname = clean_text((pent.get("legalName") or {}).get("name")) or None
        pjur = clean_text(pent.get("jurisdiction")) or None
        return rid, pname, pjur, None
    return None, None, None, None


def normalize_lei_record(item, included_map, parent_map, now_dt=None):
    if not isinstance(item, dict) or not item.get("id"):
        return None
    lei = clean_text(item["id"]).upper()
    attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
    ent = attrs.get("entity") if isinstance(attrs.get("entity"), dict) else {}
    reg = attrs.get("registration") if isinstance(attrs.get("registration"), dict) else {}
    rels = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}

    legal_addr = ent.get("legalAddress") if isinstance(ent.get("legalAddress"), dict) else {}
    hq_addr = ent.get("headquartersAddress") if isinstance(ent.get("headquartersAddress"), dict) else {}
    legal_form = ent.get("legalForm") if isinstance(ent.get("legalForm"), dict) else {}
    validated_at = reg.get("validatedAt") if isinstance(reg.get("validatedAt"), dict) else {}

    dp_lei, dp_name, dp_jur, dp_exc = resolve_rel(rels.get("direct-parent"), included_map, parent_map)
    up_lei, up_name, up_jur, up_exc = resolve_rel(rels.get("ultimate-parent"), included_map, parent_map)

    bic_codes = [clean_text(x) for x in (attrs.get("bic") or []) if clean_text(x)]
    mic_codes = [clean_text(x) for x in (attrs.get("mic") or []) if clean_text(x)]
    next_renewal = normalize_iso_date(reg.get("nextRenewalDate"))
    dc_links = (rels.get("direct-children") or {}).get("links") if isinstance(rels.get("direct-children"), dict) else {}

    record = {
        "lei": lei,
        "legal_name": clean_text((ent.get("legalName") or {}).get("name")) or lei,
        "priority": "LOW",
        "signal_flags": [],
        "entity_status": clean_text(ent.get("status")).upper() or None,
        "registration_status": clean_text(reg.get("status")).upper() or None,
        "conformity_flag": clean_text(attrs.get("conformityFlag")).upper() or None,
        "jurisdiction": clean_text(ent.get("jurisdiction")) or None,
        "legal_country": clean_text(legal_addr.get("country")) or None,
        "legal_city": clean_text(legal_addr.get("city")) or None,
        "legal_postal_code": clean_text(legal_addr.get("postalCode")) or None,
        "hq_country": clean_text(hq_addr.get("country")) or None,
        "hq_city": clean_text(hq_addr.get("city")) or None,
        "entity_category": clean_text(ent.get("category")) or None,
        "legal_form_code": clean_text(legal_form.get("id") or legal_form.get("other")) or None,
        "registered_as": clean_text(ent.get("registeredAs") or reg.get("validatedAs")) or None,
        "validation_authority_id": clean_text(validated_at.get("id")) or None,
        "bic_codes": bic_codes,
        "mic_codes": mic_codes,
        "ocid": clean_text(attrs.get("ocid")) or None,
        "managing_lou": clean_text(reg.get("managingLou")) or None,
        "corroboration_level": clean_text(reg.get("corroborationLevel")) or None,
        "creation_date": normalize_iso_date(ent.get("creationDate")),
        "initial_registration_date": normalize_iso_date(reg.get("initialRegistrationDate")),
        "last_update_date": normalize_iso_date(reg.get("lastUpdateDate")),
        "next_renewal_date": next_renewal,
        "days_until_renewal": compute_days_until(next_renewal, now_dt),
        "direct_parent_lei": dp_lei,
        "direct_parent_name": dp_name,
        "direct_parent_jurisdiction": dp_jur,
        "direct_parent_exception": dp_exc,
        "ultimate_parent_lei": up_lei,
        "ultimate_parent_name": up_name,
        "ultimate_parent_jurisdiction": up_jur,
        "ultimate_parent_exception": up_exc,
        "has_direct_children": bool(isinstance(dc_links, dict) and dc_links.get("related")),
        "gleif_url": f"{GLEIF_WEB_BASE}/{urllib.parse.quote(lei, safe='')}",
    }

    priority, flags = classify_entity(record, now_dt)
    record["priority"] = priority
    record["signal_flags"] = flags
    record["snapshot_sha256"] = compute_snapshot_sha256(record)
    return record


def get_json(url, max_attempts=3, timeout=20):
    headers = {
        "Accept": "application/vnd.api+json",
        "User-Agent": USER_AGENT,
    }
    last_err = None
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            last_err = err
            if err.code in (429, 500, 502, 503, 504) and attempt < max_attempts:
                time.sleep(0.9 * attempt)
                continue
            raise
        except Exception as err:
            last_err = err
            if attempt < max_attempts:
                time.sleep(0.9 * attempt)
                continue
            raise
    raise RuntimeError(f"GLEIF request failed: {last_err}")


def fetch_gleif_entities(
    query="",
    lei_codes=None,
    countries=None,
    entity_statuses=None,
    reg_statuses=None,
    managing_lou="",
    updated_within_days=0,
    resolve_parents=True,
    limit=35,
):
    now_dt = datetime.now(timezone.utc)
    clean_q = clean_text(query)
    clean_leis = [re.sub(r"[^A-Z0-9]", "", clean_text(x).upper()) for x in (lei_codes or []) if len(re.sub(r"[^A-Z0-9]", "", clean_text(x).upper())) == 20]
    clean_countries = [clean_text(x).upper() for x in (countries or []) if re.match(r"^[A-Z]{2}$", clean_text(x).upper())]
    clean_es = [clean_text(x).upper() for x in (entity_statuses or []) if clean_text(x).upper() in ("ACTIVE", "INACTIVE")]
    clean_rs = [clean_text(x).upper() for x in (reg_statuses or []) if clean_text(x)]
    clean_lou = re.sub(r"[^A-Z0-9]", "", clean_text(managing_lou).upper())
    capped_limit = max(1, min(150, int(limit)))

    params = {
        "page[size]": str(min(100, capped_limit)),
        "page[number]": "1",
        "include": "direct-parent,ultimate-parent",
    }
    if not clean_q and not clean_leis:
        params["sort"] = "-registration.lastUpdateDate"
    if clean_q:
        params["filter[fulltext]"] = clean_q
    if clean_leis:
        params["filter[lei]"] = ",".join(clean_leis)
    if clean_countries:
        params["filter[entity.legalAddress.country]"] = ",".join(clean_countries)
    if clean_es:
        params["filter[entity.status]"] = ",".join(clean_es)
    if clean_rs:
        params["filter[registration.status]"] = ",".join(clean_rs)
    if len(clean_lou) == 20:
        params["filter[registration.managingLou]"] = clean_lou
    if updated_within_days > 0:
        cutoff = (now_dt - timedelta(days=int(updated_within_days))).strftime("%Y-%m-%dT%H:%M:%SZ")
        params["filter[registration.lastUpdateDate]"] = f">={cutoff}"

    url = f"{GLEIF_API_URL}?{urllib.parse.urlencode(params)}"
    resp = get_json(url)
    total_upstream = int(((resp.get("meta") or {}).get("pagination") or {}).get("total") or 0)
    included_map = {x["id"]: x for x in (resp.get("included") or []) if isinstance(x, dict) and x.get("id")}
    raw_items = (resp.get("data") or [])[:capped_limit]

    parent_map = {}
    if resolve_parents and raw_items:
        parent_ids = []
        seen_p = set()
        for item in raw_items:
            rels = item.get("relationships") or {}
            for key in ("direct-parent", "ultimate-parent"):
                ref = (rels.get(key) or {}).get("data")
                if isinstance(ref, dict) and ref.get("type") == "lei-records" and ref.get("id") and ref["id"] not in seen_p:
                    seen_p.add(ref["id"])
                    parent_ids.append(ref["id"])
        for i in range(0, len(parent_ids), 80):
            chunk = parent_ids[i : i + 80]
            p_url = f"{GLEIF_API_URL}?{urllib.parse.urlencode({'filter[lei]': ','.join(chunk), 'page[size]': str(len(chunk))})}"
            try:
                p_resp = get_json(p_url, max_attempts=2)
                for p_item in p_resp.get("data") or []:
                    if p_item.get("id"):
                        parent_map[p_item["id"]] = p_item
            except Exception:
                pass

    records = []
    seen = set()
    for item in raw_items:
        rec = normalize_lei_record(item, included_map, parent_map, now_dt)
        if rec and rec["lei"] not in seen:
            seen.add(rec["lei"])
            records.append(rec)

    records.sort(key=lambda r: (PRIORITY_RANK.get(r["priority"], 0), r["last_update_date"] or ""), reverse=True)
    summary = {
        "returned_records": len(records),
        "active_count": sum(1 for r in records if r["entity_status"] == "ACTIVE"),
        "status_alert_count": sum(1 for r in records if "STATUS_ALERT" in r["signal_flags"]),
        "non_conforming_count": sum(1 for r in records if "NON_CONFORMING" in r["signal_flags"]),
        "ultimate_parent_linked_count": sum(1 for r in records if r["ultimate_parent_lei"]),
        "opaque_exception_count": sum(1 for r in records if "OPAQUE_OWNERSHIP_EXCEPTION" in r["signal_flags"]),
        "swift_bic_linked_count": sum(1 for r in records if r["bic_codes"]),
        "high_priority_count": sum(1 for r in records if r["priority"] == "HIGH"),
        "resolved_parents_count": len(parent_map),
        "total_matching_upstream": total_upstream,
        "queried_at_utc": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return {"summary": summary, "records": records}


def render_markdown(result):
    s = result["summary"]
    lines = [
        "# GLEIF Global LEI KYB & Ultimate Parent Ownership Brief",
        "",
        f"- **Queried (UTC)**: `{s['queried_at_utc']}`",
        f"- **Returned**: `{s['returned_records']}` (of `{s['total_matching_upstream']}` matching global LEIs)",
        f"- **High Risk Priority**: `{s['high_priority_count']}` | **Status Alerts**: `{s['status_alert_count']}` | **Ultimate Parents Resolved**: `{s['ultimate_parent_linked_count']}` | **SWIFT BIC Linked**: `{s['swift_bic_linked_count']}`",
        "",
        "| Priority | LEI & Legal Name | Jurisdiction | Entity / Reg Status | Ultimate Parent / Exception | BIC | Updated |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in result["records"]:
        name_clean = r["legal_name"].replace("|", "/")[:48]
        link = f"[{r['lei']}]({r['gleif_url']}) — {name_clean}"
        parent_cell = r["ultimate_parent_name"] or r["ultimate_parent_lei"] or r["ultimate_parent_exception"] or "n/a"
        parent_cell = parent_cell.replace("|", "/")[:36]
        bic_cell = ",".join(r["bic_codes"][:2]) or "n/a"
        lines.append(
            f"| `{r['priority']}` | {link} | `{r['jurisdiction'] or 'n/a'}` | `{r['entity_status'] or 'n/a'}` / `{r['registration_status'] or 'n/a'}` | {parent_cell} | `{bic_cell}` | `{r['last_update_date'] or 'n/a'}` |"
        )
    lines.extend(
        [
            "",
            "---",
            f"Need hosted KYB watchlist scheduling, webhook alerts, MCP integration & AML CRM sync? Run the hosted Apify Actor: {APIFY_ACTOR_URL}",
            f"Built by Past Light — {PASTLIGHT_URL}",
        ]
    )
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="fetch_gleif_kyb.py",
        description="Fetch global LEI KYB records & direct/ultimate parent ownership from official GLEIF v1 JSON:API.",
    )
    parser.add_argument("--query", default="")
    parser.add_argument("--leis", default="")
    parser.add_argument("--countries", default="")
    parser.add_argument("--entity-statuses", default="")
    parser.add_argument("--reg-statuses", default="")
    parser.add_argument("--lou", default="")
    parser.add_argument("--days", type=int, default=0)
    parser.add_argument("--no-parents", action="store_true")
    parser.add_argument("--limit", type=int, default=35)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--out", default="")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    leis = [x.strip() for x in args.leis.split(",") if x.strip()]
    countries = [x.strip() for x in args.countries.split(",") if x.strip()]
    es = [x.strip() for x in args.entity_statuses.split(",") if x.strip()]
    rs = [x.strip() for x in args.reg_statuses.split(",") if x.strip()]
    result = fetch_gleif_entities(
        query=args.query,
        lei_codes=leis,
        countries=countries,
        entity_statuses=es,
        reg_statuses=rs,
        managing_lou=args.lou,
        updated_within_days=args.days,
        resolve_parents=not args.no_parents,
        limit=args.limit,
    )
    output = json.dumps(result, indent=2) + "\n" if args.as_json else render_markdown(result)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(output)
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
