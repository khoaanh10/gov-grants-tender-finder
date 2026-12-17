"""Live US Grants.gov, NSF Awards, NIH RePORTER & World Bank Tenders ingestion pipeline.

Fetches real-time non-dilutive funding opportunities and global sovereign procurement
notices via official APIs, normalizes them into a unified schema, and writes
data/opportunities.json for the static explorer and daily GitHub Actions sync.
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import logging
import random
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

GRANTS_GOV_SEARCH_URL = "https://api.grants.gov/v1/api/search2"
GRANTS_GOV_DETAIL_URL = "https://api.grants.gov/v1/api/fetchOpportunity"
NSF_AWARDS_URL = "https://api.nsf.gov/services/v1/awards.json"
NIH_REPORTER_URL = "https://api.reporter.nih.gov/v2/projects/search"
WORLDBANK_NOTICES_URL = "https://search.worldbank.org/api/v2/procnotices"
WORLDBANK_PROJECTS_URL = "https://search.worldbank.org/api/v2/projects"

GRANTS_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("artificial intelligence", "AI & Data"),
    ("energy", "Energy & Climate"),
    ("health", "Health & Biotech"),
    ("cybersecurity", "Cybersecurity"),
)

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": "GovGrantsTenderFinder/1.0 (+https://khoaanh10.github.io/gov-grants-tender-finder/)",
    "Accept": "application/json",
}

DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "opportunities.json"


class _HTMLTextExtractor(HTMLParser):
    """Minimal stdlib HTML-to-plain-text extractor."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []

    def handle_data(self, data: str) -> None:
        if data:
            self._chunks.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._chunks.append(" ")

    def get_text(self) -> str:
        return " ".join(self._chunks)


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 timestamp ending in Z."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def clean_text(raw: Any, max_length: int | None = None) -> str | None:
    """Strip HTML tags/entities, normalize whitespace, and optionally truncate cleanly."""
    if raw is None:
        return None
    if isinstance(raw, list):
        parts = [clean_text(item) for item in raw]
        joined = ", ".join(p for p in parts if p)
        text = joined
    else:
        text = str(raw).strip()

    if not text:
        return None

    if "<" in text and ">" in text:
        parser = _HTMLTextExtractor()
        parser.feed(text)
        parser.close()
        text = parser.get_text()

    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None

    if max_length and len(text) > max_length:
        cut = text[: max_length - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
        if not cut:
            cut = text[: max_length - 1].rstrip()
        return f"{cut}..."
    return text


def parse_usd_amount(raw: Any) -> float | None:
    """Parse a positive USD amount from int, float, or formatted numeric string."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if val > 0 else None

    text = str(raw).strip()
    if not text:
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", text)
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return round(val, 2) if val > 0 else None


def normalize_date(raw: Any) -> str | None:
    """Normalize common US federal and World Bank date strings into YYYY-MM-DD."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in {"none", "null", "n/a", "na"}:
        return None

    iso_match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if iso_match:
        return iso_match.group(1)

    for fmt in ("%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass

    month_match = re.match(r"^([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})", text)
    if month_match:
        part = month_match.group(1)
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(part, fmt).strftime("%Y-%m-%d")
            except ValueError:
                pass

    return None


def normalize_pi_name(raw: Any) -> str | None:
    """Normalize investigator names including 'LAST, FIRST' strings."""
    cleaned = clean_text(raw)
    if not cleaned:
        return None
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            reordered = f"{parts[1]} {parts[0]}"
            return reordered.title() if reordered.isupper() else reordered
    return cleaned.title() if cleaned.isupper() else cleaned


def ensure_https_url(url: str | None, fallback: str) -> str:
    """Ensure canonical HTTPS URL output."""
    candidate = (url or "").strip()
    if candidate.startswith("http://"):
        candidate = f"https://{candidate[7:]}"
    if candidate.startswith("https://"):
        return candidate
    return fallback


def infer_domain_category(title: str, abstract: str | None = None, default: str = "Science & R&D") -> str:
    """Classify an opportunity into a crisp thematic category for UI filtering."""
    blob = f"{title} {abstract or ''}".lower()
    if any(k in blob for k in ("cyber", "zero trust", "cryptograph", "infosec", "ransomware", "pki")):
        return "Cybersecurity"
    if any(k in blob for k in ("artificial intelligence", "machine learning", "neural", "foundation model", "llm", "autonomous")):
        return "AI & Data"
    if any(k in blob for k in ("solar", "grid", "battery", "clean energy", "renewable", "hydrogen", "climate", "decarbon")):
        return "Energy & Climate"
    if any(k in blob for k in ("health", "cancer", "clinical", "biomed", "genom", "hospital", "vaccine", "therapeutic", "disease")):
        return "Health & Biotech"
    if any(k in blob for k in ("water", "transport", "bridge", "road", "telecom", "digital", "infrastructure", "school")):
        return "Infrastructure & Digital"
    return default


def normalize_grants_gov_record(
    hit: dict[str, Any],
    detail: dict[str, Any] | None = None,
    category_hint: str = "Federal Grant",
) -> dict[str, Any] | None:
    """Normalize a Grants.gov search2 hit and optional fetchOpportunity detail payload."""
    opp_id = clean_text(hit.get("id") or (detail or {}).get("id"))
    title = clean_text(hit.get("title") or (detail or {}).get("opportunityTitle"))
    if not opp_id or not title:
        return None

    synopsis = (detail or {}).get("synopsis") or {}
    agency_details = (detail or {}).get("agencyDetails") or synopsis.get("agencyDetails") or {}
    top_agency = (detail or {}).get("topAgencyDetails") or synopsis.get("topAgencyDetails") or {}

    opp_number = clean_text(hit.get("number") or (detail or {}).get("opportunityNumber")) or opp_id
    agency = (
        clean_text(hit.get("agency") or synopsis.get("agencyName") or agency_details.get("agencyName") or hit.get("agencyCode"))
        or "US Federal Government (Grants.gov)"
    )
    organization = clean_text(
        agency_details.get("agencyName")
        or top_agency.get("agencyName")
        or synopsis.get("agencyName")
        or agency
    )
    contact_name = clean_text(synopsis.get("agencyContactName"))
    if contact_name and contact_name.lower() in {agency.lower(), (organization or "").lower()}:
        contact_name = None

    amount = parse_usd_amount(synopsis.get("awardCeiling")) or parse_usd_amount(
        synopsis.get("estimatedFunding")
    )

    cfda_values: list[str] = []
    for code in hit.get("cfdaList") or []:
        c_str = clean_text(code)
        if c_str and c_str not in cfda_values:
            cfda_values.append(c_str)
    if not cfda_values:
        for cfda_item in (detail or {}).get("cfdas") or []:
            if isinstance(cfda_item, dict):
                c_str = clean_text(cfda_item.get("cfdaNumber"))
                if c_str and c_str not in cfda_values:
                    cfda_values.append(c_str)

    cfda_or_program = ", ".join(cfda_values) if cfda_values else clean_text(hit.get("docType"))
    abstract = clean_text(synopsis.get("synopsisDesc"), max_length=420)
    if not abstract:
        doc_type = clean_text(hit.get("docType")) or "opportunity"
        abstract = clean_text(f"{agency} {doc_type} ({opp_number}): {title}", max_length=420) or title

    open_date = normalize_date(hit.get("openDate") or synopsis.get("postingDate"))
    close_date = normalize_date(hit.get("closeDate") or synopsis.get("responseDate"))
    status = (clean_text(hit.get("oppStatus")) or "posted").lower()
    category = infer_domain_category(title, abstract, default=category_hint)

    return {
        "id": f"grants_gov:{opp_id}",
        "source": "grants_gov",
        "sourceLabel": "Grants.gov",
        "opportunityNumber": opp_number,
        "title": title,
        "agency": agency,
        "organization": organization,
        "country": "United States",
        "region": "North America",
        "category": category,
        "noticeType": "Federal Grant",
        "status": status,
        "amountUsd": amount,
        "openDate": open_date,
        "closeDate": close_date,
        "cfdaOrProgram": cfda_or_program,
        "recipientOrPi": contact_name,
        "abstract": abstract,
        "sourceUrl": f"https://www.grants.gov/search-results-detail/{opp_id}",
    }


def normalize_nsf_award(award: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize an NSF Awards API record into unified opportunity schema."""
    award_id = clean_text(award.get("id"))
    title = clean_text(award.get("title"))
    if not award_id or not title:
        return None

    org_long = clean_text(award.get("orgLongName"))
    agency = f"NSF - {org_long}" if org_long else "National Science Foundation (NSF)"

    pi_name = normalize_pi_name(award.get("pdPIName"))
    if not pi_name:
        first = clean_text(award.get("piFirstName"))
        last = clean_text(award.get("piLastName"))
        if first or last:
            pi_name = " ".join(p for p in (first, last) if p)

    organization = clean_text(award.get("awardeeName") or award.get("awardee"))
    amount = parse_usd_amount(award.get("estimatedTotalAmt")) or parse_usd_amount(
        award.get("fundsObligatedAmt")
    )

    active_raw = str(award.get("activeAwd", "")).strip().lower()
    status = "active" if active_raw == "true" else ("historical" if active_raw == "false" else "active")

    open_date = normalize_date(award.get("startDate") or award.get("date"))
    close_date = normalize_date(award.get("expDate"))

    cfda = clean_text(award.get("cfdaNumber"))
    program = clean_text(award.get("fundProgramName"))
    if cfda and program:
        cfda_or_program = f"CFDA {cfda} | {program}"
    else:
        cfda_or_program = program or (f"CFDA {cfda}" if cfda else None)

    abstract = clean_text(award.get("abstractText"), max_length=420) or title
    category = infer_domain_category(title, abstract, default="AI & Data")

    return {
        "id": f"nsf:{award_id}",
        "source": "nsf",
        "sourceLabel": "NSF Awards",
        "opportunityNumber": award_id,
        "title": title,
        "agency": agency,
        "organization": organization,
        "country": "United States",
        "region": "North America",
        "category": category,
        "noticeType": "NSF R&D Award",
        "status": status,
        "amountUsd": amount,
        "openDate": open_date,
        "closeDate": close_date,
        "cfdaOrProgram": cfda_or_program,
        "recipientOrPi": pi_name,
        "abstract": abstract,
        "sourceUrl": f"https://www.nsf.gov/awardsearch/showAward?AWD_ID={award_id}",
    }


def normalize_nih_project(project: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize an NIH RePORTER v2 project record into unified opportunity schema."""
    appl_id = clean_text(project.get("appl_id"))
    project_num = clean_text(project.get("project_num"))
    title = clean_text(project.get("project_title"))
    opp_id = appl_id or project_num
    if not opp_id or not title:
        return None

    ic = project.get("agency_ic_admin") or {}
    ic_name = clean_text(ic.get("name"))
    ic_abbr = clean_text(ic.get("abbreviation"))
    if ic_name and ic_abbr:
        agency = f"NIH ({ic_abbr}) - {ic_name}"
    elif ic_name:
        agency = f"NIH - {ic_name}"
    else:
        agency = clean_text(project.get("agency_code")) or "National Institutes of Health (NIH)"

    pi_name: str | None = None
    pis = project.get("principal_investigators") or []
    if isinstance(pis, list):
        contact_pi = next((p for p in pis if isinstance(p, dict) and p.get("is_contact_pi")), None)
        chosen = contact_pi or (pis[0] if pis and isinstance(pis[0], dict) else None)
        if chosen:
            pi_name = normalize_pi_name(chosen.get("full_name"))
    if not pi_name:
        pi_name = normalize_pi_name(project.get("contact_pi_name"))

    org_obj = project.get("organization") or {}
    organization = clean_text(org_obj.get("org_name")) if isinstance(org_obj, dict) else None
    amount = parse_usd_amount(project.get("award_amount"))
    if amount is None:
        direct = parse_usd_amount(project.get("direct_cost_amt")) or 0.0
        indirect = parse_usd_amount(project.get("indirect_cost_amt")) or 0.0
        if direct + indirect > 0:
            amount = round(direct + indirect, 2)

    is_active = project.get("is_active")
    status = "active" if is_active is True else ("inactive" if is_active is False else "active")

    open_date = normalize_date(project.get("project_start_date") or project.get("award_notice_date"))
    close_date = normalize_date(project.get("project_end_date"))

    cfda = clean_text(project.get("cfda_code"))
    mech = clean_text(project.get("funding_mechanism"))
    opp_foa = clean_text(project.get("opportunity_number"))
    parts = [p for p in (f"CFDA {cfda}" if cfda else None, mech, opp_foa) if p]
    cfda_or_program = " | ".join(parts) if parts else None

    abstract = clean_text(project.get("abstract_text") or project.get("phr_text"), max_length=420) or title
    fallback_url = f"https://reporter.nih.gov/project-details/{opp_id}"
    source_url = ensure_https_url(project.get("project_detail_url"), fallback=fallback_url)
    category = infer_domain_category(title, abstract, default="Health & Biotech")

    return {
        "id": f"nih:{opp_id}",
        "source": "nih",
        "sourceLabel": "NIH RePORTER",
        "opportunityNumber": project_num or opp_foa or opp_id,
        "title": title,
        "agency": agency,
        "organization": organization,
        "country": "United States",
        "region": "North America",
        "category": category,
        "noticeType": "NIH R&D Project",
        "status": status,
        "amountUsd": amount,
        "openDate": open_date,
        "closeDate": close_date,
        "cfdaOrProgram": cfda_or_program,
        "recipientOrPi": pi_name,
        "abstract": abstract,
        "sourceUrl": source_url,
    }


def _extract_wb_deadline(raw_notice: dict[str, Any], notice_text_plain: str | None) -> str | None:
    """Extract normalized submission deadline date from World Bank notice fields."""
    direct = normalize_date(raw_notice.get("submission_deadline_date"))
    if direct:
        return direct
    if notice_text_plain:
        match = re.search(
            r"Submission Deadline Date/Time\s*[:\-]?\s*(\d{4}[/-]\d{2}[/-]\d{2}|\d{2}-[A-Za-z]{3}-\d{4})",
            notice_text_plain,
            flags=re.IGNORECASE,
        )
        if match:
            parsed = normalize_date(match.group(1))
            if parsed:
                return parsed
    return None


def normalize_worldbank_notice(
    raw_notice: dict[str, Any],
    project_info: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Normalize a World Bank procurement notice enriched with parent project metadata."""
    notice_id = clean_text(raw_notice.get("id"))
    if not notice_id:
        return None

    pdata = project_info or {}
    project_id = clean_text(raw_notice.get("project_id") or pdata.get("id")) or notice_id
    project_name = clean_text(raw_notice.get("project_name") or pdata.get("project_name"))
    bid_desc = clean_text(raw_notice.get("bid_description"))
    notice_plain = clean_text(raw_notice.get("notice_text"), max_length=420)

    title = bid_desc or project_name or notice_id
    if project_name and bid_desc and project_name.lower() not in bid_desc.lower() and len(bid_desc) < 75:
        title = f"{project_name}: {bid_desc}"

    country = clean_text(
        raw_notice.get("project_ctry_name")
        or pdata.get("countryshortname")
        or pdata.get("countryname")
        or raw_notice.get("contact_ctry_name")
    ) or "Global / Multi-Country"
    region = clean_text(pdata.get("regionname")) or "International"

    imp_agency = clean_text(pdata.get("impagency"))
    contact_org = clean_text(raw_notice.get("contact_organization"))
    borrower = clean_text(pdata.get("borrower"))
    agency = contact_org or imp_agency or borrower or f"World Bank ({country})"

    notice_type = clean_text(raw_notice.get("notice_type")) or "Procurement Notice"
    notice_status = clean_text(raw_notice.get("notice_status")) or "Published"
    open_date = normalize_date(raw_notice.get("noticedate") or raw_notice.get("submission_date"))
    close_date = _extract_wb_deadline(raw_notice, notice_plain)

    method_code = clean_text(raw_notice.get("procurement_method_code"))
    method_name = clean_text(raw_notice.get("procurement_method_name"))
    group = clean_text(raw_notice.get("procurement_group"))
    method_parts = [p for p in (method_code, method_name, group) if p]
    cfda_or_program = " | ".join(method_parts) if method_parts else project_id

    amount = parse_usd_amount(pdata.get("totalamt")) or parse_usd_amount(pdata.get("totalcommamt"))
    abstract = clean_text(
        bid_desc if (notice_plain is None or len(bid_desc or "") >= 120) else f"{bid_desc or project_name or ''} — {notice_plain}",
        max_length=420,
    ) or title
    category = infer_domain_category(title, abstract, default="Infrastructure & Digital")
    opp_number = clean_text(raw_notice.get("bid_reference_no")) or notice_id

    return {
        "id": f"worldbank:{notice_id}",
        "source": "worldbank",
        "sourceLabel": "World Bank Tenders",
        "opportunityNumber": opp_number,
        "title": title,
        "agency": agency,
        "organization": borrower or organization_fallback(country, project_name),
        "country": country,
        "region": region,
        "category": category,
        "noticeType": notice_type,
        "status": notice_status.lower(),
        "amountUsd": amount,
        "openDate": open_date,
        "closeDate": close_date,
        "cfdaOrProgram": cfda_or_program,
        "recipientOrPi": clean_text(raw_notice.get("contact_name")),
        "abstract": abstract,
        "sourceUrl": f"https://projects.worldbank.org/en/projects-operations/procurement-detail/{notice_id}",
    }


def organization_fallback(country: str, project_name: str | None) -> str | None:
    if project_name:
        return f"{country} — {project_name}" if country and country not in project_name else project_name
    return country or None


async def _request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    max_retries: int = 4,
) -> dict[str, Any]:
    """Execute HTTP request with retry/backoff for transient upstream failures."""
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            response = await client.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=DEFAULT_HEADERS,
            )
            if response.status_code in RETRYABLE_STATUS_CODES and attempt + 1 < max_retries:
                delay = 0.8 * (2**attempt) + random.uniform(0.05, 0.3)
                logger.warning("HTTP %d from %s; retrying in %.2fs", response.status_code, url, delay)
                await asyncio.sleep(delay)
                continue
            response.raise_for_status()
            data = response.json()
            return data if isinstance(data, dict) else {}
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt + 1 < max_retries:
                delay = 0.8 * (2**attempt) + random.uniform(0.05, 0.3)
                logger.warning("Transport error on %s (%s); retrying in %.2fs", url, exc, delay)
                await asyncio.sleep(delay)
                continue
            raise
    if last_exc is not None:
        raise last_exc
    return {}


async def fetch_grants_gov_batch(
    client: httpx.AsyncClient,
    limit: int = 30,
    enrich_details: bool = True,
) -> list[dict[str, Any]]:
    """Fetch active posted federal grants across AI, energy, health, and cybersecurity."""
    per_kw = max(8, (limit // len(GRANTS_KEYWORDS)) + 4)

    async def _search_kw(kw: str) -> list[dict[str, Any]]:
        payload = await _request_json(
            client,
            "POST",
            GRANTS_GOV_SEARCH_URL,
            json_body={"rows": per_kw, "keyword": kw, "oppStatuses": "posted"},
        )
        hits = ((payload.get("data") or {}).get("oppHits")) or []
        return [h for h in hits if isinstance(h, dict)]

    kw_results = await asyncio.gather(*(_search_kw(kw) for kw, _ in GRANTS_KEYWORDS))

    # Round-robin selection across the 4 strategic domains up to `limit` unique opportunities
    selected_hits: list[tuple[dict[str, Any], str]] = []
    seen_ids: set[str] = set()
    pointers = [0] * len(GRANTS_KEYWORDS)

    while len(selected_hits) < limit:
        progressed = False
        for idx, (_, cat_hint) in enumerate(GRANTS_KEYWORDS):
            if len(selected_hits) >= limit:
                break
            hits = kw_results[idx]
            while pointers[idx] < len(hits):
                hit = hits[pointers[idx]]
                pointers[idx] += 1
                oid = clean_text(hit.get("id"))
                if not oid or oid in seen_ids:
                    continue
                seen_ids.add(oid)
                selected_hits.append((hit, cat_hint))
                progressed = True
                break
        if not progressed:
            break

    details_map: dict[str, dict[str, Any] | None] = {}
    if enrich_details and selected_hits:
        sem = asyncio.Semaphore(6)

        async def _fetch_detail(oid: str) -> tuple[str, dict[str, Any] | None]:
            async with sem:
                try:
                    num_id: int | str = int(oid) if oid.isdigit() else oid
                    payload = await _request_json(
                        client,
                        "POST",
                        GRANTS_GOV_DETAIL_URL,
                        json_body={"opportunityId": num_id},
                    )
                    detail = payload.get("data")
                    return oid, (detail if isinstance(detail, dict) else None)
                except Exception as exc:
                    logger.warning("Grants.gov detail lookup failed for %s: %s", oid, exc)
                    return oid, None

        detail_pairs = await asyncio.gather(
            *(_fetch_detail(str(hit.get("id"))) for hit, _ in selected_hits if hit.get("id"))
        )
        details_map = dict(detail_pairs)

    records: list[dict[str, Any]] = []
    for hit, cat_hint in selected_hits:
        oid = str(hit.get("id") or "")
        rec = normalize_grants_gov_record(hit, detail=details_map.get(oid), category_hint=cat_hint)
        if rec is not None:
            records.append(rec)
    return records


async def fetch_nsf_batch(client: httpx.AsyncClient, limit: int = 20) -> list[dict[str, Any]]:
    """Fetch recent NSF R&D awards for artificial intelligence with dollar figures."""
    payload = await _request_json(
        client,
        "GET",
        NSF_AWARDS_URL,
        params={"keyword": "artificial intelligence", "rpp": limit},
    )
    awards = ((payload.get("response") or {}).get("award")) or []
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in awards:
        if not isinstance(item, dict):
            continue
        rec = normalize_nsf_award(item)
        if rec and rec["id"] not in seen:
            seen.add(rec["id"])
            records.append(rec)
        if len(records) >= limit:
            break
    return records


async def fetch_nih_batch(client: httpx.AsyncClient, limit: int = 20) -> list[dict[str, Any]]:
    """Fetch active NIH R&D projects with funding totals via RePORTER v2."""
    fetch_limit = min(50, max(limit * 2, limit))
    payload = await _request_json(
        client,
        "POST",
        NIH_REPORTER_URL,
        json_body={
            "criteria": {
                "is_active": True,
                "advanced_text_search": {
                    "operator": "and",
                    "search_field": "all",
                    "search_text": "artificial intelligence",
                },
            },
            "offset": 0,
            "limit": fetch_limit,
        },
    )
    projects = payload.get("results") or []
    funded: list[dict[str, Any]] = []
    unfunded: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in projects:
        if not isinstance(item, dict):
            continue
        rec = normalize_nih_project(item)
        if not rec or rec["id"] in seen:
            continue
        seen.add(rec["id"])
        if rec.get("amountUsd"):
            funded.append(rec)
        else:
            unfunded.append(rec)
    return [*funded, *unfunded][:limit]


async def fetch_worldbank_batch(client: httpx.AsyncClient, limit: int = 30) -> list[dict[str, Any]]:
    """Fetch World Bank global procurement notices and enrich with parent project metadata."""
    payload = await _request_json(
        client,
        "GET",
        WORLDBANK_NOTICES_URL,
        params={"format": "json", "rows": limit},
    )
    raw_notices = payload.get("procnotices") or []
    if isinstance(raw_notices, dict):
        raw_notices = [v for v in raw_notices.values() if isinstance(v, dict)]
    notices = [n for n in raw_notices if isinstance(n, dict)][:limit]

    project_ids = sorted(
        {clean_text(n.get("project_id")) for n in notices if clean_text(n.get("project_id"))}
    )
    project_cache: dict[str, dict[str, Any]] = {}
    if project_ids:
        chunks = [project_ids[i : i + 20] for i in range(0, len(project_ids), 20)]

        async def _fetch_proj_chunk(chunk: list[str]) -> dict[str, dict[str, Any]]:
            try:
                res = await _request_json(
                    client,
                    "GET",
                    WORLDBANK_PROJECTS_URL,
                    params={"format": "json", "rows": len(chunk), "id": ",".join(chunk)},
                )
                projects = res.get("projects")
                if isinstance(projects, dict):
                    return {str(k).strip(): v for k, v in projects.items() if isinstance(v, dict)}
            except Exception as exc:
                logger.warning("World Bank project enrichment chunk failed: %s", exc)
            return {}

        chunk_results = await asyncio.gather(*(_fetch_proj_chunk(c) for c in chunks))
        for res in chunk_results:
            project_cache.update(res)

    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for notice in notices:
        pid = clean_text(notice.get("project_id")) or ""
        rec = normalize_worldbank_notice(notice, project_info=project_cache.get(pid))
        if rec and rec["id"] not in seen:
            seen.add(rec["id"])
            records.append(rec)
    return records


def build_dataset_payload(
    opportunities: list[dict[str, Any]],
    updated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Build the unified JSON dataset envelope with counts and summary stats."""
    counts_by_source = {"grants_gov": 0, "nsf": 0, "nih": 0, "worldbank": 0}
    agencies: set[str] = set()
    countries: set[str] = set()
    total_trackable_usd = 0.0

    for item in opportunities:
        src = str(item.get("source") or "").lower()
        if src in counts_by_source:
            counts_by_source[src] += 1
        if item.get("agency"):
            agencies.add(str(item["agency"]))
        if item.get("country"):
            countries.add(str(item["country"]))
        amt = item.get("amountUsd")
        if isinstance(amt, (int, float)) and amt > 0:
            total_trackable_usd += float(amt)

    return {
        "updatedAtUtc": updated_at_utc or utc_now_iso(),
        "totalOpportunities": len(opportunities),
        "countsBySource": counts_by_source,
        "agenciesCount": len(agencies),
        "countriesCount": len(countries),
        "totalTrackableUsd": round(total_trackable_usd, 2),
        "sources": {
            "grants_gov": GRANTS_GOV_SEARCH_URL,
            "nsf": f"{NSF_AWARDS_URL}?keyword=artificial+intelligence&rpp=20",
            "nih": NIH_REPORTER_URL,
            "worldbank": f"{WORLDBANK_NOTICES_URL}?format=json&rows=30",
        },
        "opportunities": opportunities,
    }


async def sync_all_opportunities(
    *,
    grants_limit: int = 30,
    nsf_limit: int = 20,
    nih_limit: int = 20,
    wb_limit: int = 30,
    enrich_grants_details: bool = True,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Concurrently fetch, normalize, and merge all four sovereign & research feeds."""

    async def _run(active_client: httpx.AsyncClient) -> dict[str, Any]:
        grants_res, nsf_res, nih_res, wb_res = await asyncio.gather(
            fetch_grants_gov_batch(active_client, limit=grants_limit, enrich_details=enrich_grants_details),
            fetch_nsf_batch(active_client, limit=nsf_limit),
            fetch_nih_batch(active_client, limit=nih_limit),
            fetch_worldbank_batch(active_client, limit=wb_limit),
        )
        merged = [*grants_res, *nsf_res, *nih_res, *wb_res]
        return build_dataset_payload(merged)

    if client is not None:
        return await _run(client)

    timeout = httpx.Timeout(90.0, connect=25.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as owned_client:
        return await _run(owned_client)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync live Grants.gov, NSF, NIH & World Bank opportunities.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH), help="Output JSON file path.")
    parser.add_argument("--grants-limit", type=int, default=30)
    parser.add_argument("--nsf-limit", type=int, default=20)
    parser.add_argument("--nih-limit", type=int, default=20)
    parser.add_argument("--wb-limit", type=int, default=30)
    parser.add_argument("--no-grants-detail", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    payload = asyncio.run(
        sync_all_opportunities(
            grants_limit=args.grants_limit,
            nsf_limit=args.nsf_limit,
            nih_limit=args.nih_limit,
            wb_limit=args.wb_limit,
            enrich_grants_details=not args.no_grants_detail,
        )
    )

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"Synced {payload['totalOpportunities']} opportunities -> {out_path} "
        f"(counts={payload['countsBySource']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
