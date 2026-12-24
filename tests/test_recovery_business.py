from datetime import date, datetime, timezone
import json

import pandas as pd
import pytest
from lxml import html

import recovery_watch as watch
import recovery_business as business


AS_OF = date(2026,12,16)
QUARTER = date(2026,10,10)


def sheet(**values):
    return pd.DataFrame({pd.Timestamp("2026-09-30"):values})


def test_lease_only_total_is_not_bank_borrowing():
    row = sheet(**{"Total Debt":538672000, "Capital Lease Obligations":538672000,
                   "Cash And Cash Equivalents":246696000})
    assert business.financing(row,QUARTER,538672000) == "Borrowings $0, leases $538.7M, cash $246.7M."
    assert business.financing(row,QUARTER,600000000) is None
    assert business.financing(row,date(2026,6,30),538672000) is None
    assert business.financing(row.drop("Capital Lease Obligations"),QUARTER,538672000) is None


def test_partial_lease_data_does_not_assign_unknown_liabilities():
    row = sheet(**{"Total Debt":5183e6,"Capital Lease Obligations":1795e6,
                   "Current Debt":349e6,"Long Term Debt":3039e6,
                   "Long Term Capital Lease Obligation":1795e6,"Cash And Cash Equivalents":3085e6})
    assert business.financing(row,QUARTER,5599000064) == (
        "Borrowings $3.39B, long-term leases $1.80B, cash $3.09B.")
    assert business.financing(row.drop("Current Debt"),QUARTER,5599000064) is None
    row.loc["Current Debt"] = 440e6
    assert business.financing(row,QUARTER,5183e6) is None


def profile(ticker, day="2026-09-30", growth=.088):
    return dict(symbol=ticker,quoteType="EQUITY",industryKey="auto-parts",financialCurrency="USD",
                mostRecentQuarter=int(pd.Timestamp(day,tz="UTC").timestamp()),revenueGrowth=growth)


def test_peer_requires_aligned_current_quarters_and_same_industry():
    info = profile("AAP","2026-10-10",-.012)
    choices = business.peer_choices("AAP","auto-parts")
    result = business.comparison("AAP",info,QUARTER,AS_OF,choices,profile)
    assert result["sales"]=="Sales -1.2% vs ORLY +8.8%"
    assert result["peer_quarter"]=="2026-09-30"
    for other in (profile("AAP"),profile("ORLY","2026-08-01"),profile("ORLY","2027-01-01"),
                  dict(profile("ORLY"),industryKey="insurance"),dict(profile("ORLY"),financialCurrency="CAD"),
                  profile("ORLY",growth=float("nan"))):
        result = business.comparison("AAP",info,QUARTER,AS_OF,choices,lambda peer:other)
        assert result["sales"]=="Sales -1.2%" and "peer" not in result
    assert business.quarter_end(profile("AAP","2025-12-31"),"AAP",AS_OF) is None


def test_broad_category_does_not_make_uniforms_a_dolby_peer(monkeypatch):
    monkeypatch.setattr(business.yf,"Industry",lambda *a:pytest.fail("Unrelated businesses"))
    assert business.peer_choices("DLB","specialty-business-services") == []
    assert "ORLY" in business.peer_choices("AAP","auto-parts")


@pytest.mark.parametrize("flow,growth,day,priority", [
    (-34e6,-.069,"2026-09-30",-1),
    (34e6,-.069,"2026-09-30",1),
    (-34e6,.05,"2026-09-30",1),
    (-34e6,-.069,"2025-09-30",1),
    (-34e6,float("nan"),"2026-09-30",1),
    (None,-.069,"2026-09-30",1),
])
def test_low_priority_uses_both_current_operating_signals(flow,growth,day,priority):
    info = dict(profile("TEST",day,growth),operatingCashflow=flow)
    event = dict(stable_reference=100.,price_context={"decade_percentile":.1})
    event.update(watch.operating_flags(info,"TEST",AS_OF))
    assert watch.history_priority(event) == priority


def test_rotation_does_not_promote_a_cash_burning_decline(tmp_path, monkeypatch):
    monkeypatch.setattr("recovery_watch.DAILY_LIMIT", 3)
    from email.parser import BytesParser
    from email.policy import default
    base = dict(latest_close=20.,stable_reference=25.,drop=-20.,watchlist_reason="drop under 30%",
                price_context={"decade_percentile":5.})
    weak = dict(base,ticker="WEAK",negative_cash_flow=True,falling_sales=True)
    leads=[weak,dict(base,ticker="CHEM",name="A & B",industry="Chemicals"),dict(base,ticker="C"),dict(base,ticker="D")]
    (tmp_path/"early.json").write_text('{"rows":[]}')
    (tmp_path/"followup.json").write_text('{"rows":[]}')
    (tmp_path/"coverage.json").write_text('{"date":"2026-12-16"}')
    (tmp_path/"watchlist.json").write_text(json.dumps(leads))
    now=datetime(2026,12,17,1,tzinfo=timezone.utc)
    _,tickers=watch.compose_digest(tmp_path,now,{"D":"2026-12-14"},lambda *a:{"sales":"Sales +2.0%"})
    assert tickers==["CHEM","C","D"]
    msg=BytesParser(policy=default).parsebytes((tmp_path/"digest.eml").read_bytes())
    plain=msg.get_body(("plain",)).get_content().splitlines()
    assert any("A & B (CHEM)" in line for line in plain)
    assert any("$20.00" in line and "Sales +2.0%. Debt breakdown unavailable." in line for line in plain)
    assert "Chemicals · $20.00" in (tmp_path/"research.html").read_text(encoding="utf-8")
    (tmp_path/"watchlist.json").write_text(json.dumps([weak]))
    assert watch.compose_digest(tmp_path,now)[1]==["WEAK"]
    assert "New skips</strong> · WEAK (cash outflow)" in (tmp_path/"digest.html").read_text(encoding="utf-8")
    assert "Falling sales and negative" in (tmp_path/"research.html").read_text(encoding="utf-8")


def test_persistence_requires_separate_years_and_current_weakness():
    annual = pd.DataFrame([ [80.,90.,100.] ],index=["Operating Revenue"],
                          columns=pd.to_datetime(["2025-12-31","2024-12-31","2023-12-31"]))
    assert "Structural risk" in business.sales_trend(annual,pd.DataFrame(),QUARTER,-.012)
    assert "Structural risk" not in business.sales_trend(annual,pd.DataFrame(),QUARTER,.01)
    assert business.sales_trend(annual.iloc[:,:2],pd.DataFrame(),QUARTER,-.012)=="Duration unclear."
    annual.columns=pd.to_datetime(["2025-12-31","2024-12-31","2022-12-31"])
    assert business.sales_trend(annual,pd.DataFrame(),QUARTER,-.012)=="Duration unclear."


def test_cyclical_hint_requires_growth_history_and_comparable_weakness():
    annual = pd.DataFrame([[110.,90.,80.]],index=["Operating Revenue"],
                          columns=pd.to_datetime(["2025-12-31","2024-12-31","2023-12-31"]))
    assert "Possibly cyclical" in business.sales_trend(annual,pd.DataFrame(),QUARTER,-.02,-.04)
    for peer in (None,.03,-.01):
        assert business.sales_trend(annual,pd.DataFrame(),QUARTER,-.02,peer)=="Duration unclear."


def test_margin_uses_prior_year_not_sequential_quarter():
    q = pd.DataFrame([[100.]*5,[4.,10.,5.,3.,7.]],index=["Operating Revenue","Operating Income"],
                     columns=pd.to_datetime(["2026-09-30","2026-06-30","2026-03-31","2025-12-31","2025-09-30"]))
    assert business.sales_trend(pd.DataFrame(),q,QUARTER,.01)=="Operating margin 7.0% → 4.0%. Duration unclear."
    assert business.sales_trend(pd.DataFrame(),q.iloc[:,:4],QUARTER,.01)=="Duration unclear."
    readout = business.operating_readout(.01, business.comparable_margins(q,QUARTER))
    assert "Sales rose" in readout["readout"] and "fell" in readout["readout"]
    assert "margin recovery" in readout["watch"]
    assert "loss-making" in business.operating_readout(.12,(-.1,-.05))["readout"]
    assert "readout" not in business.operating_readout(.15,None)
    assert business.operating_readout(None,(.05,.10)) == {}


def test_low_gets_priority_but_does_not_revive_older_episode():
    low = dict(ticker="LOW",day="2026-12-10",stable_reference=100.,latest_close=65.,cap=1e9,
               price_context={"decade_percentile":4.},drop=-35.,latest_day="2026-12-15")
    other = dict(low,ticker="OTHER",day="2026-12-15",price_context={})
    held = dict(low,day="2026-12-15",hold="Listing notice")
    assert watch.ranked([other,low])==[low,other]
    assert watch.ranked([other,low,held])==[other,held]
    assert watch.watchlist_batch([low,held],"2026-12-15")==[]
    shallow = dict(low,latest_close=82.,drop=-18.)
    assert watch.watchlist_batch([shallow,other],"2026-12-15")[0]["ticker"]=="LOW"


def test_final_three_only_short_digest_and_provider_failure(tmp_path, monkeypatch):
    monkeypatch.setattr("recovery_watch.DAILY_LIMIT", 3)
    base = dict(latest_close=20.,stable_reference=25.,drop=-20.,watchlist_reason="drop under 30%")
    leads=[dict(base,ticker=ticker) for ticker in ("A","B","C")]
    leads.append(dict(base,ticker="LOW",price_context={"decade_percentile":2.3},negative_cash_flow=True))
    (tmp_path/"early.json").write_text('{"rows":[]}')
    (tmp_path/"followup.json").write_text('{"rows":[]}')
    (tmp_path/"coverage.json").write_text('{"date":"2026-12-15"}')
    (tmp_path/"watchlist.json").write_text(json.dumps(leads))
    calls = []
    def lookup(ticker,day):
        calls.append((ticker,day))
        if ticker == "A":
            raise TimeoutError
        return dict(sales="Sales -1.2% vs ORLY +8.8%",trend="Two annual declines. Structural risk.",
                    financing="Borrowings $3.39B, long-term leases $1.80B, cash $3.09B.")
    _,tickers=watch.compose_digest(tmp_path,datetime(2026,12,16,10,tzinfo=timezone.utc),
                                   {"LOW":"2026-12-14"},lookup)
    assert tickers==["A","LOW","B"] and calls==[(t,AS_OF) for t in ["LOW","A","B"]]
    digest=(tmp_path/"digest.html").read_text(encoding="utf-8")
    assert "LOW (cash outflow)" in digest and "Debt breakdown unavailable." in digest
    assert len(html.fromstring(digest).xpath("//p[b]")) == 1 and "<ul" not in digest
    body=(tmp_path/"research.html").read_text(encoding="utf-8")
    assert "Negative trailing operating cash flow." in body
    assert "Debt breakdown unavailable." in body
    assert body.count("Structural risk.")==2
    sections = html.fromstring(body).xpath("//ul")
    assert len(sections) == 3
    assert all(len(section.xpath("./li")) <= 3 and len(section.text_content().split()) <= 42
               for section in sections)


def test_decade_low_survives_profile_limit_and_held_low_stays_out(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path)
    symbols = ["LOW","HELD"]+[f"OTHER{i}" for i in range(25)]
    (tmp_path/"scan_coverage.json").write_text(json.dumps({
        "requested_symbols":symbols,"started_at":"2026-12-01"}))
    (tmp_path/"recovery_support_watch.json").write_text("{}")
    calendar = pd.bdate_range(end="2026-12-15",periods=2660)
    def bars(ticker):
        frame = pd.DataFrame({"Close":100.},index=calendar)
        if ticker != "SPY":
            frame.iloc[-1,0] = 82. if ticker in ("LOW","HELD") else 74.
            if ticker.startswith("OTHER"):
                frame.iloc[:1000,0] = 70.
        return frame
    monkeypatch.setattr(watch,"collect",lambda *a:(tmp_path,{}))
    monkeypatch.setattr(watch,"read_bars",lambda folder,t:bars(t).tail(304))
    monkeypatch.setattr(watch,"fetch_daily",lambda t,*a,**kw:bars(t))
    monkeypatch.setattr(watch,"load_review_holds",lambda:{})
    monkeypatch.setattr(watch,"eligible",lambda *a:True)
    monkeypatch.setattr(watch,"research_hold",lambda info,*args:"Hold" if info["symbol"]=="HELD" else None)
    calls = []
    def profile_for(ticker):
        calls.append(ticker)
        return dict(symbol=ticker,marketCap=1e9,sector="Unknown",industry="None",operatingCashflow=-40.)
    watch.scan(tmp_path,tmp_path,{},datetime(2026,12,16,10,tzinfo=timezone.utc),profile_for)
    rows = json.loads((tmp_path/"watchlist.json").read_text())
    assert len(calls)==24 and "HELD" in calls and "LOW" in calls
    assert rows[0]["ticker"]=="LOW" and rows[0]["negative_cash_flow"]
    assert all(row["ticker"]!="HELD" for row in rows)


def test_release_only_for_final_watchlist_never_overrides_hold(tmp_path, monkeypatch):
    monkeypatch.setattr("recovery_watch.DAILY_LIMIT", 3)
    base = dict(latest_close=20.,stable_reference=30.,drop=-25.,watchlist_reason="smaller drop",
                closing_trend={"falling":True,"text":"Below falling 50-day average ($25.00)."})
    (tmp_path/"early.json").write_text('{"rows":[]}')
    held = dict(ticker="HELD",status="Research hold",brief="Newer disclosure requires review.")
    (tmp_path/"followup.json").write_text(json.dumps({"rows":[held]}))
    (tmp_path/"coverage.json").write_text('{"date":"2026-12-18"}')
    (tmp_path/"watchlist.json").write_text(json.dumps([dict(base,ticker=t) for t in ("A","B","C")]))
    calls = []
    def release(ticker, quarter):
        calls.append((ticker,quarter))
        if ticker == "B":
            raise TimeoutError
        return dict(change="Delayed <orders> hurt sales.",watch="Check new orders.",debt_update=True,
                    source=["Results · 2026-12-17","https://www.sec.gov/Archives/edgar/data/1/a.htm"])
    def financial(ticker,day):
        return dict(quarter="2026-08-31",financing="Borrowings $0.",sales="Sales +2.0%",
                    borrowing=0, leases=0, cash=10e6)
    _,tickers=watch.compose_digest(tmp_path,datetime(2026,12,19,tzinfo=timezone.utc),
                                   business_lookup=financial,release_lookup=release)
    assert tickers==["B","A","HELD"] and calls==[("A","2026-08-31"),("B","2026-08-31")]
    body = (tmp_path/"digest.html").read_text(encoding="utf-8")
    assert "Research hold" in body and "Newer disclosure requires review." in body
    assert "Delayed &lt;orders&gt;" in body and "Check new orders." in body
    assert "Recheck debt" in body and "Results · 2026-12-17" in body
    body = (tmp_path/"research.html").read_text(encoding="utf-8")
    assert "AI release excerpt only" in body and "Filings unreviewed" in body
    assert "Recheck debt" in body and body.count("Borrowings $0.") == 2
    assert "Wait for a turn" in body and "50-day average" in body
    assert "2026-08-31" in body and "Results · 2026-12-17" in body


def test_vendor_sales_do_not_hide_issuer_explanation():
    summary = dict(business_change="Usage fell.",issue_outlook="Duration unclear.",
                   risk="Contracts expiring.",checkpoint="Check renewals.")
    body = watch.brief_company(dict(ticker="ABC",business_summary=summary,
                                     business_context={"sales":"Sales -3.0%"}))
    assert all(value in body for value in summary.values()) and "Sales -3.0%" in body
