"""Generates index.html — the reviewer-facing deliverable — from results.json."""

import json

SRC = "results.json"
OUT = "index.html"

data = json.load(open(SRC, encoding="utf-8"))
results = data["results"]

agent_ok = [r for r in results if r["status"] == "ok"]
manual_resolved = [r for r in results if r["status"] == "manual"]
still_failed = [r for r in results if r["status"] == "error"]
resolved = agent_ok + manual_resolved  # every app with a real verdict, agent- or human-derived

n_total = len(results)
n_agent = len(agent_ok)
n_manual = len(manual_resolved)
n_err = len(still_failed)
n_resolved = len(resolved)


def pct(n, d=n_resolved):
    return round(n / d * 100)


def starts_with_any(text, prefixes):
    return any(text.startswith(p) for p in prefixes)


confs = [r["confidence"] for r in resolved]
avg_conf = round(sum(confs) / len(confs), 2)

buildable_now = sum(1 for r in resolved if r["buildability_verdict"].startswith("Buildable now"))
buildable_friction = sum(1 for r in resolved if starts_with_any(r["buildability_verdict"], ("Buildable with friction", "Gated")))
buildable_unclear = n_resolved - buildable_now - buildable_friction

self_serve = sum(1 for r in resolved if r["access_model"] == "Self-serve")
gated = sum(1 for r in resolved if r["access_model"] == "Gated")

mcp_official = sum(1 for r in resolved if r["mcp_status"] == "Yes (official)")
mcp_community = sum(1 for r in resolved if r["mcp_status"].startswith("Community"))
mcp_none = sum(1 for r in resolved if r["mcp_status"] == "No")
mcp_unclear = n_resolved - mcp_official - mcp_community - mcp_none

oauth2 = sum(1 for r in resolved if r["auth_method"] == "OAuth2")

# Historical fact from this project's first (buggy) pass — measured against the
# 98 agent-successful apps at that time (the 2 Meta apps errored then too, before
# manual resolution existed). Fixed denominator, not tied to today's n_resolved.
MCP_BEFORE_N = 98
mcp_before_positive = 95

# ---- per-category breakdown ----
CATEGORY_ORDER = [
    "CRM and Sales",
    "Support and Helpdesk",
    "Communications and Messaging",
    "Marketing/Ads/Email/Social",
    "Ecommerce",
    "Data/SEO/Scraping",
    "Developer/Infra/Data platforms",
    "Productivity and Project Management",
    "Finance and Fintech",
    "AI/Research/Media-native",
]


def mini_bar(segments, total):
    """segments: list of (label, count, css_class). Renders proportional <i> slices."""
    parts = []
    tooltip_bits = []
    for label, count, css in segments:
        if count <= 0:
            continue
        width = round(count / total * 100, 2)
        parts.append(f'<i class="{css}" style="width:{width}%"></i>')
        tooltip_bits.append(f"{label}: {count}")
    tip = " · ".join(tooltip_bits)
    return f'<div class="mini-bar" title="{tip}">{"".join(parts)}</div>'


category_rows_html = []
for cat in CATEGORY_ORDER:
    rows_c = [r for r in results if r["category"] == cat]
    resolved_c = [r for r in rows_c if r["status"] in ("ok", "manual")]
    n = len(rows_c)
    n_err_c = n - len(resolved_c)

    oauth2_c = sum(1 for r in resolved_c if r["auth_method"] == "OAuth2")
    keyed_c = sum(1 for r in resolved_c if r["auth_method"] in ("API Key", "Bearer Token"))
    other_auth_c = sum(1 for r in resolved_c if r["auth_method"] in ("Basic Auth", "Unknown"))
    auth_bar = mini_bar([
        ("OAuth2", oauth2_c, "good"),
        ("API key / token", keyed_c, "accent"),
        ("Basic / unspecified", other_auth_c, "neutral"),
        ("Search failed", n_err_c, "neutral-dashed"),
    ], n)

    self_serve_c = sum(1 for r in resolved_c if r["access_model"] == "Self-serve")
    gated_c = sum(1 for r in resolved_c if r["access_model"] == "Gated")
    mixed_c = sum(1 for r in resolved_c if r["access_model"] == "Mixed / tiered")
    unk_access_c = sum(1 for r in resolved_c if r["access_model"] == "Unknown")
    access_bar = mini_bar([
        ("Self-serve", self_serve_c, "good"),
        ("Gated", gated_c, "critical"),
        ("Mixed/tiered", mixed_c, "warning"),
        ("Unclear", unk_access_c, "neutral"),
        ("Search failed", n_err_c, "neutral-dashed"),
    ], n)

    mcp_official_c = sum(1 for r in resolved_c if r["mcp_status"] == "Yes (official)")
    mcp_community_c = sum(1 for r in resolved_c if r["mcp_status"].startswith("Community"))
    mcp_none_c = sum(1 for r in resolved_c if r["mcp_status"] == "No")
    mcp_unclear_c = sum(1 for r in resolved_c if r["mcp_status"] == "Mentioned, unclear")
    mcp_bar = mini_bar([
        ("Official MCP", mcp_official_c, "good"),
        ("Community/3rd-party", mcp_community_c, "warning"),
        ("None", mcp_none_c, "neutral"),
        ("Unclear", mcp_unclear_c, "neutral"),
        ("Search failed", n_err_c, "neutral-dashed"),
    ], n)

    buildable_now_c = sum(1 for r in resolved_c if r["buildability_verdict"] and r["buildability_verdict"].startswith("Buildable now"))

    category_rows_html.append(f"""<tr>
      <td class="cat-name">{cat}<span class="cat-n">{n} apps</span></td>
      <td>{auth_bar}</td>
      <td>{access_bar}</td>
      <td>{mcp_bar}</td>
      <td class="cat-build num">{buildable_now_c}/{n}</td>
    </tr>""")

category_table_rows = "\n".join(category_rows_html)

# float widths for the before/after bar chart — must sum to exactly 100
w_official = round(mcp_official / n_resolved * 100, 2)
w_community = round(mcp_community / n_resolved * 100, 2)
w_none = round(mcp_none / n_resolved * 100, 2)
w_unclear = round(100 - w_official - w_community - w_none, 2)
w_before = round(mcp_before_positive / MCP_BEFORE_N * 100, 2)
w_before_rest = round(100 - w_before, 2)

generated_date = data["saved_at"][:10]

# ---- table row data for client-side render/sort/filter ----
rows = []
for r in results:
    if r["status"] in ("ok", "manual"):
        rows.append({
            "name": r["name"],
            "docs": r["docs_url"],
            "status": r["status"],
            "category": r["category"],
            "auth": r["auth_method"],
            "access": r["access_model"],
            "surface": r["api_surface"],
            "mcp": r["mcp_status"],
            "verdict": r["buildability_verdict"],
            "conf": r["confidence"],
            "src": (r["sources"][0] if r["sources"] else ""),
            "note": r.get("manual_note", ""),
        })
    else:
        rows.append({
            "name": r["name"],
            "docs": r["docs_url"],
            "status": "error",
            "category": r["category"],
            "auth": "",
            "access": "",
            "surface": "",
            "mcp": "",
            "verdict": "Search failed",
            "conf": 0,
            "src": "",
            "error": r["error"],
        })

rows_json = json.dumps(rows, ensure_ascii=False)

categories = sorted({r["category"] for r in rows if r["category"]})
categories_options = "".join(f'<option value="{c}">{c}</option>' for c in categories)

print(f"agent={n_agent} manual={n_manual} err={n_err} avg_conf={avg_conf} rows={len(rows)}")

TEMPLATE = open("deliverable_template.html", encoding="utf-8").read()

sub = {
    "__GENERATED_DATE__": generated_date,
    "__N_TOTAL__": str(n_total),
    "__N_OK__": str(n_agent),
    "__N_MANUAL__": str(n_manual),
    "__N_ERR__": str(n_err),
    "__N_RESOLVED__": str(n_resolved),
    "__AVG_CONF__": f"{avg_conf:.2f}",
    "__BUILDABLE_NOW__": str(buildable_now),
    "__BUILDABLE_NOW_PCT__": str(pct(buildable_now)),
    "__BUILDABLE_FRICTION__": str(buildable_friction),
    "__BUILDABLE_FRICTION_PCT__": str(pct(buildable_friction)),
    "__BUILDABLE_UNCLEAR__": str(buildable_unclear),
    "__BUILDABLE_UNCLEAR_PCT__": str(pct(buildable_unclear)),
    "__SELF_SERVE__": str(self_serve),
    "__SELF_SERVE_PCT__": str(pct(self_serve)),
    "__GATED__": str(gated),
    "__GATED_PCT__": str(pct(gated)),
    "__MCP_OFFICIAL__": str(mcp_official),
    "__MCP_OFFICIAL_PCT__": str(pct(mcp_official)),
    "__MCP_COMMUNITY__": str(mcp_community),
    "__MCP_COMMUNITY_PCT__": str(pct(mcp_community)),
    "__MCP_NONE__": str(mcp_none),
    "__MCP_NONE_PCT__": str(pct(mcp_none)),
    "__MCP_UNCLEAR__": str(mcp_unclear),
    "__MCP_BEFORE_POSITIVE__": str(mcp_before_positive),
    "__MCP_BEFORE_N__": str(MCP_BEFORE_N),
    "__MCP_BEFORE_PCT__": str(round(mcp_before_positive / MCP_BEFORE_N * 100)),
    "__OAUTH2__": str(oauth2),
    "__OAUTH2_PCT__": str(pct(oauth2)),
    "__CATEGORY_OPTIONS__": categories_options,
    "__CATEGORY_TABLE_ROWS__": category_table_rows,
    "__ROWS_JSON__": rows_json,
    "__W_OFFICIAL__": f"{w_official:.2f}",
    "__W_COMMUNITY__": f"{w_community:.2f}",
    "__W_NONE__": f"{w_none:.2f}",
    "__W_UNCLEAR__": f"{w_unclear:.2f}",
    "__W_BEFORE__": f"{w_before:.2f}",
    "__W_BEFORE_REST__": f"{w_before_rest:.2f}",
}

html = TEMPLATE
for token, value in sub.items():
    html = html.replace(token, value)

with open(OUT, "w", encoding="utf-8") as f:
    f.write(html)

print(f"Wrote {OUT} ({len(html):,} bytes)")
