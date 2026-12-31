"""Daily readers see changes. The full research record remains available."""
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
import json

import pytest

from recovery_updates import matches_pattern, sections
from recovery_watch import compose_digest


def lead(ticker, **fields):
    return dict(dict(ticker=ticker, latest_close=70., stable_reference=100., drop=-31.,
                     watchlist_reason="repeat", closing_trend={"falling": True},
                     business_context={"quarter":"2026-09-30", "readout":"Orders slowed."}), **fields)


def render(history, *rows, session="2026-12-21", support=None):
    parts, count = sections({r["ticker"]:r for r in rows},support or {},session,history)
    return "".join(parts), count


def test_price_pattern_uses_both_thresholds_and_a_stable_range():
    assert matches_pattern(lead("EXACT",drop=-30.,stable_reference=98.))
    assert not matches_pattern(lead("SHALLOW", drop=-29.9))
    assert not matches_pattern(lead("RALLY",quote={"price":80.,"stable_reference":100.}))
    assert not matches_pattern(lead("SPIKE",stable_reference=None))


def test_wait_repeats_are_compact_and_unchanged_skips_stay_hidden_across_gaps():
    history = {}
    held = lead("HELD",hold="Debt needs review.")
    weak = lead("WEAK",negative_cash_flow=True)
    base = lead("BASE",drop=-16.)
    first, count = render(history, base, held, weak)
    assert count == 3 and first.index("Your price pattern") < first.index("Other stocks") < first.index("New skips")
    assert "WEAK (cash outflow)" in first and "Debt needs review." in first
    history = json.loads(json.dumps(history))
    render(history, lead("ANOTHER"), session="2026-12-22")
    repeat, count = render(history,dict(base,latest_close=69.,day="2026-12-23"), held, weak, session="2026-12-23")
    assert count == 2 and "Still waiting" in repeat and "BASE, HELD (pattern, hold)" in repeat
    assert "WEAK" not in repeat and "Orders slowed." not in repeat and "Debt needs review." not in repeat
    assert history["BASE"]["session"] == "2026-12-21"


def test_material_moves_accumulate_from_last_full_update_using_adjusted_prices():
    history = {}
    render(history,lead("ABC"))
    row = lead("ABC",comparison_session="2026-12-21",comparison_close=35.,latest_close=36.)
    assert "Still waiting" in render(history,row,session="2026-12-22")[0]
    row.update(latest_close=38.5)
    result,_ = render(history,lead("OTHER"),row,session="2026-12-23")
    assert result.index("What changed") < result.index("Your price pattern</h2>")
    assert "rose 10.0% since 2026-12-21" in result and "Now Wait" in result
    assert "Still waiting" in render(history,row,session="2026-12-24")[0]


@pytest.mark.parametrize("update,phrase", [
    (dict(business_context={"quarter":"2026-12-31"}), "New quarterly figures"),
    (dict(release_context={"source":["Results · 2026-12-22","https://www.sec.gov/Archives/edgar/data/1/a.htm"]}), "New company filing"),
    (dict(closing_trend={"above_average":True}), "above its 50-day average"),
    (dict(hold="Review financing."), "research hold was added"),
    (dict(negative_cash_flow=True), "Now Skip"),
])
def test_repeats_with_material_changes_lead_the_email(update,phrase):
    history = {}
    render(history,lead("ABC"))
    text,_ = render(history,lead("ABC",**update),session="2027-01-04")
    assert "What changed" in text and phrase in text and "Still waiting" not in text


def test_same_filing_changed_reading_and_truncated_review_are_labeled():
    history = {}
    source = ["Results · 2026-12-15","https://www.sec.gov/Archives/edgar/data/1/a.htm"]
    row = lead("TEST",release_context={"source":source,"durability":{"checks":{
        "partner_bypass":{"status":"risk","reason":"Partners now sell directly."}}}})
    render(history,row)
    row["release_context"] = {"source":source}
    text,_ = render(history,row,session="2026-12-22")
    assert "latest filing date is unchanged" in text
    text,_ = render(history,dict(row,status="Research hold",brief="AI review hit its length limit.",
                                review_gap="AI review hit its length limit."),session="2026-12-23")
    assert "length limit</strong> · TEST" in text and "What changed" not in text
    assert "TEST (pattern, hold)" in text and "hold was added" not in text
    history["TEST"].update(verdict="Skip",reason="Rarely traded 40% higher")
    text,_ = render(history,dict(row,status="Research hold",review_gap="Length limit"),session="2026-12-24")
    assert "from Skip to Wait" not in text and "What changed" not in text
    assert history["TEST"]["verdict"] == "Skip"


def test_skip_returns_on_a_new_warning_and_then_disappears():
    history = {}
    row = lead("WEAK",negative_cash_flow=True)
    render(history,row)
    row.update(release_context={"debt_update":True})
    text,count = render(history,row,session="2026-12-22")
    assert count == 1 and "What changed" in text and "debt check" in text and "Now Skip" in text
    assert render(history,row,session="2026-12-23")[1] == 0


def test_hidden_skips_remain_in_artifacts_but_not_subject_or_either_email_body(tmp_path):
    rows = [lead("HIDDEN",negative_cash_flow=True),lead("REPEAT")]
    for stage in ("early","followup"):
        (tmp_path/(stage+".json")).write_text('{"rows":[]}')
    (tmp_path/"watchlist.json").write_text(json.dumps(rows))
    history = {}
    for day in (21,22):
        (tmp_path/"coverage.json").write_text(json.dumps({"date":f"2026-12-{day}"}))
        _,tickers = compose_digest(tmp_path,datetime(2026,12,day,tzinfo=timezone.utc),history=history)
    assert set(tickers) == {"REPEAT","HIDDEN"}
    msg = BytesParser(policy=policy.default).parsebytes((tmp_path/"digest.eml").read_bytes())
    assert "1 company" in msg["Subject"]
    for kind in ("html","plain"):
        body = msg.get_body((kind,)).get_content()
        assert "HIDDEN" not in body and "Still waiting" in body and "REPEAT" in body
    assert "HIDDEN" in (tmp_path/"research.html").read_text(encoding="utf-8")
    saved = json.loads((tmp_path/"digest.json").read_text(encoding="utf-8"))
    assert {r["digest_update"]["section"] for r in saved["rows"]} == {"omitted","Still waiting"}
