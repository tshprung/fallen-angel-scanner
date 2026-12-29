from collections import Counter
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
import json

import pytest
import requests

import recovery_external as web
from recovery_digest import assessment, story
from recovery_updates import sections
import recovery_followup as research
import recovery_watch as watch
from recovery_limits import DAILY_LIMIT, MONTHLY_LIMIT, WEB_LIMIT
from sec_filings import SourceUnavailable

TODAY = date(2026, 12, 21)
URLS = ["https://www.g2.com/products/fixture/reviews",
        "https://www.reuters.com/markets/fixture",
        "https://www.ftc.gov/news-events/fixture"]
LINES = ["customers | 2026-11-02 | mixed | Users praise speed but report billing delays. | ",
         "competition | 2026-11-20 | risk | Rival <X> launched a lower priced alternative. | ",
         "regulation | 2026-12-01 | risk | US FTC proposed new compliance requirements. | "]


def response():
    text = "\n".join(line+url for line, url in zip(LINES, URLS))
    return {"status": "completed", "usage": {"input_tokens": 2000, "output_tokens": 300},
            "output": [{"type": "web_search_call", "status": "completed",
                        "action": {"type": "search", "sources": [{"url": url} for url in URLS]}},
                       {"type": "message", "content": [{"type": "output_text", "text": text}]}]}


def test_only_dated_sources_with_matching_category_are_kept():
    data = response()
    findings = web.parse_findings(data, TODAY, None)
    assert list(findings) == ["customers", "competition", "regulation"]
    assert "competition" not in web.parse_findings(data, TODAY, "https://reuters.com")
    assert not web.parse_findings(data, date(2025, 1, 1), None)
    assert not web.parse_findings(data, date(2028, 1, 1), None)
    part = data["output"][-1]["content"][0]
    part["text"] = part["text"].replace(URLS[0], URLS[0]+"-fake").replace(URLS[2], URLS[1])
    assert list(web.parse_findings(data, TODAY, None)) == ["competition"]
    data["output"][0]["action"]["sources"] = []
    assert not web.parse_findings(data, TODAY, None)
    part["annotations"] = [{"type": "url_citation", "start_index": 60, "url": URLS[0]}]
    assert list(web.parse_findings(data, TODAY, None)) == ["customers"]
    data["output"].pop(0)
    assert not web.parse_findings(data, TODAY, None)


WINDOW = ["2026-11-12", "2026-11-30"]
NEWS = "https://www.benzinga.com/trading-ideas/movers/26/11/1234/fixture"
FACTOR = "Profit growth may take a year longer than expected."


def cited_answer(text, url=NEWS):
    data = response()
    data["output"][0]["action"]["sources"] = []
    part = data["output"][-1]["content"][0]
    part["text"] = text
    start = text.index("[source]")
    part["annotations"] = [dict(type="url_citation", start_index=start,
                                end_index=start+8, url=url)]
    return data


def test_native_citation_works_without_fifth_column_and_never_crosses_lines():
    data = cited_answer(f"drop | 2026-11-19 | mixed | Uncited explanation.\r\n"
                        f"**drop** | 2026-11-20 | mixed | {FACTOR} [source]\r\n"
                        "competition | 2026-11-20 | risk | No evidence on this line.")
    rejected = Counter()
    got = web.parse_findings(data, TODAY, None, window=WINDOW, rejected=rejected)
    assert list(got) == ["drop"]
    assert got["drop"]["url"] == NEWS and got["drop"]["finding"] == FACTOR
    assert rejected == {"unmatched_citation": 2}
    assert not web.parse_findings(data, TODAY, "https://benzinga.com", window=WINDOW)


def test_markdown_and_plain_links_require_exact_metadata_even_with_four_fields():
    data = response()
    part = data["output"][-1]["content"][0]
    for suffix in (f"[report]({URLS[1]})", URLS[1]):
        part["text"] = f"competition | 2026-11-20 | risk | A rival won the bid. {suffix}"
        assert web.parse_findings(data,TODAY,None)["competition"]["finding"] == "A rival won the bid."
        part["text"] = part["text"].replace(URLS[1], URLS[1]+"-unverified")
        assert not web.parse_findings(data,TODAY,None)


def test_citation_spanning_two_lines_is_not_assigned_to_either():
    data = cited_answer(f"drop | 2026-11-20 | mixed | {FACTOR} [source]\n"
                        "competition | 2026-11-20 | risk | A rival won the bid.")
    data["output"][-1]["content"][0]["annotations"][0]["end_index"] += 4
    assert not web.parse_findings(data, TODAY, None, window=WINDOW)


@pytest.mark.parametrize("published,window", [
    ("2026-11-11", WINDOW), ("2026-12-01", WINDOW), ("2026-11-20", None),
    ("2026-12-22", WINDOW), ("unknown", WINDOW),
])
def test_drop_requires_reporting_within_this_decline(published, window):
    data = cited_answer(f"drop | {published} | mixed | {FACTOR} | [source]")
    assert not web.parse_findings(data, TODAY, None, window=window)


@pytest.mark.parametrize("url", [
    "https://www.benzinga.com/pressreleases/26/11/1234/issuer",
    "https://www.investing.com/analysis/opinion-123",
    "https://www.investing.com/news/stock-market-news/earnings-call-transcript-123",
    "https://www.reuters.com/press-release/fixture",
    "https://www.benzinga.com.example.org/trading-ideas/movers/26/11/1234/fixture",
    "https://www.g2.com/products/fixture/reviews",
])
def test_drop_excludes_non_reporting_sources(url):
    data = cited_answer(f"drop | 2026-11-20 | mixed | {FACTOR} | [source]", url)
    assert not web.parse_findings(data, TODAY, None, window=WINDOW)


def test_new_report_explains_wait_once_and_is_not_reused_for_another_fall():
    data = cited_answer(f"drop | 2026-11-20 | mixed | {FACTOR} | [source]")
    def lookup(row, today):
        return web.parse_findings(data, today, None, window=web.drop_window(row,today))
    cache, history = {}, {}
    row = dict(ticker="ABC", peak_day=WINDOW[0], day=WINDOW[1], latest_day="2026-12-20")
    rows = {"ABC":row}
    sections(rows, {}, "2026-12-18", history)
    web.enrich(rows,cache,TODAY,lookup)
    assert cache["ABC"]["window"] == WINDOW
    result = "".join(sections(rows, {}, "2026-12-21", history)[0])
    assert "What changed" in result and "Possible reason" in result
    assert FACTOR in result and NEWS in result and "Now Wait" in result
    assert "Still waiting" in "".join(sections(rows, {}, "2026-12-22", history)[0])
    assert "Research hold" in story(dict(row,hold="Review debt."))
    assert assessment(dict(row,negative_cash_flow=True))[0] == "Skip"
    row["day"] = "2026-12-04"
    web.enrich(rows,cache,TODAY+timedelta(days=1),lookup)
    assert not row["outside"]["findings"] and FACTOR not in story(row)
    assert "drop" in cache["ABC"]["findings"]


def test_later_business_news_can_add_context_but_never_explain_an_earlier_decline():
    text = "New customer orders may lift sales next year."
    data = cited_answer(f"competition | 2026-12-10 | support | {text} | [source]",
                        "https://www.furnituretoday.com/retail/fixture/")
    info = web.parse_findings(data,TODAY,None,window=WINDOW)
    row = dict(ticker="ABC",outside={"findings":info},latest_close=60.,stable_reference=100.)
    assert text in story(row) and "Possible reason" not in story(row)
    assert assessment(row) == ("Wait","No clear reason for recovery yet")


@pytest.mark.parametrize("reply,reason", [
    ("NO_EVIDENCE","no_evidence"), ("","empty_answer"), ("private raw text","format"),
    ("competition | 2026-11-20 | risk | A rival won the bid. | https://example.com/a","unmatched_citation"),
])
def test_empty_search_diagnostics_expose_only_counters(monkeypatch, capsys, reply, reason):
    data = response()
    data["output"][-1]["content"][0]["text"] = reply
    monkeypatch.setattr(web,"Wallet",lambda:None)
    monkeypatch.setattr(web,"charged_request",lambda *a,**kw:data)
    assert not web.search({"ticker":"ABC"},TODAY)
    output = capsys.readouterr().out
    assert reason in output and "private raw" not in output and "https://" not in output


@pytest.mark.parametrize("site,article", [
    ("enr.com","/articles/1234-labor-shortage"),
    ("www.constructiondive.com","/news/project-delays/12345/"),
    ("www.massdevice.com","/hospital-purchases-accelerate/"),
    ("www.legalsportsreport.com","/285300/analysts-cut-betrivers-parent-targets-after-growth-slows/"),
    ("uk.investing.com","/news/stock-market-news/project-costs-delay-profits-93CH-4995530"),
    ("ca.investing.com","/news/stock-market-news/project-costs-delay-profits-123"),
])
def test_industry_reporting_still_requires_matching_metadata_and_topic(site, article):
    url = "https://" + site + article
    data = cited_answer("competition | 2026-11-20 | mixed | Consumer demand has slowed. [source]", url)
    assert web.parse_findings(data,TODAY,None)["competition"]["host"] == site
    assert not web.parse_findings(data,TODAY,"https://"+site)
    assert not web.accepted_host("regulation",url,None)
    data["output"][-1]["content"][0]["annotations"] = []
    assert not web.parse_findings(data,TODAY,None)


@pytest.mark.parametrize("url", [
    "https://uk.investing.com/news/stock-market-news/earnings-call-transcript-123",
    "https://ca.investing.com/news/press-releases/market-news-123",
    "https://www.enr.com/sponsored-content/corporate-pitch",
    "https://www.legalsportsreport.com/285300/free-bonus-picks/",
    "https://promo.legalsportsreport.com/285300/offer/",
    "https://www.constructiondive.com/press-release/project-win/12345/",
])
def test_trade_sources_do_not_admit_promotions_or_transcripts(url):
    assert not web.accepted_host("drop",url,None)
    assert not web.accepted_host("competition",url,None)


def test_fresh_search_failures_are_counted_per_stock_without_repeating_old_failures(monkeypatch, capsys):
    from recovery_updates import coverage_line
    tickers = {"AAA":"Engineering & Construction", "BBB":"Medical Devices",
               "CCC":"Engineering & Construction", "DDD":"Gambling"}
    rows = {t:dict(ticker=t,industry=industry) for t,industry in tickers.items()}
    calls = []
    def request(payload, ticker, *args, **kwargs):
        calls.append(ticker)
        site = {"AAA":"constructiondive.com", "BBB":"massdevice.com",
                "CCC":"enr.com", "DDD":"legalsportsreport.com"}[ticker]
        assert site in payload["tools"][0]["filters"]["allowed_domains"]
        assert site in web.research_focus(tickers[ticker]) and site in payload["input"]
        if ticker == "AAA":
            return cited_answer("drop | 2026-11-20 | mixed | A key project was delayed. [source]",
                                "https://www.investing.com/news/transcripts/private-path")
        if ticker == "BBB":
            return cited_answer("regulation | 2026-11-20 | risk | Sales approval delayed. [source]",
                                "https://www.medtechdive.com/news/private-path")
        data = response()
        data["output"][-1]["content"][0]["text"] = "NO_EVIDENCE"
        return data
    for row in rows.values():
        row.update(peak_day=WINDOW[0],day=WINDOW[1])
    monkeypatch.setattr(web,"Wallet",lambda:None)
    monkeypatch.setattr(web,"charged_request",request)
    cache = {}
    web.enrich(rows,cache,TODAY)
    output = capsys.readouterr().out
    assert "source_policy.drop.excluded_material" in output
    assert "source_policy.regulation.topic_mismatch" in output and "private-path" not in output
    assert "0 with usable sources" in coverage_line(rows)
    assert "2 had sources rejected, 2 found no evidence" in coverage_line(rows)
    web.enrich(rows,cache,TODAY + timedelta(days=1))
    assert "Fresh searches" not in coverage_line(rows)
    assert calls == list(tickers)


@pytest.mark.parametrize("url", [
    "https://agency.gov.example.org/doc", "https://evil.gov@other.com/a",
    "http://ftc.gov/a", "https://www.sec.gov/Archives/edgar/data/123/filing",
    "https://ftc.gov/", "https://www.reuters.com/agency.gov/a", "javascript:alert(1)",
])
def test_direct_regulator_links_only(url):
    assert not web.accepted_host("regulation", url, None)


def test_ten_issuers_rotating_cache_and_visible_citations(tmp_path):
    for stage in ("early", "followup"):
        (tmp_path/(stage+".json")).write_text('{"rows":[]}')
    (tmp_path/"coverage.json").write_text('{"date":"2026-12-18","requested":1567}')
    leads = [dict(ticker=f"T{i}", name=f"Firm {i}", latest_close=60., stable_reference=100.,
                  watchlist_reason="moderate fall") for i in range(13)]
    (tmp_path/"watchlist.json").write_text(json.dumps(leads))
    cache, calls, filings = {}, [], []

    def lookup(event, today):
        calls.append(event["ticker"])
        return web.parse_findings(response(), today, None)

    def run(day):
        return watch.compose_digest(tmp_path, datetime(2026,12,21,tzinfo=timezone.utc),
            release_lookup=lambda t,q: filings.append(t),
            external_lookup=lambda rows: web.enrich(rows,cache,day,lookup),
            usage_lookup=lambda: "Scanner budget sample.")[1]

    assert DAILY_LIMIT == watch.DAILY_LIMIT == research.DAILY_LIMIT == 10
    assert WEB_LIMIT == 4 and MONTHLY_LIMIT == 5_000_000
    order = run(TODAY)
    assert filings == [f"T{i}" for i in range(10)]
    assert order == filings[WEB_LIMIT:] + filings[:WEB_LIMIT]
    assert calls == filings[:4]
    msg = BytesParser(policy=policy.default).parsebytes((tmp_path/"digest.eml").read_bytes())
    for mime in ("plain", "html"):
        body = msg.get_body((mime,)).get_content()
        assert "Check external risk" in body and "Scanner budget sample" in body
        assert "4 fresh · 0 reused · 0 unfinished" in body
        assert all(url in body for url in URLS)
    assert "&lt;X&gt;" in (tmp_path/"digest.html").read_text(encoding="utf-8")
    assert len(json.loads((tmp_path/"digest.json").read_text(encoding="utf-8"))["rows"]) == 10
    run(TODAY + timedelta(days=1))
    assert calls == filings[:8]
    assert "4 fresh · 4 reused" in (tmp_path/"digest.html").read_text(encoding="utf-8")
    run(TODAY + timedelta(days=2))
    assert calls == filings[:10]
    assert cache["T0"]["checked"] == TODAY.isoformat()


def test_incomplete_web_calls_are_counted_separately_from_reused_results():
    from recovery_updates import coverage_line
    cache = {t:dict(checked="2026-12-20",findings={}) for t in ("OLD","OLDER")}
    rows = {t:dict(ticker=t) for t in ("OLD","OLDER","DONE","A","B","C","PENDING")}
    def lookup(row, today):
        if row["ticker"] != "DONE":
            raise SourceUnavailable("Model response incomplete")
        return web.parse_findings(response(), today, None)
    web.enrich(rows,cache,TODAY,lookup)
    line = coverage_line(rows)
    assert "1 fresh · 2 reused · 3 unfinished" in line
    assert "1 with usable sources" in line
    assert set(cache) == {"OLD","OLDER","DONE"}
    assert "run" not in cache["DONE"]


def test_expiry_holds_failures_and_no_clearance():
    cache = {"A": dict(checked="2026-12-14", findings={"customers": {}})}
    rows = {"H": dict(status="Research hold"), "B": dict(release_context={"warning":"Review"}),
            "A": dict(ticker="A"), "C": dict(ticker="C")}
    calls = []

    def fail(row, day):
        calls.append(row["ticker"])
        raise SourceUnavailable("Budget reached")

    web.enrich(rows, cache, TODAY, fail)
    assert set(calls) == {"A", "C"}
    assert "outside" not in rows["H"] and "outside" not in rows["B"]
    assert "budget limited" in web.outside_html(rows["A"])
    assert "findings" not in rows["A"]["outside"]
    assert "Research hold" in watch.brief_company(dict(ticker="X", status="Research hold",
        outside=dict(checked="2026-12-21", findings=web.parse_findings(response(),TODAY,None))))


class Wallet:
    def __init__(self):
        self.ledger = {"months": {}, "days": {}}

    def change(self, operation):
        operation(self.ledger)

    def read(self):
        return None, self.ledger


def test_search_reserves_reconciles_and_prevents_rebilling(monkeypatch):
    wallet = Wallet()
    calls = []
    monkeypatch.setattr(web, "Wallet", lambda: wallet)
    monkeypatch.setattr(research, "Wallet", lambda: wallet)
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    now = datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")

    class Stub:
        def raise_for_status(self): pass
        def json(self): return response()

    def post(url, **kwargs):
        calls.append(url)
        assert wallet.ledger["months"][month] == web.RESERVE
        payload = kwargs["json"]
        assert payload["max_tool_calls"] == 3 and payload["tool_choice"] == "required"
        assert payload["include"] == ["web_search_call.action.sources"]
        allowed = payload["tools"][0]["filters"]["allowed_domains"]
        assert 0 < len(allowed) <= 100 and "gov" not in allowed
        assert {"reuters.com","ftc.gov","g2.com","defensenews.com"} <= set(allowed)
        assert all(day in payload["input"] for day in WINDOW)
        assert "PRIVATE" not in str(payload)
        return Stub()

    monkeypatch.setattr(research.requests, "post", post)
    row = dict(ticker="TEST", name="Example", business_summary="PRIVATE",
               peak_day=WINDOW[0],day=WINDOW[1],latest_day="PRIVATE",issuer_website="PRIVATE")
    assert len(web.search(row, TODAY)) == 3
    assert wallet.ledger["months"][month] == 12850
    assert wallet.ledger["metered"][month]["web"] == 12850
    assert "$0.013 of $5.00" in research.usage_line(now)
    with pytest.raises(SourceUnavailable):
        web.search(row, TODAY)
    wallet.ledger["months"][month] = MONTHLY_LIMIT - web.RESERVE + 1
    with pytest.raises(SourceUnavailable):
        web.search(dict(ticker="OTHER"), TODAY)
    assert len(calls) == 1


def test_timeout_retains_reservation(monkeypatch):
    wallet = Wallet()
    monkeypatch.setattr(web, "Wallet", lambda: wallet)
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    def timeout(*args, **kwargs):
        raise requests.Timeout
    monkeypatch.setattr(research.requests, "post", timeout)
    with pytest.raises(requests.Timeout):
        web.search({"ticker":"TEST"}, TODAY)
    assert sum(wallet.ledger["months"].values()) == web.RESERVE
