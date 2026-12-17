"""Tests for live Grants.gov, NSF, NIH & World Bank ingestion and static guide integrity."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import update_grants  # noqa: E402


def test_clean_text_and_parse_usd_and_dates() -> None:
    assert update_grants.clean_text("<p>Hello &amp; <b>World</b></p>") == "Hello & World"
    assert update_grants.clean_text("   ") is None
    assert update_grants.parse_usd_amount("$1,250,000.50") == 1250000.5
    assert update_grants.parse_usd_amount(0) is None
    assert update_grants.parse_usd_amount("N/A") is None

    assert update_grants.normalize_date("12/16/2026") == "2026-12-16"
    assert update_grants.normalize_date("16-Dec-2026") == "2026-12-16"
    assert update_grants.normalize_date("2026-07-21T00:00:00Z") == "2026-07-21"
    assert update_grants.normalize_date("Sep 19, 2026 12:00:00 AM EDT") == "2026-09-19"
    assert update_grants.normalize_date("n/a") is None

    assert update_grants.normalize_pi_name("CHEN, MARCUS") == "Marcus Chen"


def test_normalizers_handle_all_four_sources() -> None:
    g = update_grants.normalize_grants_gov_record(
        hit={
            "id": "363268",
            "number": "26-512",
            "title": "Unlocking Dataset Value for AI-Enabled Scientific Discovery",
            "agency": "U.S. National Science Foundation",
            "oppStatus": "posted",
            "openDate": "07/21/2026",
            "closeDate": "11/03/2027",
            "cfdaList": ["47.084", "47.049"],
        },
        detail={
            "synopsis": {
                "awardCeiling": "100000000",
                "synopsisDesc": "<p>Advancing scientific datasets with AI.</p>",
            }
        },
        category_hint="AI & Data",
    )
    assert g is not None
    assert g["id"] == "grants_gov:363268"
    assert g["amountUsd"] == 100000000.0
    assert g["openDate"] == "2026-07-21"
    assert g["closeDate"] == "2027-11-03"
    assert g["sourceUrl"] == "https://www.grants.gov/search-results-detail/363268"

    nsf = update_grants.normalize_nsf_award(
        {
            "id": "2535322",
            "title": "Trustworthy Cyber-Physical Microgrids",
            "orgLongName": "Directorate for Engineering",
            "pdPIName": "Elena Alvarez",
            "awardeeName": "Georgia Tech Research Corp",
            "estimatedTotalAmt": "625000",
            "activeAwd": "true",
            "startDate": "03/01/2026",
            "expDate": "02/28/2031",
            "cfdaNumber": "47.041",
            "fundProgramName": "Energy, Power, Control, and Networks",
            "abstractText": "Cybersecurity and resilience for smart grids.",
        }
    )
    assert nsf is not None
    assert nsf["id"] == "nsf:2535322"
    assert nsf["amountUsd"] == 625000.0
    assert nsf["category"] == "Cybersecurity"
    assert nsf["sourceUrl"] == "https://www.nsf.gov/awardsearch/showAward?AWD_ID=2535322"

    nih = update_grants.normalize_nih_project(
        {
            "appl_id": 11124580,
            "project_num": "1R01CA301234-01",
            "project_title": "Multimodal Oncology Pathology AI",
            "agency_ic_admin": {"abbreviation": "NCI", "name": "National Cancer Institute"},
            "principal_investigators": [{"full_name": "ALVAREZ, ELENA", "is_contact_pi": True}],
            "organization": {"org_name": "Fred Hutchinson Cancer Center"},
            "award_amount": 1850000,
            "is_active": True,
            "project_start_date": "2026-05-15T00:00:00Z",
            "project_end_date": "2030-04-30T00:00:00Z",
            "cfda_code": "93.394",
            "funding_mechanism": "RP",
            "abstract_text": "Deep learning clinical risk stratification.",
        }
    )
    assert nih is not None
    assert nih["id"] == "nih:11124580"
    assert nih["recipientOrPi"] == "Elena Alvarez"
    assert nih["amountUsd"] == 1850000.0

    wb = update_grants.normalize_worldbank_notice(
        {
            "id": "OP00487548",
            "project_id": "P173373",
            "project_name": "Digital Acceleration Project",
            "notice_type": "Invitation for Bids",
            "notice_status": "Published",
            "noticedate": "16-Dec-2026",
            "bid_reference_no": "RW-RISA-583924-GO-RFB",
            "bid_description": "Enterprise PKI Upgrade",
            "procurement_method_code": "RFB",
            "procurement_method_name": "Request for Bids",
            "notice_text": "<div>Submission Deadline Date/Time: 2027/01/26</div>",
        },
        project_info={
            "id": "P173373",
            "countryshortname": "Rwanda",
            "regionname": "Eastern and Southern Africa",
            "impagency": "Rwanda Information Society Authority",
            "borrower": "Republic of Rwanda",
            "totalamt": "100,000,000",
        },
    )
    assert wb is not None
    assert wb["id"] == "worldbank:OP00487548"
    assert wb["country"] == "Rwanda"
    assert wb["amountUsd"] == 100000000.0
    assert wb["closeDate"] == "2027-01-26"


def test_sync_all_opportunities_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.grants.gov/v1/api/search2" in url:
            body = json.loads(request.content.decode("utf-8"))
            kw = body.get("keyword", "")
            idx = abs(hash(kw)) % 1000
            return httpx.Response(
                200,
                json={
                    "data": {
                        "oppHits": [
                            {
                                "id": f"900{idx}",
                                "number": f"FOA-{idx}",
                                "title": f"Federal {kw} Initiative",
                                "agency": "Department of Energy",
                                "oppStatus": "posted",
                                "openDate": "11/01/2026",
                                "closeDate": "03/15/2027",
                                "cfdaList": ["81.089"],
                            }
                        ]
                    }
                },
            )
        if "api.grants.gov/v1/api/fetchOpportunity" in url:
            return httpx.Response(
                200,
                json={"data": {"synopsis": {"awardCeiling": "5000000", "synopsisDesc": "Live grant synopsis"}}},
            )
        if "api.nsf.gov/services/v1/awards.json" in url:
            return httpx.Response(
                200,
                json={
                    "response": {
                        "award": [
                            {
                                "id": "2600001",
                                "title": "Foundation Model Safety",
                                "awardeeName": "MIT",
                                "estimatedTotalAmt": "750000",
                                "activeAwd": "true",
                                "startDate": "09/01/2026",
                                "expDate": "08/31/2029",
                            }
                        ]
                    }
                },
            )
        if "api.reporter.nih.gov/v2/projects/search" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "appl_id": 11500001,
                            "project_num": "1R01AI200100-01",
                            "project_title": "AI Clinical Triage",
                            "organization": {"org_name": "Stanford University"},
                            "award_amount": 920000,
                            "is_active": True,
                            "project_start_date": "2026-08-01T00:00:00Z",
                            "project_end_date": "2029-07-31T00:00:00Z",
                        }
                    ]
                },
            )
        if "search.worldbank.org/api/v2/procnotices" in url:
            return httpx.Response(
                200,
                json={
                    "procnotices": [
                        {
                            "id": "OP00999001",
                            "project_id": "P180111",
                            "project_name": "Grid Modernization Program",
                            "notice_type": "Invitation for Bids",
                            "notice_status": "Published",
                            "noticedate": "16-Dec-2026",
                            "bid_description": "Substation SCADA Upgrade",
                        }
                    ]
                },
            )
        if "search.worldbank.org/api/v2/projects" in url:
            return httpx.Response(
                200,
                json={
                    "projects": {
                        "P180111": {
                            "id": "P180111",
                            "countryshortname": "Kenya",
                            "regionname": "Eastern and Southern Africa",
                            "impagency": "Kenya Power",
                            "totalamt": "150,000,000",
                        }
                    }
                },
            )
        return httpx.Response(404)

    async def _run() -> dict:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await update_grants.sync_all_opportunities(
                grants_limit=4,
                nsf_limit=1,
                nih_limit=1,
                wb_limit=1,
                client=client,
            )

    payload = asyncio.run(_run())
    assert payload["countsBySource"] == {"grants_gov": 4, "nsf": 1, "nih": 1, "worldbank": 1}
    assert payload["totalOpportunities"] == 7
    assert payload["totalTrackableUsd"] > 170_000_000


def test_populated_opportunities_json_and_guides_integrity() -> None:
    data_path = ROOT_DIR / "data" / "opportunities.json"
    assert data_path.is_file(), "data/opportunities.json must be generated"
    data = json.loads(data_path.read_text(encoding="utf-8"))

    assert data["countsBySource"] == {"grants_gov": 30, "nsf": 20, "nih": 20, "worldbank": 30}
    assert data["totalOpportunities"] == 100
    assert len(data["opportunities"]) == 100

    for item in data["opportunities"]:
        assert item["id"]
        assert item["title"]
        assert item["agency"]
        assert item["sourceUrl"].startswith("https://")
        if item["source"] in {"nsf", "nih"}:
            assert isinstance(item["amountUsd"], (int, float)) and item["amountUsd"] > 0

    guide_files = sorted(
        p for p in (ROOT_DIR / "guides").glob("*.html") if p.name != "index.html"
    )
    assert len(guide_files) == 8

    sitemap_text = (ROOT_DIR / "sitemap.xml").read_text(encoding="utf-8")
    slop_re = re.compile(r"\b(example\.com|John Doe|Lorem ipsum|TODO)\b", re.IGNORECASE)

    for guide in guide_files:
        content = guide.read_text(encoding="utf-8")
        assert '"@type": "Article"' in content, f"Missing Article schema in {guide.name}"
        assert '"@type": "FAQPage"' in content, f"Missing FAQPage schema in {guide.name}"
        assert guide.name in sitemap_text, f"Guide missing from sitemap.xml: {guide.name}"
        assert not slop_re.search(content), f"Placeholder text found in {guide.name}"

    for root_file in ("index.html", "app.js", "styles.css", "src/grants.mjs", "scripts/update_grants.py"):
        txt = (ROOT_DIR / root_file).read_text(encoding="utf-8")
        assert not slop_re.search(txt), f"Placeholder text found in {root_file}"
