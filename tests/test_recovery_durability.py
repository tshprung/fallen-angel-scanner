"""Fictional businesses, offline issuer documents and stubbed model calls only."""
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
import json

import pytest

import recovery_followup as research
from recovery_cases import BUSINESS_TOPICS
from recovery_durability import TOPICS, checked_review
from recovery_watch import brief_company, compose_digest

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
URL = "https://www.sec.gov/Archives/edgar/data/1/"
FACTS = {
    "customer_need_5y": "Users renewed contracts for five more years.",
    "technology_relevance": "Our software integrates competing automated systems.",
    "partner_bypass": "Partners extended exclusive distribution agreements through 2031.",
    "regulatory_direction": "The city expanded the operating permit area.",
    "setback": "The cancelled shipments resumed after the strike ended.",
}
DIRECT = "Fleet partners now sell directly to riders."
SOURCE = ("10-Q filed 2026-12-01", URL + "filing.htm")
DOCS = [(*SOURCE, " ".join(FACTS.values()) + " " + DIRECT)]


def answer():
    return {"durability": {key: dict(status="temporary" if key == "setback" else "support",
                                    reason=fact, evidence=fact) for key, fact in FACTS.items()}}


def test_complete_filing_review_and_scope_limits():
    assert set(TOPICS) == {"customer_need_5y", "technology_relevance", "partner_bypass", "regulatory_direction"}
    assert set(TOPICS).issubset(BUSINESS_TOPICS)
    review = checked_review(answer(), DOCS)
    assert review["outlook"] == "Possibly temporary"
    assert checked_review(answer(), DOCS, excerpt=True)["outlook"] == "Duration unknown"
    assert checked_review({}, DOCS)["outlook"] == "Duration unknown"
    data = answer()
    data["durability"]["regulatory_direction"]["status"] = "mixed"
    assert checked_review(data, DOCS)["outlook"] == "Duration unknown"


@pytest.mark.parametrize("bad", [
    None, {"status": "support", "reason": "No problems."},
    dict(status="support", reason="Renewals rose 99%.", evidence=FACTS["customer_need_5y"]),
    dict(status="support", reason="Buy the stock.", evidence=FACTS["customer_need_5y"]),
    dict(status="support", reason="Demand held.", evidence="Customers signed new contracts for seven years."),
    dict(status="favourable", reason="Demand held.", evidence=FACTS["customer_need_5y"]),
])
def test_unverified_finding_cannot_clear_review(bad):
    data = answer()
    data["durability"]["customer_need_5y"] = bad
    review = checked_review(data, DOCS)
    assert review["checks"]["customer_need_5y"] == {"status": "unknown"}
    assert review["outlook"] == "Duration unknown"
    assert "Unclear — five-year demand" in brief_company(dict(ticker="A", durability=review))


def test_quote_cannot_span_sources():
    docs = [(*SOURCE, "Users renewed contracts"), (*SOURCE, "for five more years.")]
    assert checked_review(answer(), docs)["checks"]["customer_need_5y"]["status"] == "unknown"


@pytest.mark.parametrize("topic", [*TOPICS, "setback"])
def test_any_persistent_threat_overrides_temporary_and_never_clears_a_hold(topic):
    data = answer()
    data["durability"][topic]["status"] = "structural" if topic == "setback" else "risk"
    review = checked_review(data, DOCS)
    row = dict(ticker="A", durability=review)
    assert "🔴 A — Structural risk" in brief_company(row)
    for extra in [dict(hold="Financing concern"), dict(release_context={"warning": "Restatement."})]:
        body = brief_company(dict(row, **extra))
        assert "Research hold" in body and "Structural risk" not in body


def test_watchlist_can_flag_bypass_without_claiming_full_review():
    data = dict(answer(), change="", change_evidence="", watch="", watch_evidence="")
    data["durability"]["partner_bypass"] = dict(status="risk", reason=DIRECT, evidence=DIRECT)
    note = research.checked_note(json.dumps(data), DIRECT, SOURCE)
    # A rejected operating summary must not erase a separate supported risk.
    data.update(change="Buy the stock.", change_evidence=DIRECT)
    note = research.checked_note(json.dumps(data), DIRECT, SOURCE)
    assert "change" not in note
    body = brief_company(dict(ticker="RIDE", watchlist_reason="moderate fall", release_context=note))
    assert "Structural risk" in body and "AI release excerpt only" in body
    assert "Partner bypass (risk)" in body and DIRECT in body
    assert "Unclear — five-year demand, technology, regulation" in body


def test_dated_review_flows_to_both_email_formats_and_artifact(tmp_path, monkeypatch):
    event = dict(ticker="RIDE", key="RIDE@2026-12-14", day="2026-12-14", peak_day="2026-12-01",
                 cap=1e10, latest_close=65., stable_reference=100.)
    state = {"early_seen": [event["key"]], "watch": {event["key"]: event}}
    evidence = [SOURCE, ("Results", URL+"results.htm"), ("8-K filed 2026-12-19", URL+"deal.htm")]
    packet = "\n\n".join(label + "\n" + text for (label, _), text in
                          zip(evidence, [" ".join(FACTS.values()), "Quarterly results.", DIRECT]))
    monkeypatch.setattr(research, "evidence", lambda *args: (packet, evidence))
    monkeypatch.setattr(research, "Wallet", lambda: object())
    monkeypatch.setattr(research, "refresh", lambda *args: None)
    data = dict(answer(), business_change="Service resumed.", risk="Lower fees.", checkpoint="Check margins.")
    data["durability"]["partner_bypass"] = dict(status="risk", reason=DIRECT, evidence=DIRECT)
    calls = []

    def model(name, *args):
        calls.append(name)
        return json.dumps(data) if name == research.REVIEW_MODEL else "draft"

    monkeypatch.setattr(research, "model_call", model)
    row, = research.followup(state, NOW)
    state["reviewed"] = {event["key"]: row["fingerprint"]}
    assert research.followup(state, NOW) == []
    assert calls == [research.MODEL, research.REVIEW_MODEL]
    for name, payload in [("early", {"rows": []}), ("followup", {"rows": [row]}),
                          ("coverage", {"date": "2026-12-18"})]:
        (tmp_path / (name+".json")).write_text(json.dumps(payload), encoding="utf-8")
    compose_digest(tmp_path, NOW)
    message = BytesParser(policy=policy.default).parsebytes((tmp_path/"digest.eml").read_bytes())
    for subtype in ("plain", "html"):
        body = message.get_body((subtype,)).get_content()
        assert "New skips" in body and "RIDE (structural risk)" in body
        assert "Five-year demand" not in body and DIRECT not in body
    details = (tmp_path/"research.html").read_text(encoding="utf-8")
    assert all(label in details for label in TOPICS.values())
    assert "Structural risk" in details and DIRECT in details and "Check margins." in details
    assert URL+"deal.htm" in details
    output = json.loads((tmp_path/"digest.json").read_text(encoding="utf-8"))
    item = output["rows"][0]["durability"]["checks"]["partner_bypass"]
    assert item["evidence"] == DIRECT and item["source"] == list(evidence[-1])


@pytest.mark.parametrize("model,fields", [(research.MODEL, research.NOTE_FIELDS), (research.REVIEW_MODEL, None)])
def test_live_request_schema_requires_every_check(monkeypatch, model, fields):
    class Stub:
        def change(self, operation):
            pass

    class Stop(Exception):
        pass

    def inspect(url, **kwargs):
        schema = kwargs["json"]["text"]["format"]["schema"]
        assert "durability" in schema["required"]
        assert set(schema["properties"]["durability"]["required"]) == set(FACTS) | {"recovery_driver"}
        assert kwargs["json"]["max_output_tokens"] == research.MAX_OUTPUT
        assert research.GUIDE in kwargs["json"]["instructions"]
        raise Stop

    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setattr(research.requests, "post", inspect)
    with pytest.raises(Stop):
        research.model_call(model, "text", "RIDE", Stub(), "id", fields=fields,
                            instructions=research.NOTE_INSTRUCTIONS if fields else research.INSTRUCTIONS)
