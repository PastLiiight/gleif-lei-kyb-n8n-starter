import argparse
import os
import sys

from fetch_gleif_kyb import APIFY_ACTOR_URL, PASTLIGHT_URL, fetch_gleif_entities


def build_live_index(limit=30):
    result = fetch_gleif_entities(
        countries=["US", "GB", "DE", "IE", "LU", "NL"],
        resolve_parents=True,
        limit=limit,
    )
    s = result["summary"]
    records = result["records"]

    lines = [
        "# Live Global Legal Entity KYB & Ownership Changes Index (GLEIF LEI)",
        "",
        "Automatically refreshed daily at **08:45 UTC** directly from the official **GLEIF v1 JSON:API** (`api.gleif.org/api/v1/lei-records`) — zero API keys, zero HTML scraping.",
        "",
        f"- **Last Refreshed (UTC)**: `{s['queried_at_utc']}`",
        f"- **Tracked Jurisdictions (US/GB/DE/IE/LU/NL) Total Entities**: `{s['total_matching_upstream']}`",
        f"- **Snapshot Coverage**: `{s['returned_records']}` most recently updated entities",
        f"- **High Risk Priority**: `{s['high_priority_count']}` | **Status Alerts (Lapsed/Merged/Retired/Inactive)**: `{s['status_alert_count']}` | **Non-Conforming**: `{s['non_conforming_count']}` | **Ultimate Parent Resolved**: `{s['ultimate_parent_linked_count']}`",
        "",
        f"> Need custom counterparty LEI watchlists, automated AML/KYB alerts, MCP tools, or Slack/CRM risk routing? Run the hosted Apify Actor: **[{APIFY_ACTOR_URL}]({APIFY_ACTOR_URL})**",
        "",
        "## Latest Global LEI Entity & Ownership Updates",
        "",
        "| Priority | LEI & Legal Name | Jurisdiction | Entity / Reg Status | Conformity | Ultimate Parent / Exception | Updated | SHA-256 (12) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for r in records:
        safe_name = r["legal_name"].replace("|", "/").replace("\n", " ")[:46]
        link = f"[{r['lei']}]({r['gleif_url']}) — {safe_name}"
        parent = r["ultimate_parent_name"] or r["ultimate_parent_lei"] or r["ultimate_parent_exception"] or "n/a"
        parent = parent.replace("|", "/")[:36]
        lines.append(
            f"| `{r['priority']}` | {link} | `{r['jurisdiction'] or 'n/a'}` | `{r['entity_status'] or 'n/a'}` / `{r['registration_status'] or 'n/a'}` | `{r['conformity_flag'] or 'n/a'}` | {parent} | `{r['last_update_date'] or 'n/a'}` | `{r['snapshot_sha256'][:12]}` |"
        )

    lines.extend(
        [
            "",
            "## KYB Risk Signal Definitions",
            "",
            "- `STATUS_ALERT`: Entity is `INACTIVE` or LEI registration is `LAPSED`, `RETIRED`, `MERGED`, `ANNULLED`, or `DUPLICATE`.",
            "- `NON_CONFORMING`: GLEIF marks the record `NON_CONFORMING` under ROC data quality rules.",
            "- `OPAQUE_OWNERSHIP_EXCEPTION`: Entity claims `LEGAL_OBSTACLES`, `NON_PUBLIC`, `CONSENT_NOT_OBTAINED`, or disclosure detriment instead of disclosing parent ownership.",
            "- `ULTIMATE_PARENT_LINKED`: Resolved Ultimate Accounting Consolidation Parent LEI + legal name.",
            "- `SWIFT_BIC_LINKED`: Mapped to one or more official SWIFT BIC codes.",
            "",
            "---",
            f"Hosted API & n8n Actor: {APIFY_ACTOR_URL} | Past Light: {PASTLIGHT_URL}",
        ]
    )
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="update_index.py",
        description="Regenerate LIVE-GLEIF-KYB.md from official GLEIF v1 JSON:API.",
    )
    parser.add_argument("--output", default="LIVE-GLEIF-KYB.md")
    parser.add_argument("--limit", type=int, default=30)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    content = build_live_index(limit=args.limit)
    out_dir = os.path.dirname(os.path.abspath(args.output))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(content)
    sys.stdout.write(f"Wrote {args.output} ({len(content)} bytes)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
