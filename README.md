# GLEIF Global LEI KYB & Ultimate Parent Ownership Monitor — Open-Source CLI, Daily Live Index & n8n Workflow

Verify **3.5M+ global legal entities (LEIs)**, penetrate **direct & ultimate parent corporate ownership hierarchies**, detect **lapsed / retired / merged / non-conforming counterparties**, and flag **opaque ownership reporting exceptions** directly from the official **GLEIF v1 JSON:API** — **zero API keys, zero HTML scraping, zero dependencies**.

- **Daily Auto-Updated Live Index**: Browse [`LIVE-GLEIF-KYB.md`](./LIVE-GLEIF-KYB.md) (refreshed daily at `08:45 UTC` via GitHub Actions).
- **Hosted Cloud API / MCP / Scheduled Runs**: **[GLEIF LEI KYB & Ultimate Parent Ownership Monitor on Apify](https://apify.com/zhengheee/gleif-lei-kyb-diff)**
- **Built by**: [Past Light](https://pastlight.dev/)

## Quick Start (Zero-Dependency Python 3 CLI)

```bash
python fetch_gleif_kyb.py --countries US,GB,DE --limit 25
```

Verify a counterparty LEI watchlist and resolve Ultimate Parent names in JSON:

```bash
python fetch_gleif_kyb.py --leis 635400JZ1NEQHQOKXP67,INR2EJN1ERAN0W5ZP974 --json
```

Track newly lapsed, merged, or retired US/EU legal entities:

```bash
python fetch_gleif_kyb.py --countries US,GB,DE,IE,LU --reg-statuses LAPSED,MERGED,RETIRED --limit 30 --out kyb-alerts.md
```

## Import the 5-Node n8n Alert Workflow

1. Open n8n -> **Workflows** -> **Import from File** -> select [`n8n-gleif-kyb-alert.json`](./n8n-gleif-kyb-alert.json).
2. Configure two environment variables:
   - `APIFY_API_TOKEN`: your Apify personal token (calls `zhengheee~gleif-lei-kyb-diff`).
   - `ALERT_WEBHOOK_URL`: Slack Incoming Webhook, Teams, Discord, or AML/KYB case management webhook.
3. Customize `leiCodes`, `countries`, `registrationStatuses`, or `query` inside **Run Apify GLEIF LEI KYB Diff**.
4. Activate for automated daily `HIGH`-risk KYB, status change, and opaque ownership alerts with SHA-256 diff hashes.

## License

MIT — see [LICENSE](./LICENSE).
