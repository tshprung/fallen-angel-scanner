from datetime import date, datetime, timezone
from email import policy
from email.parser import BytesParser
import json

import pandas as pd
import pytest

import recovery_followup as research
import recovery_prices
import recovery_watch as watch
from recovery_prices import bounce_status, drop_events, historical_reference, historical_support, pre_drop_median
from sec_filings import SourceUnavailable

NOW = datetime(2026,11,23,15,tzinfo=timezone.utc)
# Daily NVDA closes as published for Oct 20–Nov 20. No Monday bar is an input.
NVDA = [216.47,221.97,212.21,210.96,216,217.94,215.38,213.66,204.64,202.06,206.69,
        200.13,181.60,186.64,178.67,168.89,173.73,166.19,162.85,156.14,155.46,150.96,145.98,125.53]

def bars(values, start="2026-10-20"):
    return pd.DataFrame({"Close":values,"Adj Close":values},index=pd.bdate_range(start,periods=len(values)))

def nvda():
    h=bars(NVDA)
    e,=drop_events(h,h.index,h.index[0])
    return dict(e,ticker="NVDA",key="NVDA@"+e["day"],cap=1e12,name="NVIDIA",peer="SOXX",peer_move=None,
                latest_day=e["day"],latest_close=e["close"],stable_reference=180.,hold=None)

def preview(tmp_path,kind,rows):
    watch.compose(tmp_path,kind,rows,{"date":"2026-11-20","universe_date":"2026-11-12","requested":1,"gaps":{}},NOW)
    message=BytesParser(policy=policy.default).parsebytes((tmp_path/(kind+".eml")).read_bytes())
    return message.get_body(("html",)).get_content()

def test_nvda_replay_and_email(tmp_path):
    h=bars(NVDA)
    assert not drop_events(h.iloc[:-1],h.index[:-1],h.index[0])
    e=nvda()
    assert (e["day"],e["peak_day"],e["drop"])==("2026-11-20","2026-11-06",-32.74)
    assert watch.latest_session(NOW).isoformat()==e["day"]
    assert "Research pending" in preview(tmp_path,"early",[e])
    update=dict(e,brief="Filing evidence under review.",status="Research hold",quote={"price":167.04,"at":"2026-11-23 open","reference":186.64,"stable_reference":180.})
    html=preview(tmp_path,"followup",[update])
    assert "$233.86" in html and "+7.8%" in html

def test_missing_sessions_and_distributions():
    h=bars([100.]*12+[65.]*3)
    assert len(drop_events(h,h.index,h.index[0]))==1
    assert not drop_events(h.drop(h.index[9]),h.index,h.index[0])
    h["Adj Close"]=65.
    h["Dividends"]=0.
    h.iloc[1,h.columns.get_loc("Dividends")]=.01
    assert not drop_events(h,h.index,h.index[0])


def test_retry_only_missing_closes_once_with_full_validation(monkeypatch, tmp_path):
    end = date(2026,12,15)
    calls = []
    def fetch(symbol, day, lookback_days=440):
        assert day == end
        calls.append((symbol,lookback_days))
        if symbol == "INVALID":
            raise ValueError("Invalid daily calendar")
        if symbol == "GOOD" or (symbol == "RETRY" and lookback_days == 441):
            return bars([40.,41.], "2026-12-14")
        return bars([12.], "2026-12-14")
    monkeypatch.setattr(recovery_prices, "fetch_daily", fetch)
    folder,gaps = recovery_prices.collect(["INVALID","GOOD","RETRY","STALE"],end,tmp_path)
    assert sorted(s for s,n in calls if n==441) == ["RETRY","STALE"]
    assert len(calls) == 6 and set(gaps) == {"STALE","INVALID"}
    assert not (folder/"STALE.json").exists()
    assert recovery_prices.read_bars(folder,"RETRY").Close.tolist() == [40.,41.]


def test_recovery_prices_ignore_only_distributions_outside_request(monkeypatch):
    def stamp(day):
        return int(datetime.fromisoformat(day + "T14:30:00+00:00").timestamp())

    chart = {
        "timestamp":[stamp("2025-09-22"),stamp("2026-12-04")],
        "indicators":{"quote":[{"close":[100.,95.]}],"adjclose":[{"adjclose":[95.,95.]}]},
        "events":{"dividends":{"old":{"date":stamp("2025-09-19"),"amount":1.831},
                               "current":{"date":stamp("2026-12-04"),"amount":5.}}},
    }
    monkeypatch.setattr(recovery_prices, "chart", lambda *args:chart)
    result = recovery_prices.fetch_daily("SPY",date(2026,12,4))
    assert result.Dividends.tolist() == [0.,5.]
    chart["events"]["dividends"]["missing"] = {"date":stamp("2025-09-23"),"amount":1.}
    with pytest.raises(ValueError,match="Distribution without price bar on 2025-09-23"):
        recovery_prices.fetch_daily("SPY",date(2026,12,4))


@pytest.fixture
def incomplete_daily(monkeypatch):
    def stamp(day, clock):
        return int(datetime.fromisoformat(f"2026-12-{day}T{clock}+00:00").timestamp())
    payload = {
        "timestamp":[stamp(14,"14:30"),stamp(15,"14:30")],
        "meta":{"exchangeTimezoneName":"America/New_York","regularMarketTime":stamp(15,"21:00:01"),
                "regularMarketPrice":688.57,"regularMarketVolume":74816897,
                "regularMarketDayLow":688.45,"regularMarketDayHigh":701.88},
        "indicators":{"quote":[{"open":[691.,701.15],"high":[700.,701.8800049],
                                "low":[690.,688.4500122],"volume":[1,74816897],"close":[697.43,None]}],
                      "adjclose":[{"adjclose":[697.43,None]}]},
    }
    monkeypatch.setattr(recovery_prices,"chart",lambda *args:payload)
    return payload


def test_missing_daily_close_uses_matching_regular_close_only(incomplete_daily,tmp_path):
    end = date(2026,12,15)
    folder,gaps = recovery_prices.collect(["SPY"],end,tmp_path)
    assert not gaps
    result = recovery_prices.read_bars(folder,"SPY")
    assert result.Close.tolist() == [697.43,688.57]
    assert recovery_prices.distribution_adjusted_close(result).tolist() == pytest.approx([697.43,688.57])
    incomplete_daily["indicators"]["quote"][0]["close"][-1] = 689.
    incomplete_daily["indicators"]["adjclose"][0]["adjclose"][-1] = 689.
    assert recovery_prices.fetch_daily("SPY",end).Close.iloc[-1] == 689.


@pytest.mark.parametrize("day,utc_time,accepted", [
    ("2026-12-24", "17:59:59", False),
    ("2026-12-24", "18:00:00", True),
    ("2026-12-24", "18:04:59", True),
    ("2026-12-24", "18:05:00", False),
    ("2026-12-24", "21:00:00", False),
    ("2026-12-23", "18:00:00", False),
    ("2026-12-23", "21:00:00", True),
    ("2026-12-25", "21:00:00", False),
    ("2026-12-26", "21:00:00", False),
    ("2026-11-27", "18:00:01", True),
    ("2027-12-24", "18:00:01", False),
    ("2028-07-03", "17:00:01", True),  # summer time in New York
    ("2029-01-03", "21:00:01", False),
])
def test_spy_recovery_respects_exchange_close(incomplete_daily, tmp_path, day, utc_time, accepted):
    end = date.fromisoformat(day)
    data = incomplete_daily
    data["timestamp"][-1] = int(datetime.fromisoformat(day+"T14:30:00+00:00").timestamp())
    data["timestamp"][0] = data["timestamp"][-1] - 86400
    data["meta"]["regularMarketTime"] = int(datetime.fromisoformat(day+"T"+utc_time+"+00:00").timestamp())
    folder, gaps = recovery_prices.collect(["SPY"], end, tmp_path)
    if accepted:
        assert not gaps
        assert recovery_prices.read_bars(folder, "SPY").Close.iloc[-1] == pytest.approx(688.57)
    else:
        assert "No verified close" in gaps["SPY"]
        assert not (folder/"SPY.json").exists()


@pytest.mark.parametrize("high,open_price,close,accepted",[
    (34.619301,34.59,33.74,True),       # AA high rounded to 34.619 in quote metadata.
    (34.619301,34.59,33.67,True),       # Exact low represented as 33.669998 in binary32.
    (34.6197,34.59,33.74,False),        # Beyond the rounding interval.
    (34.619301,34.65,33.74,False),      # Contradictory open remains a gap.
    (34.619301,34.59,33.6699,False),    # Outside the range, even by less than $0.0005.
])
def test_quote_precision_preserves_daily_bounds(incomplete_daily,high,open_price,close,accepted):
    data = incomplete_daily
    data["meta"].update(regularMarketDayHigh=34.619,regularMarketDayLow=33.67,regularMarketPrice=close)
    quote = data["indicators"]["quote"][0]
    quote["open"][-1],quote["low"][-1],quote["high"][-1] = open_price,33.66999816894531,high
    result = recovery_prices.fetch_daily("AA",date(2026,12,15))
    assert bool(result.Close.iloc[-1] == close) == accepted


@pytest.mark.parametrize("problem",["early","late","yesterday","wrong day","volume","high","range",
                                    "missing","split","dividend","basis","partial","zone"])
def test_unverified_close_stays_missing_and_retryable(incomplete_daily,problem,tmp_path):
    data = incomplete_daily
    meta = data["meta"]
    if problem=="early": meta["regularMarketTime"] -= 2
    if problem=="late": meta["regularMarketTime"] += 300
    if problem=="yesterday": meta["regularMarketTime"] -= 86400
    if problem=="volume": meta["regularMarketVolume"] += 1
    if problem=="high": meta["regularMarketDayHigh"] = 702.
    if problem=="range": meta["regularMarketPrice"] = 668.
    if problem=="missing": del meta["regularMarketPrice"]
    if problem=="zone": meta["exchangeTimezoneName"] = "Europe/London"
    if problem=="basis": data["indicators"]["adjclose"][0]["adjclose"][0] = 680.
    if problem=="partial": data["indicators"]["adjclose"][0]["adjclose"][1] = 690.
    if problem in ("split","dividend"):
        data["events"] = {problem+"s":{"x":{"date":data["timestamp"][-1],"amount":2.}}}
    end = date(2026,12,16 if problem=="wrong day" else 15)
    folder,gaps = recovery_prices.collect(["SPY"],end,tmp_path)
    assert "No verified close" in gaps["SPY"]
    assert not (folder/"SPY.json").exists()


def test_multiyear_reference_separates_spikes_from_repeated_prices():
    index = pd.bdate_range("2020-01-01","2025-02-28")
    b = pd.DataFrame({"Close":50., "Adj Close":50.},index=index)
    peak = {"peak_day":"2025-02-10"}
    b.loc["2025-02":] = 100.
    for year in (2021,2024):
        b.loc[f"{year}-04":f"{year}-06"] = 100.
    result = historical_reference(b,index,peak)
    assert result["months"]==60 and result["near"]==6 and result["years_with_three"]==2
    assert historical_reference(b.drop(pd.Timestamp("2023-10-31")),index,peak) is None
    recent = historical_reference(b.loc["2024-07":],index,peak)
    assert recent["months"] == 7 and recent["years_with_three"] == 0
    e = dict(nvda(),latest_close=65., latest_reference=100., near_reference_sessions=20)
    spike = dict(e,ticker="SPIKE",near_reference_sessions=100,
                 long_history={"months":60,"near":10,"years_with_three":1})
    repeated = dict(e,long_history=result)
    assert watch.ranked([spike,repeated]) == [repeated,spike]


def test_short_flat_range_after_long_slide_is_deprioritized_even_at_new_low():
    prices = bars([80.]*1900+[60.]*252+[40.]*252+[25.]*252+[20.]*63+[12.]).Close
    peak = prices.index[-2]
    context = recovery_prices.recovery_context(prices,prices.index,peak,20.)
    assert context["declining"] and context["decade_percentile"] < 1
    slide = dict(nvda(),ticker="SLIDE",price_context=context,stable_reference=20.,latest_close=12.,
                 latest_reference=20.)
    typical = dict(slide,ticker="TYPICAL",price_context={},latest_close=16.)
    assert watch.history_priority(slide) < 0 and "downtrend" in watch.history_note(slide)
    assert watch.watchlist_batch([slide,typical],slide["day"])[0]["ticker"] == "TYPICAL"
    assert watch.ranked([slide,dict(typical,latest_close=12.)])[0]["ticker"] == "TYPICAL"
    shorter = recovery_prices.recovery_context(prices.iloc[-1000:],prices.index,peak,20.)
    assert shorter == {"declining":True}
    assert recovery_prices.recovery_context(prices.drop(prices.index[-120]),prices.index,peak,20.) == {}


def test_decade_low_and_elevated_baseline_are_distinct():
    prices = bars([20.]*2700+[25.]*63+[15.]).Close
    peak = prices.index[-2]
    context = recovery_prices.recovery_context(prices,prices.index,peak,25.)
    lead = dict(nvda(),price_context=context,stable_reference=25.)
    assert watch.history_priority(lead) > 0 and "10y bottom" in watch.history_note(lead)
    prices.iloc[:-820] = 10.
    lead["price_context"] = recovery_prices.recovery_context(prices,prices.index,peak,25.)
    assert "4–10 years ago" in watch.history_note(lead) and watch.history_priority(lead) == 0
    partial = recovery_prices.recovery_context(prices.drop(prices.index[-1500]),prices.index,peak,25.)
    assert "decade_percentile" not in partial and "elevated" not in partial
    assert recovery_prices.recovery_context(prices.iloc[:-1],prices.index,peak,25.) == {}


def test_financial_snapshot_requires_complete_usd_values():
    info=dict(financialCurrency="USD",totalDebt=2e9,totalCash=3e8,operatingCashflow=-1e8)
    assert "Debt $2,000.0M (lease split unknown), cash $300.0M" in watch.financial_snapshot(info)
    for bad in (dict(totalDebt=None),dict(financialCurrency="EUR"),dict(totalCash=float("nan"))):
        assert watch.financial_snapshot(info | bad) is None


def test_history_counts_only_complete_pre_drop_year():
    h=bars([80.]*212+[100.]*40+[100.]*10+[65.])
    event,=drop_events(h,h.index,h.index[-1])
    assert event["near_reference_sessions"]==40
    for frame in (h.drop(h.index[5]), h.iloc[1:]):
        event,=drop_events(frame,h.index,h.index[-1])
        assert event["near_reference_sessions"] is None


@pytest.mark.parametrize("closes,qualified", [
    ([80.]*63, True),
    ([40.]*100+[80.]*63, True),
    ([80.]*62, False),
    ([80.]*62+[100.], False),
    ([80.]*31+[float("nan")]+[80.]*31, False),
    ([87.]*12+[80.]*39+[73.]*12, False),
])
def test_stable_baseline_controls_alerts(closes,qualified):
    prices=bars(closes+[55.]*10).Close
    median=pre_drop_median(prices,prices.index,prices.index[-11])
    assert median == (80. if qualified else None)
    e=dict(nvda(),latest_close=55.,stable_reference=median)
    assert bool(watch.early_batch({"watch":{"event":e}}, "2026-11-23"))==qualified
    e["latest_close"]=65.
    assert not watch.early_batch({"watch":{"event":e}}, "2026-11-23")


def test_shortlist_prioritizes_repeated_prices_with_room_to_recover(tmp_path):
    base=dict(nvda(), latest_close=70., latest_reference=100., stable_reference=100., near_reference_sessions=50)
    held=dict(base,ticker="HOLD",hold="Needs financial review")
    spike=dict(base,ticker="SPIKE",near_reference_sessions=0)
    rebounded=dict(base,ticker="BOUNCE",latest_close=90.,near_reference_sessions=100)
    assert watch.ranked([held,spike,rebounded,base])==[base,spike,rebounded,held]
    mail=preview(tmp_path,"early",[base])
    assert "50/252" in mail and "+42.9%" in mail and "$98.00" in mail

def test_unchanged_alert_and_daily_cap():
    e=nvda()
    state={"watch":{e["key"]:e}}
    day="2026-11-23"
    assert watch.early_batch(state,day)==[e]
    state["early_seen"]=[e["key"]]
    assert not watch.early_batch(state,day)
    state["early_seen"]=[]
    state["audience"]={day:[str(i) for i in range(watch.DAILY_LIMIT)]}
    assert not watch.early_batch(state,day)


def test_moderate_drawdown_and_watchlist_safety():
    history=bars([100.]*20+[81.]*3)
    assert not drop_events(history,history.index,history.index[0])
    event,=drop_events(history,history.index,history.index[0],minimum_drop=.15)
    lead=dict(event,ticker="LEAD",latest_close=81.,latest_reference=100.,
              stable_reference=100.,latest_day=event["day"],cap=1e9)
    weak=dict(lead,ticker="WEAK",stable_reference=None)
    held=dict(lead,ticker="HOLD",hold="Financial exclusion")
    stale=dict(lead,ticker="STALE",latest_day="2025-01-01")
    recovered=dict(lead,ticker="RECOVERED",latest_close=98.)
    rows=watch.watchlist_batch([lead,weak,held,stale,recovered],event["day"])
    assert [row["ticker"] for row in rows]==["LEAD","WEAK"]
    assert rows[0]["watchlist_reason"]=="drop under 30%, less than 30% to pre-drop median"
    assert rows[1]["watchlist_reason"]=="drop under 30%, no stable pre-drop range"


def test_watchlist_prioritizes_remaining_gap_to_stable_median():
    session = "2026-12-11"
    base = dict(day=session, latest_day=session, latest_close=80., stable_reference=100.,
                latest_reference=105., drop=-25., cap=1e9)
    deeper_drop = dict(base, ticker="BOUNCE", drop=-29., latest_close=84.)
    more_room = dict(base, ticker="ROOM", drop=-20., latest_close=75.)
    goal = dict(base, ticker="GOAL", day="2026-12-10", latest_close=70.)
    spike = dict(base, ticker="SPIKE", stable_reference=None, latest_reference=160.)
    rows = watch.watchlist_batch([deeper_drop, more_room, goal, spike], session)
    assert [row["ticker"] for row in rows] == ["GOAL", "ROOM", "BOUNCE", "SPIKE"]


def test_bounce_uses_completed_sessions_only():
    h=bars([100.,90.,95.,98.])
    day=h.index[0]
    assert "No completed" in bounce_status(h,h.index[:1],day)
    assert "at the post-alert low" in bounce_status(h,h.index[:2],day)
    assert "unconfirmed" in bounce_status(h,h.index[:3],day)
    assert "two consecutive higher" in bounce_status(h,h.index,day)
    assert "incomplete" in bounce_status(h.drop(h.index[1]),h.index,day)


@pytest.mark.parametrize(("last_closes","signal"), [
    ([45.,40.,35.],"Testing historical support"),
    ([35.,36.,37.],"Bounce attempt near support"),
    ([47.,45.,43.],None),
    ([38.,35.,31.],None),
])
def test_support_requires_separate_confirmed_prior_lows(last_closes,signal):
    history=bars([50.]*297+last_closes).Close
    calendar=history.index
    history.iloc[[40,125]]=35.
    support=historical_support(history,calendar)
    if last_closes[-1]==31.:
        assert support is None
    else:
        assert support=={"level":35.,"signal":signal}
    assert historical_support(history,calendar,historical_through=str(calendar[100].date())) is None
    assert historical_support(history.drop(calendar[151]),calendar) is None
    history.iloc[40]=50.
    assert historical_support(history,calendar) is None


def test_vendor_debt_units_do_not_support_high_debt_claim():
    info={"sector":"Technology","industry":"Semiconductors","debtToEquity":14.31,"totalDebt":100}
    assert "Leverage unverified" in watch.research_hold(info)
    assert "High debt" in watch.research_hold(dict(info,totalStockholderEquity=7))

def test_first_republic_specialist_hold(tmp_path,monkeypatch):
    # First Republic's March 16 disclosure described $30B of deposits, no equity injection.
    # Historical symbol identity and bank classification suffice for the specialist route.
    hold=watch.research_hold({"industry":"Banks - Regional","sector":"Financial Services"})
    e=dict(nvda(),name="First Republic Bank",ticker="FRC",day="2023-03-17",key="FRC@2023-03-17",
           peak_day="2023-03-16",reference=34.27,close=23.03,drop=-32.8,hold=hold,peer="KRE",peer_move=-6.0)
    state={"watch":{e["key"]:e},"early_seen":[e["key"]]}
    monkeypatch.setattr(research,"evidence",lambda *a:pytest.fail("Bank must not receive ordinary corporate review"))
    monkeypatch.setattr(research,"refresh",lambda *a:None)
    row,=research.followup(state,NOW)
    assert row["status"]=="Research hold" and "Deposit funding" in row["brief"]
    assert "Current upside unverified" in preview(tmp_path,"followup",[row])
    state["reviewed"]={e["key"]:row["fingerprint"]}
    assert research.followup(state,NOW)==[]

class CrocsSEC:
    def get_json(self,url):
        if url==research.SEC_MAPPING:
            return {"fields":["cik","ticker"],"data":[[1334036,"CROX"]]},None
        records=[
            ("10-Q","0001334036-25-000085","2025-08-07T20:35:48Z","crox-20250630.htm","2025-06-30",""),
            ("8-K","0001334036-25-000083","2025-08-07T11:01:43Z","crox.htm","2025-08-07","2.02,9.01"),
            ("8-K","0001334036-25-000099","2025-08-11T20:00:00Z","later.htm","2025-08-11","1.03")]
        fields=("form","accessionNumber","acceptanceDateTime","primaryDocument","reportDate","items")
        b=dict(zip(fields,map(list,zip(*records))))
        b["filingDate"]=[d[:10] for d in b["acceptanceDateTime"]]
        return {"cik":1334036,"tickers":["CROX"],"filings":{"recent":b,"files":[]}},None

def test_crocs_guidance_and_acceptance_cutoff(monkeypatch):
    with pytest.raises(SourceUnavailable):
        research.filings_for("CROX",datetime(2025,8,7,20,tzinfo=timezone.utc),CrocsSEC())
    class Documents:
        def __init__(self,sec): pass
        def get(self,row,cik):
            url=row["url"]
            if "index.htm" in url:
                return '<table><tr><td>2</td><td>Exhibit</td><td><a href="release.htm">Release</a></td><td>EX-99.1</td></tr></table>',None
            if "release.htm" in url:
                return "<p>Management Q3 outlook: revenues down approximately 11% to 9% versus Q3 2024.</p>"*3,None
            return ('<div name="dei:TradingSymbol">CROX</div><div name="dei:EntityCentralIndexKey">1334036</div>'
                    '<div name="dei:DocumentPeriodEndDate">June 30, 2025</div>'+'<p>Reported second quarter growth 3.4%.</p>'*6),None
    monkeypatch.setattr(research,"DocumentClient",Documents)
    packet,docs=research.evidence("CROX",datetime(2025,8,8,20,tzinfo=timezone.utc),CrocsSEC())
    assert "11% to 9%" in packet and "3.4%" in packet and len(docs)==2
    assert all("later" not in url for _,url in docs)

def test_unmatched_newer_results_linked_without_clearing_hold(monkeypatch,tmp_path):
    class LaterResults(CrocsSEC):
        def get_json(self,url):
            payload,_=super().get_json(url)
            if "filings" in payload:
                block=payload["filings"]["recent"]
                block["items"][-1]="2.02,9.01"
                block["acceptanceDateTime"][-1]="2025-08-26T14:00:00Z"
                block["filingDate"][-1]="2025-08-26"
                block["items"][1]="9.01"
            return payload,None
    monkeypatch.setattr(research,"SecClient",LaterResults)
    monkeypatch.setattr(research,"refresh",lambda *a:None)
    monkeypatch.setattr(research,"model_call",lambda *a:pytest.fail("Unmatched SEC report"))
    event=dict(nvda(),ticker="CROX",key="CROX@2025-08-25")
    cutoff=datetime(2025,8,26,14,tzinfo=timezone.utc)
    state={"watch":{event["key"]:event},"early_seen":[event["key"]]}
    earlier,=research.followup(state,cutoff.replace(hour=13))
    assert not earlier["sources"]
    row,=research.followup(state,cutoff)
    assert row["status"]=="Research hold"
    assert row["newer_results"]
    def missing_exhibit(*args):
        raise SourceUnavailable("Missing exhibit")
    monkeypatch.setattr(research,"earnings_exhibit",missing_exhibit)
    repeat = research.release_context("CROX",cutoff,"2025-06-30",{},LaterResults())
    assert repeat["newer_results"]
    preview(tmp_path,"early",[])
    preview(tmp_path,"followup",[row])
    (tmp_path/"coverage.json").write_text('{"date":"2025-08-26"}')
    watch.compose_digest(tmp_path,cutoff)
    body=(tmp_path/"digest.html").read_text(encoding="utf-8")
    assert "0001334036-25-000099-index.htm" in body and "Research hold" in body


def test_missing_evidence_is_a_visible_hold(monkeypatch,tmp_path):
    e=nvda()
    def missing(*a): raise SourceUnavailable("Current reporting period unverified")
    monkeypatch.setattr(research,"evidence",missing)
    monkeypatch.setattr(research,"refresh",lambda *a:None)
    rows=research.followup({"watch":{e["key"]:e},"early_seen":[e["key"]]},NOW)
    assert "Current reporting period unverified" in preview(tmp_path,"followup",rows)


def test_watchlist_release_cutoff_cache_and_new_warning(monkeypatch):
    class Client:
        def __init__(self, sec): pass
        def get(self, row, cik):
            if row["url"].endswith("-index.htm"):
                return '<table><tr><td>1</td><td>Release</td><td><a href="q.htm">Results</a></td><td>EX-99.1</td></tr></table>', None
            return "<p>Delayed customer orders reduced quarterly sales significantly. Order volumes may improve next year.</p>" * 3, None
    calls = []
    def model(*args, **kwargs):
        calls.append(args[2])
        assert args[0] == research.MODEL and kwargs["fields"] == research.NOTE_FIELDS
        return json.dumps(dict(change="Delayed orders hurt sales.",
                               change_evidence="Delayed customer orders reduced quarterly sales significantly.",
                               watch="Check order volumes.",watch_evidence="Order volumes may improve next year."))
    monkeypatch.setattr(research,"DocumentClient", Client)
    monkeypatch.setattr(research,"model_call",model)
    monkeypatch.setattr(research,"Wallet",lambda:object())
    cache = {}
    def at(day):
        return research.release_context("CROX",research.utc(day),"2025-06-30",cache,CrocsSEC())
    assert at("2025-08-07T10:00:00Z") == {}
    note = at("2025-08-07T12:00:00Z")
    assert note == at("2025-08-10")
    assert note["source"][1].endswith("/q.htm") and note["watch"] == "Check order volumes."
    assert "warning" in at("2025-08-12") and "change" not in at("2025-08-12")
    assert calls == ["CROX"]
    cache["CROX"]["note"]["durability"] = {"outlook":"Structural risk","checks":{
        "partner_bypass":{"status":"risk","reason":"Partners now sell directly.",
                          "evidence":"We bought a new store."}}}
    assert at("2025-08-10")["durability"]["outlook"] == "Risk unverified"
    assert calls == ["CROX"]
    def truncated(*args, **kwargs):
        raise research.ReviewTruncated("AI review hit its length limit.")
    monkeypatch.setattr(research,"model_call",truncated)
    cache.clear()
    assert "length limit" in at("2025-08-10")["review_gap"]
    assert not cache


@pytest.mark.parametrize("change", ["Buy this business.", "Sales missed by 55%.", ""])
def test_release_claims_require_support(change):
    quote = "Sales missed expectations after customer delays."
    data = dict(change=change,change_evidence=quote,watch="",watch_evidence="")
    with pytest.raises(SourceUnavailable):
        research.checked_note(json.dumps(data),quote)
    with pytest.raises(SourceUnavailable):
        research.checked_note(json.dumps(dict(data,change="Sales missed expectations.")),"Unrelated text.")


def test_close_trend_needs_completed_history():
    close = pd.Series(range(300,48,-1),index=pd.bdate_range("2025-01-02",periods=252))
    result = recovery_prices.closing_trend(close,close.index)
    assert result["falling"] and "52-week closing low" in result["text"]
    close.iloc[-2:] = [55,57]
    result = recovery_prices.closing_trend(close,close.index)
    assert "Two higher closes" in result["text"] and result["falling"]
    assert recovery_prices.closing_trend(close.drop(close.index[-2]),close.index) == {}
    assert "52-week" not in recovery_prices.closing_trend(close.iloc[-70:],close.index)["text"]

def test_monthly_reservation_and_daily_issuers():
    ledger={"months":{"2026-11":research.LIMIT - 100_000},"days":{}}
    research.reserve(ledger,"2026-11","2026-11-23","ABC",100_000)
    with pytest.raises(SourceUnavailable): research.reserve(ledger,"2026-11","2026-11-23","ABC",1)
    for i in range(watch.DAILY_LIMIT): research.reserve(ledger,"2026-12","2026-12-01",str(i),50)
    with pytest.raises(SourceUnavailable): research.reserve(ledger,"2026-12","2026-12-01","EXTRA",50)
    research.reserve(ledger,"2026-12","2026-12-01","0",50)


@pytest.mark.parametrize("complete",[True,False])
def test_business_comparison_reaches_digest_or_research_hold(monkeypatch,tmp_path,complete):
    event=nvda()
    summary={"business_change":"Sales doubled.","issue_outlook":"Duration unknown.","risk":"New factories require debt.","checkpoint":"Watch factory deliveries."}
    if not complete:
        del summary["risk"]
    monkeypatch.setattr(research,"Wallet",lambda:object())
    monkeypatch.setattr(research,"evidence",lambda *args:("verified filing text",[]))
    monkeypatch.setattr(research,"model_call",lambda model,*args:json.dumps(summary) if model==research.REVIEW_MODEL else "draft")
    monkeypatch.setattr(research,"refresh",lambda *args:None)
    rows=research.followup({"watch":{event["key"]:event},"early_seen":[event["key"]]},NOW)
    preview(tmp_path,"early",[event])
    preview(tmp_path,"followup",rows)
    (tmp_path/"coverage.json").write_text('{"date":"2026-11-20"}')
    watch.compose_digest(tmp_path,NOW)
    body=(tmp_path/"digest.html").read_text(encoding="utf-8")
    if complete:
        assert all(value in body for key,value in summary.items() if key != "issue_outlook")
        assert summary["issue_outlook"] in (tmp_path/"research.html").read_text(encoding="utf-8")
    else:
        assert "Research hold" in body and "Sales doubled." not in body
