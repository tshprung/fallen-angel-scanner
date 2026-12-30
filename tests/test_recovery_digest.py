from datetime import datetime, timezone
import json

import pandas as pd
import pytest

from recovery_digest import assessment, history_band, review_window, story, story_priority
from recovery_updates import matches_pattern, sections
from recovery_durability import checked_review
from recovery_prices import recovery_context
from recovery_watch import compose_digest, meets_recovery_goal, ranked, watchlist_priority


SOURCE = ("Results", "https://www.sec.gov/Archives/edgar/data/1/results.htm")
DRIVER = "The new factory has already reduced shipping costs."


def example(years=(110, 110, 110, 110, 110), claim=DRIVER):
    calendar = pd.bdate_range("2020-12-01", "2025-12-31")
    prices = pd.Series(100., index=calendar)
    for year, value in enumerate(years, 2021):
        prices.loc[str(year)] = value
    prices.iloc[-1] = 70.
    history = recovery_context(prices, calendar, calendar[-2], 100.)
    review = checked_review({"durability":{"recovery_driver":dict(
        status="documented", reason=DRIVER, evidence=claim)}}, [(*SOURCE, DRIVER)], excerpt=True)
    return dict(ticker="ABC", name="A & B", day="2025-12-31", cap=1e9, drop=-30.,
                latest_close=70., stable_reference=100., price_context=history,
                closing_trend={"falling":False}, watchlist_reason="repeat",
                release_context={"durability":review, "source":SOURCE},
                business_context=dict(financing="Borrowings $0.", borrowing=0, leases=0, cash=50e6,
                                      profitable_and_generating_cash=True,
                                      readout="Orders slowed.", watch="Check the next quarter."))


def timed(stamp="March 31, 2026", sentence="We expect the new plant to start shipping on {}."):
    passage = sentence.format(stamp)
    raw = dict(status="documented", reason="The new plant will supply more customers.",
               evidence=passage, milestone_date=stamp)
    row = dict(example(), latest_day="2025-12-31", stable_reference=91.)
    row["durability"] = checked_review({"durability":{"recovery_driver":raw}}, [(*SOURCE, passage)])
    return row


def test_price_room_uses_current_basis_and_unrounded_threshold():
    exact = timed()
    assert meets_recovery_goal(exact) and matches_pattern(exact)
    assert review_window(exact) == "near"
    below = dict(exact, stable_reference=90.999)
    assert not meets_recovery_goal(below) and not matches_pattern(below)
    assert not matches_pattern(dict(exact, latest_close=64.57, stable_reference=83.66))
    for quote in [{"price":70.01, "stable_reference":91.}, {"price":70.}]:
        assert review_window(dict(exact,quote=quote)) is None


@pytest.mark.parametrize("stamp,expected", [
    ("December 31, 2025", None), ("2026-01-01","near"), ("Jan. 2026","near"),
    ("February 30, 2026",None), ("March 2026","near"), ("April 1, 2026",None),
    ("Q1 2026",None), ("",None),
])
def test_milestone_timing_boundaries(stamp, expected):
    assert review_window(timed(stamp)) == expected


@pytest.mark.parametrize("sentence", [
    "The company expects to report earnings on {}.",
    "The plant will not open in {}.",
    "We expect operations after {}.",
    "Operations started in {}.",
    "We expect to open between {} and April 2026.",
    "The new plant will open soon. We met on {}.",
])
def test_ambiguous_dates_do_not_promote_a_driver(sentence):
    assert review_window(timed("January 2026",sentence)) is None


def test_timing_must_be_in_the_matched_passage():
    raw = dict(status="documented", reason=DRIVER, evidence=DRIVER, milestone_date="January 2026")
    review = checked_review({"durability":{"recovery_driver":raw}}, [(*SOURCE, DRIVER+" January 2026")])
    assert review["checks"]["recovery_driver"]["status"] == "documented"
    assert review_window(dict(timed(),durability=review)) is None


def test_dated_driver_never_clears_risk_or_missing_checks():
    row = timed()
    for change in (dict(hold="Review debt"), dict(drop=-29.9), dict(negative_cash_flow=True),
                   dict(closing_trend={"falling":True,"two_higher":True}),
                   dict(release_context={"debt_update":True}), dict(price_context={}),
                   dict(business_context=dict(row["business_context"], operating_warning="Margins fell.")),
                   dict(outside={"findings":{"regulation":{"signal":"risk"}}})):
        assert review_window(dict(row, **change)) is None


def test_rank_and_digest_prioritize_timed_30_over_undated_50_then_expire(tmp_path):
    fast = dict(timed(), quote={"price":70., "stable_reference":91.})
    slow = dict(example(), ticker="LONG", stable_reference=105.)
    assert review_window(slow) == "longer"
    assert story_priority(fast) > story_priority(slow)
    for key, value in [("early",{"rows":[]}),("followup",{"rows":[slow,fast]}),
                       ("coverage",{"date":"2025-12-31"})]:
        (tmp_path/(key+".json")).write_text(json.dumps(value))
    order, history = [], {}
    compose_digest(tmp_path, datetime(2026,1,1,1,tzinfo=timezone.utc), history=history,
                   external_lookup=lambda rows: order.extend(rows))
    assert order == ["ABC","LONG"]
    body = (tmp_path/"digest.html").read_text(encoding="utf-8")
    assert body.index("Next 2–3 months") < body.index("Longer watch")
    assert "+30% needs $91.00" in body and "milestone expected March 31, 2026" in body
    assert SOURCE[1] in body and "No stock passed" not in body
    expired = "".join(sections({"ABC":fast}, {}, "2026-03-31", history)[0])
    assert "No longer meets" in expired and "No stock passed" in expired
    assert "milestone expected" not in expired


def test_early_bounce_breaks_a_tie_without_creating_a_timed_case():
    row = example()
    turn = dict(row, ticker="TURN",closing_trend={"falling":False,"two_higher":True})
    assert ranked([row,turn])[0] == turn
    assert story_priority(turn) > story_priority(row)
    assert not review_window(turn)


def test_full_years_count_adjusted_sessions_and_distinguish_brief_price_peak():
    common = example()
    spike = dict(example((75,75,75,75,110)),ticker="SPIKE")
    # A single year can straddle 20% because of exchange holidays.
    spike["price_context"]["above_goal_days"] = 80
    assert history_band(spike) == -1 and history_band(common) == 1
    assert watchlist_priority(common) > watchlist_priority(spike)
    assert ranked([spike,common])[0] == common
    assert assessment(spike)[0] == "Skip"
    assert "40% higher" in story(spike)
    assert common["price_context"]["above_goal_days"] == common["price_context"]["five_year_days"]-1


def test_missing_session_and_short_listing_do_not_imply_rare_highs():
    cal = pd.bdate_range("2019-01-01","2026-01-01")
    prices = pd.Series(100.,index=cal)
    for incomplete in [prices.iloc[-800:],prices.drop(cal[-1010])]:
        h = recovery_context(incomplete,cal,cal[-2],100.)
        assert "five_year_days" not in h
        assert history_band({"price_context":h}) == 0
        assert assessment(dict(example(), price_context=h))[0] == "Wait"


def test_high_frequency_does_not_cancel_erosion_or_override_warnings():
    slide = example((170,140,130,110,115))
    assert slide["price_context"]["eroding"]
    assert history_band(slide) == 1 and assessment(slide)[0] == "Skip"
    assert story_priority(example()) > story_priority(slide)
    assert "several years" in story(slide)
    assert not example((110,110,110,110,75))["price_context"]["eroding"]


def test_only_cited_operating_change_improves_rank():
    good = example()
    unverified = example(claim="We hope that costs will decline.")
    assert assessment(good)[0] == "Interesting"
    weak = dict(good, business_context=dict(good["business_context"],profitable_and_generating_cash=False))
    assert assessment(weak)[0] != "Interesting"
    assert assessment(unverified)[0] == "Wait"
    assert story_priority(good) > story_priority(unverified)
    assert DRIVER not in story(unverified)
    assert DRIVER in story(good) and "A &amp; B" in story(good)
    assert assessment(dict(good,stable_reference=90.))[0] == "Possible"
    assert assessment(dict(good,closing_trend={"falling":True}))[0] == "Possible"
    assert assessment(dict(good,quote={"price":91.,"stable_reference":100.}))[0] == "Possible"
    assert assessment(dict(good,quote={"price":91.}))[0] == "Wait"
    assert "Duration unknown" == good["release_context"]["durability"]["outlook"]


@pytest.mark.parametrize("warning", [
    dict(hold="Liquidity not verified."), dict(status="Research hold"),
    dict(negative_cash_flow=True), dict(price_context={"declining":True}),
    dict(outside={"findings":{"regulation":{"signal":"risk","finding":"Permit suspended.",
                                             "url":"https://www.ftc.gov/news/a","host":"www.ftc.gov"}}}),
])
def test_catalyst_cannot_clear_a_warning(warning):
    row = dict(example(),**warning)
    assert assessment(row)[0] in ("Wait","Skip")
    assert DRIVER not in story(row)


def test_later_results_can_explain_a_hold_without_clearing_it(tmp_path):
    fresh = dict(ticker="NEW",status="Research hold",newer_results=True,
                 brief="Newer earnings disclosure requires review.")
    other = dict(ticker="OTHER",status="Research hold",brief="Review financing.")
    for key, value in [("early",{"rows":[]}),("followup",{"rows":[fresh,other]}),
                       ("coverage",{"date":"2026-12-21"})]:
        (tmp_path/(key+".json")).write_text(json.dumps(value))
    calls = []
    def lookup(ticker, quarter):
        calls.append(ticker)
        return dict(change="Two large orders slipped.",watch="Check progress in January.",source=SOURCE)
    compose_digest(tmp_path,datetime.now(timezone.utc),release_lookup=lookup)
    text = (tmp_path/"digest.html").read_text(encoding="utf-8")
    assert calls == ["NEW"] and "Two large orders slipped." in text
    assert "Check progress in January." in text and text.count("Research hold") == 2
    assert "Interesting" not in text and "Possible" not in text


def test_release_cannot_mask_worsening_operating_results_or_a_relative_fall():
    from recovery_business import operating_readout
    row = example()
    row["release_context"]["change"] = "Sales rose because new products sold well."
    row["business_context"].update(operating_readout(.092,(.08,.024)),sales_growth=.092)
    row.update(peak_day="2025-12-03",day="2025-12-17",drop=-31.34,
               peer="XLV",peer_move=-6.5,latest_close=72.)
    text = story(row)
    assert "Profit per dollar of sales fell" in text
    assert "new products sold well" in text
    assert "At alert -31.3% vs sector fund -6.5%" in text
    row.update(peer_move=3.0)
    assert "sector fund +3.0%" in story(row)
    row.update(peer_move=None)
    assert "sector fund" not in story(row)
    row["business_context"].update(operating_readout(-.146,(.117,.06)),sales_growth=-.146)
    assert "Sales fell" in story(row) and "Sales rose" not in story(row)
    row.update(hold="Confirm debt.")
    assert "Confirm debt" in story(row) and "Sales rose" not in story(row)


def test_repeat_watchlist_release_cannot_bypass_a_new_results_hold(tmp_path):
    row = example()
    note = row.pop("release_context")
    note.update(newer_results=True, change="Sales slowed.")
    for key, value in [("early",{"rows":[]}),("followup",{"rows":[]}),
                       ("watchlist",[row]),("coverage",{"date":"2026-12-21"})]:
        (tmp_path/(key+".json")).write_text(json.dumps(value))
    compose_digest(tmp_path,datetime.now(timezone.utc),release_lookup=lambda *args:note)
    body = (tmp_path/"digest.html").read_text(encoding="utf-8")
    assert "Research hold" in body and "Sales slowed" in body
    assert "Interesting" not in body and DRIVER not in body
