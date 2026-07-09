"""
Research agent that loops over the assignment's 100 apps, uses Composio's
hosted web search tool (COMPOSIO_SEARCH_WEB, no auth required) to gather
information on each, and extracts a structured verdict via lightweight
keyword heuristics run over the search tool's answer/citations. Results are
checkpointed to results.json as the loop progresses and finalized at the end.
"""

import json
import os
import re
import time
from datetime import datetime, timezone

from dotenv import load_dotenv

from composio import Composio
from composio_client import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    RateLimitError,
)

from apps_data import APPS

SEARCH_TOOL = "COMPOSIO_SEARCH_WEB"
RESULTS_PATH = "results.json"
CHECKPOINT_EVERY = 5
REQUEST_DELAY_SECONDS = 0.8
MAX_RETRIES = 3

AUTH_PATTERNS = [
    ("OAuth2", [r"oauth\s*2", r"oauth2"]),
    ("OAuth1", [r"oauth\s*1", r"oauth1"]),
    ("API Key", [r"api[\s\-]?key"]),
    ("Bearer Token", [r"bearer token", r"personal access token", r"access token"]),
    ("Basic Auth", [r"basic auth"]),
    ("JWT", [r"jwt", r"json web token"]),
]

SELF_SERVE_KEYWORDS = [
    "self-serve", "self serve", "sign up for free", "free trial", "instant access",
    "no approval needed", "create an account and", "generate an api key from",
]
GATED_KEYWORDS = [
    "request access", "contact sales", "waitlist", "apply for access",
    "approval required", "partner program", "enterprise only", "vetted",
    "manual review", "become a partner", "account representative",
    "enterprise plan", "purchase api credits", "not self-serve", "not self serve",
]

GRAPHQL_KEYWORDS = ["graphql"]
REST_KEYWORDS = [
    "rest api", "restful", "rest endpoints", "rest architecture", "rest-based",
    "rest-style", "rest interface", "rest service", "rest apis",
    "rest conventions", "rest semantics",
]
REST_GENERIC_RE = re.compile(r"\brest\b(?!\s+of\b)")
BROAD_KEYWORDS = [
    "extensive", "comprehensive", "wide range", "hundreds of endpoints",
    "full-featured", "is broad", "quite broad", "fairly broad", "broad api",
]
NARROW_KEYWORDS = ["limited api", "basic api", "minimal api", "narrow api", "small set of endpoints", "is narrow"]

NEGATION_RE = re.compile(r"\b(not|no|isn't|doesn't|don't|without|lacks?|never|n't)\b")

MCP_COMMUNITY_PATTERNS = [
    r"community[- ](contributed|maintained|developed|built|made|written|created)",
    r"third[- ]party",
    r"unofficial",
    r"provided via",
    r"via (the )?\w+ ecosystem",
    r"open[- ]source",
]


def build_query(app_name, app_url):
    return (
        f"{app_name} developer API ({app_url}): "
        f"what authentication method does its API use (OAuth2, API key, Basic Auth, or token), "
        f"is developer/API access self-serve or does it require approval, "
        f"is the API REST or GraphQL and how broad is it, "
        f"and does an official MCP (Model Context Protocol) server exist for it?"
    )


def search_web(client, query):
    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.client.tools.execute(SEARCH_TOOL, arguments={"query": query})
            data = response.model_dump()
            if not data.get("successful", False):
                raise RuntimeError(data.get("error") or "Search tool reported failure")
            return data["data"]
        except RateLimitError as e:
            last_error = e
            time.sleep(2 ** attempt)
        except (APIConnectionError, APITimeoutError) as e:
            last_error = e
            time.sleep(1.5 * attempt)
        except AuthenticationError:
            raise
        except APIStatusError as e:
            last_error = e
            if e.status_code and 500 <= e.status_code < 600:
                time.sleep(1.5 * attempt)
                continue
            raise
    raise last_error


def split_sentences(text):
    return re.split(r"(?<=[.!?])\s+", text)


def match_any(text, keywords):
    return any(k in text for k in keywords)


def keyword_present_unnegated(sentence, keyword, window=30):
    idx = sentence.find(keyword)
    if idx == -1:
        return False
    preceding = sentence[max(0, idx - window):idx]
    return NEGATION_RE.search(preceding) is None


def any_unnegated(sentences, keywords):
    return any(keyword_present_unnegated(s, k) for s in sentences for k in keywords)


def any_negated(sentences, keywords):
    for sentence in sentences:
        for keyword in keywords:
            if keyword in sentence and not keyword_present_unnegated(sentence, keyword):
                return True
    return False


def detect_auth_method(sentences):
    for label, patterns in AUTH_PATTERNS:
        for pattern in patterns:
            for sentence in sentences:
                match = re.search(pattern, sentence)
                if match and keyword_present_unnegated(sentence, match.group(0)):
                    return label, True
    return "Unknown", False


def detect_access_model(sentences):
    self_serve = any_unnegated(sentences, SELF_SERVE_KEYWORDS)
    self_serve_negated = any_negated(sentences, SELF_SERVE_KEYWORDS)
    gated = any_unnegated(sentences, GATED_KEYWORDS) or self_serve_negated
    if self_serve and not gated:
        return "Self-serve", True
    if gated and not self_serve:
        return "Gated", True
    if gated and self_serve:
        return "Mixed / tiered", True
    return "Unknown", False


def is_rest_mentioned(sentences):
    for sentence in sentences:
        if "api" not in sentence:
            continue
        match = REST_GENERIC_RE.search(sentence)
        if match and keyword_present_unnegated(sentence, match.group(0)):
            return True
    return False


def detect_api_surface(sentences):
    is_graphql = any_unnegated(sentences, GRAPHQL_KEYWORDS)
    is_rest = any_unnegated(sentences, REST_KEYWORDS) or is_rest_mentioned(sentences)
    if is_rest and is_graphql:
        protocol = "REST + GraphQL"
    elif is_graphql:
        protocol = "GraphQL"
    elif is_rest:
        protocol = "REST"
    else:
        protocol = "Unknown"

    if any_unnegated(sentences, BROAD_KEYWORDS):
        breadth = "Broad"
    elif any_unnegated(sentences, NARROW_KEYWORDS):
        breadth = "Narrow"
    else:
        breadth = "Unspecified"

    confident = protocol != "Unknown"
    return f"{protocol} ({breadth})", confident


OFFICIAL_WORD_RE = re.compile(r"\bofficial\b")
NEAR_NEGATION_RE = re.compile(r"\b(no|not|without|isn't|doesn't|don't)\b")
MCP_HARD_NEGATIVE_PATTERNS = [
    r"mcp server (does not|doesn't) exist",
    r"no mcp server",
]


def detect_mcp(sentences):
    mcp_sentences = [s for s in sentences if "mcp" in s or "model context protocol" in s]
    if not mcp_sentences:
        return "Not mentioned", False

    negative = False
    positive = False
    community = False

    for sentence in mcp_sentences:
        if any(re.search(p, sentence) for p in MCP_HARD_NEGATIVE_PATTERNS):
            negative = True
        if any(re.search(p, sentence) for p in MCP_COMMUNITY_PATTERNS):
            community = True
        for match in OFFICIAL_WORD_RE.finditer(sentence):
            idx = match.start()
            before = sentence[max(0, idx - 45):idx]
            after = sentence[idx:idx + 45]
            if NEAR_NEGATION_RE.search(before) or re.search(r"(does not|doesn't) (exist|provide)", after):
                negative = True
            else:
                positive = True

    if negative and community:
        return "Community/third-party only (no official server)", True
    if positive and not negative:
        return "Yes (official)", True
    if negative:
        return "No", True
    if community:
        return "Community/third-party only (no official server)", True
    return "Mentioned, unclear", False


def buildability_verdict(auth_method, access_model, api_surface, mcp_status):
    has_public_api = "Unknown" not in api_surface or auth_method != "Unknown"
    if not has_public_api:
        return "Not buildable — no public API surface found"
    if access_model == "Gated":
        return "Buildable with friction — API access requires approval/partnership"
    if access_model in ("Self-serve", "Mixed / tiered") and auth_method != "Unknown":
        note = ""
        if mcp_status == "Yes (official)":
            note = " (official MCP server available)"
        elif mcp_status.startswith("Community/third-party"):
            note = " (community/third-party MCP server available)"
        return f"Buildable now{note}"
    return "Buildable, but access model unclear — verify manually"


def confidence_score(hits):
    return round(sum(1 for h in hits if h) / len(hits), 2)


def analyze(app_name, app_url, category, search_data):
    answer = (search_data.get("answer") or "")
    citations = search_data.get("citations") or []
    citation_text = " ".join(f"{c.get('title', '')} {c.get('url', '')}" for c in citations)
    combined = f"{answer} {citation_text}".lower()
    sentences = split_sentences(combined)

    auth_method, auth_hit = detect_auth_method(sentences)
    access_model, access_hit = detect_access_model(sentences)
    api_surface, surface_hit = detect_api_surface(sentences)
    mcp_status, mcp_hit = detect_mcp(sentences)

    confidence = confidence_score([auth_hit, access_hit, surface_hit, mcp_hit])
    if len(citations) >= 2:
        confidence = round(min(1.0, confidence + 0.1), 2)

    return {
        "name": app_name,
        "docs_url": app_url,
        "status": "ok",
        "category": category,
        "auth_method": auth_method,
        "access_model": access_model,
        "api_surface": api_surface,
        "mcp_status": mcp_status,
        "buildability_verdict": buildability_verdict(auth_method, access_model, api_surface, mcp_status),
        "confidence": confidence,
        "sources": [c.get("url") for c in citations if c.get("url")],
        "search_answer": answer,
        "error": None,
    }


def error_record(app_name, app_url, category, error):
    return {
        "name": app_name,
        "docs_url": app_url,
        "status": "error",
        "category": category,
        "auth_method": None,
        "access_model": None,
        "api_surface": None,
        "mcp_status": None,
        "buildability_verdict": None,
        "confidence": 0.0,
        "sources": [],
        "search_answer": None,
        "error": str(error),
    }


# Composio's search backend reliably returns HTTP 501 for these two apps
# (both Meta/Facebook developer-doc domains) — resolved by manual lookup
# instead of retried indefinitely. See index.html Section 05 for the
# spot-check this was verified against.
MANUAL_OVERRIDES = {
    "WhatsApp Business": {
        "auth_method": "OAuth2",
        "access_model": "Gated",
        "api_surface": "REST (Graph API, broad)",
        "mcp_status": "No",
        "buildability_verdict": (
            "Gated — needs Meta partner approval. OAuth2 via Meta system user access "
            "tokens; access requires Meta App Review and Business verification."
        ),
        "confidence": 0.9,
    },
    "Meta Ads": {
        "auth_method": "OAuth2",
        "access_model": "Gated",
        "api_surface": "REST (Graph Marketing API, broad)",
        "mcp_status": "No",
        "buildability_verdict": (
            "Gated — needs Meta partner approval. Marketing API access requires app "
            "review and ad account permissions."
        ),
        "confidence": 0.9,
    },
}
MANUAL_NOTE = "Resolved by manual lookup after the agent's search failed (HTTP 501)."


def manual_record(app_name, app_url, category, error):
    override = MANUAL_OVERRIDES[app_name]
    return {
        "name": app_name,
        "docs_url": app_url,
        "status": "manual",
        "category": category,
        "auth_method": override["auth_method"],
        "access_model": override["access_model"],
        "api_surface": override["api_surface"],
        "mcp_status": override["mcp_status"],
        "buildability_verdict": override["buildability_verdict"],
        "confidence": override["confidence"],
        "sources": [f"https://{app_url}"],
        "search_answer": None,
        "error": str(error),
        "manual_note": MANUAL_NOTE,
    }


def save_results(results, started_at):
    payload = {
        "generated_at": started_at,
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "total_apps": len(APPS),
        "completed": len(results),
        "ok_count": sum(1 for r in results if r["status"] == "ok"),
        "manual_count": sum(1 for r in results if r["status"] == "manual"),
        "error_count": sum(1 for r in results if r["status"] == "error"),
        "results": results,
    }
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def main():
    load_dotenv()
    api_key = os.getenv("COMPOSIO_API_KEY")
    if not api_key:
        raise SystemExit("COMPOSIO_API_KEY not found in environment/.env")

    client = Composio(api_key=api_key)
    started_at = datetime.now(timezone.utc).isoformat()
    results = []

    for i, app in enumerate(APPS, start=1):
        name, url, category = app["name"], app["url"], app["category"]
        print(f"[{i}/{len(APPS)}] Researching {name}...", flush=True)

        try:
            query = build_query(name, url)
            search_data = search_web(client, query)
            record = analyze(name, url, category, search_data)
        except AuthenticationError as e:
            print(f"  -> AUTH ERROR: {e}", flush=True)
            record = error_record(name, url, category, e)
        except Exception as e:
            if name in MANUAL_OVERRIDES:
                print(f"  -> ERROR (using manual override): {e}", flush=True)
                record = manual_record(name, url, category, e)
            else:
                print(f"  -> ERROR: {e}", flush=True)
                record = error_record(name, url, category, e)

        results.append(record)

        if i % CHECKPOINT_EVERY == 0 or i == len(APPS):
            save_results(results, started_at)

        time.sleep(REQUEST_DELAY_SECONDS)

    save_results(results, started_at)
    ok = sum(1 for r in results if r["status"] == "ok")
    manual = sum(1 for r in results if r["status"] == "manual")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"\nDone. {ok} succeeded, {manual} resolved manually, {err} errored. Results written to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
