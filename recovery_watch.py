"""Recovery-watch preview CLI. Writes email files locally; never connects to SMTP."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from html import escape
import json
import math
import os
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

from recovery_durability import review_lines
from recovery_business import BROAD_INDUSTRIES, optional, quarter_end
from ai_research import atomic_json
from fallen_angel_scanner import (debt_filter_applies, is_biotechnology_company, is_tradeable_equity,
                                 not_penny_delist_risk, passes_avg_dollar_liquidity,
                                 profitability_signals, should_exclude_for_leverage)
from recovery_prices import (NY, SECTOR_FUNDS, bounce_status, closing_trend, collect, distribution_adjusted_close,
                             drop_events, fetch_daily, historical_reference, historical_support,
                             pre_drop_median, read_bars, recovery_context)
from review_holds import load_review_holds
from tickers_config import get_min_market_cap_usd
from paper_sessions import next_paper_session

from recovery_limits import DAILY_LIMIT
from recovery_external import outside_html
from recovery_digest import story_priority, history_band, has_room
from recovery_updates import coverage_line, sections
WATCHLIST_DROP = .15

def latest_session(now):
    # Wait for the normal close even on early-close days. A missing feed bar never rolls the date back.
    local = now.astimezone(NY)
    day = local.date() if local.hour >= 16 else local.date()-timedelta(days=1)
    for _ in range(10):
        prior = pd.Timestamp(str(day-timedelta(days=1)), tz=NY) + pd.Timedelta(hours=12)
        check, _ = next_paper_session("SPY", prior, pd.Timestamp(now))
        if check == day:
            return day
        day -= timedelta(days=1)
    raise ValueError("US exchange calendar unavailable")

def peer_fund(info):
    if "semiconductor" in info.get("industry","").lower():
        return "SOXX"
    return SECTOR_FUNDS.get(info.get("sector"))

def research_hold(info, known=None):
    if known:
        return known["reason"]
    if not info.get("sector") or not info.get("industry"):
        return "Industry classification missing. Financial risk unverified."
    if not debt_filter_applies(info):
        return "Specialist review required. Deposit funding, credit losses or sector-specific financing need separate analysis."
    excluded, reason = should_exclude_for_leverage(info)
    if excluded:
        if reason.startswith("High debt") and not (info.get("totalStockholderEquity") or 0) > 0:
            return "Leverage unverified. Confirm debt and book equity from the same balance sheet."
        return reason
    if profitability_signals(info)[1]:
        return "Financial exclusion: negative margins, negative operating cash flow and declining revenue."
    return None

def eligible(info, symbol, bars, liquidity_floor):
    cap = info.get("marketCap")
    if not cap or not math.isfinite(cap) or not info.get("industry") or not info.get("exchange"):
        raise ValueError("Missing capitalization or listing evidence")
    return (info.get("symbol")==symbol and info.get("currency")=="USD" and info.get("quoteType")=="EQUITY"
            and is_tradeable_equity(info) and not is_biotechnology_company(info)
            and not_penny_delist_risk(dict(info,regularMarketPrice=float(bars.Close.iloc[-1])),symbol)
            and cap >= get_min_market_cap_usd(symbol) and passes_avg_dollar_liquidity(bars,liquidity_floor))

def fetch_profile(ticker):
    return yf.Ticker(ticker).get_info()

def financial_snapshot(info):
    """Unverified vendor indicators only. Missing data must never imply zero debt."""
    fields = ("totalDebt", "totalCash", "operatingCashflow")
    values = [info.get(field) for field in fields]
    if not all(type(v) in (float,int) and math.isfinite(v) for v in values):
        return None
    debt, cash, _ = values
    if info.get("financialCurrency") != "USD" or min(debt,cash) < 0:
        return None
    return f"Debt ${debt/1e6:,.1f}M (lease split unknown), cash ${cash/1e6:,.1f}M."


def operating_flags(info, ticker, as_of):
    flow = info.get("operatingCashflow")
    growth = info.get("revenueGrowth")
    if not (type(flow) in (float,int) and math.isfinite(flow) and flow < 0):
        return {}
    flags = {"negative_cash_flow": True}
    if (type(growth) in (float,int) and math.isfinite(growth) and growth < 0
            and optional(lambda: quarter_end(info,ticker,as_of))):
        flags["falling_sales"] = True
    return flags


def scan(directory, cache, state, now, profile=fetch_profile):
    from scanner_policy import get_min_avg_dollar_volume_usd_with_extension, _load_extension
    universe = json.loads(Path("scan_coverage.json").read_text())
    symbols = sorted({s for s in universe["requested_symbols"] if "." not in s})
    end = latest_session(now)
    folder, failures = collect(symbols+list(SECTOR_FUNDS.values())+["SOXX","SPY"],end,cache)
    if "SPY" in failures:
        raise ValueError(f"SPY benchmark unavailable for {end}: {failures['SPY']}")
    benchmark = read_bars(folder,"SPY")
    calendar = benchmark.index
    if (len(calendar)<284 or calendar[-1].date()!=end
        or not math.isfinite(benchmark.Close.iloc[-1]) or benchmark.Close.iloc[-1] <= 0):
        raise ValueError(f"Missing completed SPY close for {end} or benchmark lookback")
    previous = state.get("last_scan")
    if previous and date.fromisoformat(previous)>end:
        raise ValueError("Watch state is newer than this scan")
    # Recheck a month for source gaps, deferred alerts and new signals after downtime.
    start = min(pd.Timestamp(previous),calendar[-21]) if previous else calendar[-21]
    known = load_review_holds()
    positives = {}
    watchlist = {}
    for ticker in symbols:
        if ticker in failures:
            continue
        try:
            bars = read_bars(folder,ticker)
            if bars.empty or bars.index[-1]!=calendar[-1]:
                raise ValueError("Last close missing")
            if bars.reindex(calendar[-21:]).Close.isna().any():
                raise ValueError("Incomplete recent price history")
            events = drop_events(bars,calendar,start)
            if events:
                positives[ticker] = (events[-1],bars)
            else:
                events = drop_events(bars,calendar,calendar[-21],minimum_drop=WATCHLIST_DROP)
                if events:
                    event = events[-1]
                    adjusted = distribution_adjusted_close(bars)
                    peak = adjusted.get(pd.Timestamp(event["peak_day"]))
                    baseline = pre_drop_median(adjusted, calendar, event["peak_day"])
                    if peak and adjusted.iloc[-1] <= (baseline or peak) * (1-WATCHLIST_DROP):
                        event.update(ticker=ticker, latest_close=float(bars.Close.iloc[-1]),
                                     stable_reference=baseline, latest_reference=float(peak))
                        watchlist[ticker] = (event,bars)
        except (ValueError,KeyError,IndexError) as exc:
            failures[ticker] = str(exc)
    _load_extension()
    def enrich(item):
        ticker,(event,bars) = item
        try:
            info = profile(ticker)
            if not eligible(info,ticker,bars,get_min_avg_dollar_volume_usd_with_extension(ticker)):
                return ticker,None,None
            comparable = peer_fund(info)
            peer_move = None
            if comparable and comparable not in failures:
                peer = distribution_adjusted_close(read_bars(folder,comparable))
                first,last = pd.Timestamp(event["peak_day"]),pd.Timestamp(event["day"])
                if first in peer and last in peer:
                    peer_move=round(100*(peer[last]/peer[first]-1),1)
                    if not math.isfinite(peer_move):
                        peer_move=None
            key=ticker+"@"+event["day"]
            first_trade = info.get("firstTradeDateEpochUtc")
            if isinstance(first_trade, (int, float)) and 0 < first_trade <= now.timestamp():
                event["first_trade_year"] = datetime.fromtimestamp(first_trade, NY).year
            event.update(ticker=ticker, name=info.get("shortName") or ticker, key=key, cap=info["marketCap"],
                         issuer_website=info.get("website"),
                         sector=info["sector"], peer=comparable, peer_move=peer_move, hold=research_hold(info,known.get(ticker)),
                         latest_close=float(bars.Close.iloc[-1]), latest_day=end.isoformat(),
                         financial_snapshot=financial_snapshot(info), profile_day=end.isoformat())
            event.update(operating_flags(info, ticker, now.astimezone(NY).date()))
            event["closing_trend"] = closing_trend(distribution_adjusted_close(bars), calendar)
            if info.get("industryKey") not in BROAD_INDUSTRIES:
                event["industry"] = info.get("industry")
            return ticker,event,None
        except Exception as exc:
            return ticker,None,type(exc).__name__+": "+str(exc)[:140]
    watch=state.setdefault("watch",{})
    fallback = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for ticker,event,error in pool.map(enrich,positives.items()):
            if error: failures[ticker]=error
            if event:
                cached = watch.get(event["key"], {})
                if cached.get("peak_day") == event["peak_day"]:
                    event["long_history"] = cached.get("long_history")
                watch[event["key"]]=event
    # Refresh previously alerted prices while waiting for a filing; retire old episodes.
    for key,event in list(watch.items()):
        ticker=event["ticker"]
        event.pop("price_context", None)
        event.pop("comparison_session", None)
        event.pop("comparison_close", None)
        event.pop("closing_trend", None)
        if event.get("profile_day") != end.isoformat():
            event.pop("financial_snapshot", None)
            event.pop("negative_cash_flow", None)
            event.pop("falling_sales", None)
        if ticker in known:
            event["hold"] = known[ticker]["reason"]
        event["stable_reference"] = None
        event["baseline_to_peak"] = None
        if (end-date.fromisoformat(event["day"])).days>45:
            del watch[key]
        elif ticker in failures or ticker not in symbols:
            event["latest_close"]=None
            event["chart"]="Current closing history unavailable."
        elif ticker in symbols:
            bars=read_bars(folder,ticker)
            if bars.index[-1]==calendar[-1]:
                adjusted = distribution_adjusted_close(bars)
                event["closing_trend"] = closing_trend(adjusted, calendar)
                reference = adjusted.get(pd.Timestamp(event["peak_day"]))
                baseline = pre_drop_median(adjusted, calendar, event["peak_day"])
                event.update(latest_close=float(bars.Close.iloc[-1]),latest_day=end.isoformat(),
                             stable_reference=baseline, baseline_to_peak=baseline/reference if baseline else None,
                             latest_reference=float(reference) if pd.notna(reference) and reference > 0 else None,
                             chart=bounce_status(bars,calendar,event["day"]))
    # Include near misses as well as full alerts, without fetching a decade for the universe.
    candidates = [e for e in watch.values() if meets_recovery_goal(e)
                  or (not e.get("hold") and e.get("latest_close") and e.get("latest_reference")
                      and e["latest_close"] <= (e.get("stable_reference") or e["latest_reference"])*(1-WATCHLIST_DROP))]
    # Establish long-term context before limiting profile lookups to 24.
    candidates.extend(e for ticker,(e,_) in watchlist.items() if ticker not in known)
    tracked = json.loads(Path("recovery_support_watch.json").read_text(encoding="utf-8"))
    support = {}
    if candidates or tracked:
        def history(ticker):
            try:
                return fetch_daily(ticker, end, lookback_days=3700)
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
                return None
        benchmark = history("SPY")
        if benchmark is not None and not benchmark.empty and benchmark.index[-1] == calendar[-1]:
            tickers = sorted({e["ticker"] for e in candidates} | set(tracked))
            with ThreadPoolExecutor(max_workers=3) as pool:
                histories = dict(zip(tickers, pool.map(history, tickers)))
            for e in candidates:
                bars = histories[e["ticker"]]
                if bars is not None and not bars.empty:
                    try:
                        if bars.index[-1] != calendar[-1] or not math.isclose(
                                bars.Close.iloc[-1], e["latest_close"], rel_tol=1e-5):
                            continue
                        adjusted = distribution_adjusted_close(bars)
                        last = state.get("digest_history", {}).get(e["ticker"], {}).get("session")
                        if last and last < end.isoformat():
                            anchor = adjusted.get(pd.Timestamp(last))
                            if anchor and math.isfinite(anchor) and anchor > 0:
                                e.update(comparison_session=last, comparison_close=float(anchor))
                        e["price_context"] = recovery_context(adjusted,
                                                              benchmark.index, e["peak_day"], e.get("stable_reference"))
                        e["long_history"] = historical_reference(bars, benchmark.index, e)
                    except (ValueError, KeyError, IndexError):
                        e["long_history"] = None
            for ticker in tracked:
                bars = histories[ticker]
                if ticker in failures or ticker in known or bars is None or bars.empty:
                    continue
                try:
                    if bars.index[-1]!=calendar[-1]:
                        continue
                    chart = historical_support(distribution_adjusted_close(bars), benchmark.index, tracked[ticker])
                    if not chart:
                        continue
                    if chart["signal"]:
                        info = profile(ticker)
                        liquidity = get_min_avg_dollar_volume_usd_with_extension(ticker)
                        if not eligible(info,ticker,bars,liquidity) or research_hold(info):
                            continue
                    support[ticker] = dict(chart,price=float(bars.Close.iloc[-1]))
                except (requests.RequestException, ValueError, TypeError, KeyError, IndexError) as exc:
                    failures[ticker] = str(exc)[:180]
    ineligible = set()
    options = sorted(((t,item) for t,item in watchlist.items() if t not in known and t not in failures),
                     key=lambda item: watchlist_priority(item[1][0]), reverse=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for ticker,event,error in pool.map(enrich,options[:24]):
            if error:
                failures[ticker]=error
            if event is None:
                ineligible.add(ticker)
                support.pop(ticker, None)
            else:
                fallback.append(event)
    # Do not let an old episode bypass a fresh exclusion or failed profile check.
    current_holds = {e["ticker"]:e["hold"] for e in fallback if e.get("hold")}
    for event in watch.values():
        if event["ticker"] in failures or event["ticker"] in ineligible:
            event["latest_close"] = None
        if event["ticker"] in current_holds:
            event["hold"] = current_holds[event["ticker"]]
            support.pop(event["ticker"], None)
    state["last_scan"]=end.isoformat()
    coverage=dict(date=end.isoformat(), universe_date=universe["started_at"][:10], requested=len(symbols),
                  gaps={s:e for s,e in failures.items() if s in symbols}, raw_crossings=len(positives))
    atomic_json(directory/"coverage.json",coverage)
    atomic_json(directory/"watchlist.json",watchlist_batch([*watch.values(), *fallback],end.isoformat()))
    atomic_json(directory/"support.json",support)
    return coverage

def ranked(events):
    # Rank across issuers only after choosing the newest episode per ticker.
    # Otherwise an old low can suppress a more recent hold or recovery.
    latest = {}
    for event in events:
        ticker = event["ticker"]
        if ticker not in latest or event["day"] > latest[ticker]["day"]:
            latest[ticker] = event
    def priority(e):
        meets_goal = meets_recovery_goal(e)
        sessions = e.get("near_reference_sessions")
        history = e.get("long_history") or {}
        repeated = history.get("years_with_three", 0) >= 2
        return (not e.get("hold"), meets_goal, history_priority(e), history_band(e),
                bool((e.get("closing_trend") or {}).get("two_higher")), e["day"], repeated, history.get("years_with_three", 0),
                sessions if sessions is not None else -1,
                e["cap"], e["ticker"])
    return sorted(latest.values(), key=priority, reverse=True)

def available_today(state, ticker, day):
    audience=state.get("audience",{}).get(day,[])
    return ticker in audience or len(audience)<DAILY_LIMIT

def record_audience(state, rows, day):
    audience=state.setdefault("audience",{}).setdefault(day,[])
    audience.extend(e["ticker"] for e in rows if e["ticker"] not in audience)

def early_batch(state, day):
    seen=set(state.get("early_seen",[]))
    audience=set(state.get("audience",{}).get(day,[]))
    rows=[]
    for event in ranked(state["watch"].values()):
        if event["day"] <= state.get("preview_through", ""):
            continue
        if event["key"] in seen or not meets_recovery_goal(event):
            continue
        if event["ticker"] not in audience and len(audience)>=DAILY_LIMIT:
            continue
        rows.append(event)
        audience.add(event["ticker"])
    return rows[:DAILY_LIMIT]


def meets_recovery_goal(event):
    baseline, close = event.get("stable_reference"), event.get("latest_close")
    return has_room(close, baseline)


def history_priority(event):
    context = event.get("price_context") or {}
    # Keep these leads available for review without rewarding a low that
    # coincides with both contracting sales and negative operating cash flow.
    if context.get("declining") or context.get("eroding") or (event.get("negative_cash_flow") and event.get("falling_sales")):
        return -1
    if (event.get("stable_reference") and not context.get("elevated")
            and context.get("decade_percentile", 100) <= 15):
        return 1
    return 0


def watchlist_priority(event):
    """Prefer stable ranges near decade lows before the remaining median gap."""
    median = event.get("stable_reference")
    gap = median / event["latest_close"] - 1 if median else 0
    priority = history_priority(event)
    return (priority >= 0, bool(median), history_band(event), priority, meets_recovery_goal(event),
            bool((event.get("closing_trend") or {}).get("two_higher")), gap, event["day"],
            -event["drop"], event.get("cap", 0), event["ticker"])


def watchlist_batch(events, session):
    latest = {}
    for event in sorted(events,key=lambda event:event["day"],reverse=True):
        latest.setdefault(event["ticker"],event)
    rows = []
    for event in latest.values():
        close = event.get("latest_close")
        baseline = event.get("stable_reference")
        peak = event.get("latest_reference")
        reference = baseline or peak
        if (event.get("hold") or event.get("latest_day") != session or not close or not reference
            or close > reference * (1-WATCHLIST_DROP)):
            continue
        reasons = []
        if event["drop"] > -30:
            reasons.append("drop under 30%")
        if not baseline:
            reasons.append("no stable pre-drop range")
        elif not meets_recovery_goal(event):
            reasons.append("less than 30% to pre-drop median")
        if not reasons:
            reasons.append("previously flagged recovery setup")
        rows.append(dict(event, watchlist_reason=", ".join(reasons)))
    return sorted(rows, key=watchlist_priority, reverse=True)

def money(v):
    return f"${v:,.2f}"

def compose(directory, kind, rows, coverage, now):
    subject=f"Recovery watch | {len(rows)} " + ("price alerts" if kind=="early" else "research updates")
    parts=[f"<h1>{escape(subject)}</h1>",
           f"<p>{coverage['date']} US close · {coverage['requested']} symbols · {len(coverage['gaps'])} data gaps. "
           "Upside assumes a return to the pre-drop median. Cause of the drops unverified.</p>"]
    for e in rows:
        early = kind == "early"
        status = e.get("status") or ("Research hold" if e.get("hold") else "Research pending")
        parts.append(f"<h2>{escape(e['ticker'])} · {escape(e['name'])}</h2><p><b>{escape(status)}</b></p>")
        quote = e.get("quote")
        if early and e.get("latest_close") and e.get("stable_reference"):
            quote = {"price": e["latest_close"], "stable_reference": e["stable_reference"], "at": e["latest_day"]+" close"}
        if quote and quote.get("stable_reference"):
            price, reference = quote["price"], quote["stable_reference"]
            gain = 100*(reference/price-1)
            parts.append(f"<p>{money(price)} ({escape(quote['at'])}) → pre-drop median {money(reference)} "
                         f"(<b>{gain:+.1f}%</b>). +30% requires {money(price*1.3)}, +40% {money(price*1.4)}.</p>")
        else:
            parts.append("<p>Current upside unverified.</p>")
        sessions = e.get("near_reference_sessions")
        history = (f"{sessions}/252 earlier closes within 10% of the pre-drop peak."
                   if sessions is not None else "Prior-year trading history incomplete or unverified.")
        peer = (f" vs {escape(e['peer'])} {e['peer_move']:+.1f}%" if e.get("peer_move") is not None else "")
        if e.get("first_trade_year"):
            history += f" US trading history since {e['first_trade_year']}."
        parts.append(f"<p>{e['drop']:.1f}% from {escape(e['peak_day'])} to {escape(e['day'])}{peer}. {history}</p>")
        parts.append(f"<p>{escape(e.get('chart','Closing pattern unverified.'))}</p>")
        brief = e.get("hold") if early else e.get("brief")
        if brief:
            parts.append(f"<p>{escape(brief).replace(chr(10),'<br>')}</p>")
        sources = [f'<a href="{escape(url,quote=True)}">{escape(label)}</a>' for label,url in e.get("sources",[])]
        if sources:
            parts.append("<p>"+" · ".join(sources)+"</p>")
    write_report(directory,kind,subject,parts,rows,now)


def history_note(event):
    context = event.get("price_context") or {}
    if context.get("declining"):
        return " Multi-year downtrend."
    if context.get("elevated"):
        return " Range ≥50% above 4–10 years ago."
    if context.get("decade_percentile", 100) <= 15:
        return f" 10y bottom {max(1,math.ceil(context['decade_percentile']))}%."
    return ""


def brief_company(event, technical=None):
    """Three short bullets. Neither a low price nor a release note clears a hold."""
    context = event.get("business_context") or {}
    note = event.get("release_context") or {}
    summary = event.get("business_summary") or {}
    quote = event.get("quote") or {}
    price = quote.get("price") or event.get("latest_close")
    reference = quote.get("stable_reference") if quote else event.get("stable_reference")
    chart = event.get("closing_trend") or {}
    held = event.get("hold") or event.get("status") == "Research hold"
    limited = event.get("watchlist_reason") or event.get("support_alert")
    review = event.get("durability") or note.get("durability")
    external_risk = any(v.get("signal") == "risk" for v in (event.get("outside") or {}).get("findings", {}).values())
    if held or note.get("warning"):
        review = None
        verdict = "🔴 Research hold"
    elif review and review["outlook"] == "Structural risk":
        verdict = "🔴 Structural risk"
    elif event.get("negative_cash_flow") or (event.get("price_context") or {}).get("declining"):
        verdict = "🔴 Elevated risk"
    elif external_risk:
        verdict = "🔴 Check external risk"
    elif review and review["outlook"] == "Risk unverified":
        verdict = "🟡 Risk unverified"
    elif price and reference and not has_room(price, reference):
        verdict = "🟡 Below 30% at old median"
    elif chart.get("falling"):
        verdict = "🔴 Wait for a turn"
    elif not reference:
        verdict = "🟡 No stable range" if limited else "🟡 Range unverified"
    else:
        verdict = "🟡 Recovery unconfirmed"

    ticker = event["ticker"]
    name = event.get("name")
    heading = f"{name} ({ticker})" if name and name != ticker else ticker
    pricing = ""
    if event.get("industry"):
        pricing = event["industry"] + " · "
    if price:
        pricing += money(price)
        if quote and price != event.get("latest_close"):
            pricing += " (updated quote)"
        elif "quote" in event and not quote:
            pricing += " (close)"
        pricing += f" · {100*(reference/price-1):+.1f}% to median" if reference else " upside unknown"
    lines = []
    if held:
        lines.append(event.get("brief") or event.get("hold") or "Review required.")
    elif note.get("warning"):
        lines.append(note["warning"])
    elif summary:
        lines.append(summary["business_change"] if review else summary["business_change"] + " " + summary["issue_outlook"])
    elif note.get("change"):
        lines.append(note["change"])
    elif not limited:
        lines.append(event.get("status") or "Research pending.")
    else:
        lines.append(context.get("readout") or context.get("trend") or "Business outlook unverified.")

    financial = []
    if context.get("sales"):
        financial.append(context["sales"] + ".")
    trend = context.get("trend") or ""
    if trend and trend != lines[0] and trend != "Duration unclear." and not held:
        financial.append(trend.removesuffix(" Duration unclear.").removesuffix(" Recovery unconfirmed."))
    funding = context.get("financing") or event.get("financial_snapshot")
    if note.get("debt_update") or event.get("newer_results"):
        financial.append("Recheck debt after newer filing.")
    elif funding and not funding.startswith("Vendor data ($M)"):
        financial.append(funding)
    elif "business_context" in event:
        financial.append("Debt breakdown unavailable.")
    if event.get("negative_cash_flow"):
        financial.append("Falling sales and negative trailing operating cash flow." if event.get("falling_sales")
                         else "Negative trailing operating cash flow.")
    if summary and not held:
        financial.append("Risk — " + summary["risk"])
    if financial:
        date_label = context.get("quarter")
        lines.append((date_label + " · " if date_label else "") + " ".join(financial))

    signals = []
    if event.get("support_alert"):
        signals.append(f"{technical['signal']} around {money(technical['level'])}, close {money(technical['price'])}.")
    else:
        if event.get("drop") is not None:
            day = " " + event["day"][5:] if event.get("day") else ""
            duration = event.get("drop_sessions")
            span = f" over {duration} trading session{'s' if duration != 1 else ''}" if duration else ""
            signals.append(f"Alert{day} {event['drop']:.1f}%{span}.")
        if technical:
            signals.append(f"{technical['signal'] or 'Historical support'} near {money(technical['level'])}.")
        if chart.get("text"):
            signals.append(chart["text"])
        history = history_note(event)
        if history:
            signals.append(history.strip())
        ratio = (event.get("long_history") or {}).get("older_median_to_peak")
        peak = quote.get("reference") if quote else event.get("latest_reference")
        if ratio and peak and reference and price and not limited:
            signals.append(f"3y median {money(ratio*peak)} ({100*(ratio*peak/price-1):+.1f}%).")
    if not held and not note.get("warning"):
        checkpoint = summary.get("checkpoint") or note.get("watch") or context.get("watch")
        if checkpoint:
            signals.append(checkpoint if checkpoint.startswith(("Check ", "Watch ")) else "Watch — " + checkpoint)
    if signals:
        lines.append(" ".join(signals))

    sources = [note.get("source"), note.get("notice")] if limited else event.get("sources",[])[:2]
    durability_html = ""
    if review:
        sources = list(sources)
        for finding in review["checks"].values():
            pair = finding.get("source")
            if pair and not any(existing and existing[1] == pair[1] for existing in sources):
                sources.append(pair)
        # A time-limited issue may coexist with a longer-term competitive threat.
        setback = review["checks"]["setback"]
        detail = review_lines(review)
        if setback.get("reason"):
            label = "Possible short-term setback" if setback["status"] == "temporary" else "Persistent setback"
            detail.insert(0, label + " — " + setback["reason"])
        heading_text = "Issuer evidence · " + review["outlook"] + "."
        if external_risk and review["outlook"] == "Possibly temporary":
            heading_text = "External risk challenges the temporary setback explanation."
        durability_html = ("<p><b>" + escape(heading_text) + "</b><br>"
                           + "<br>".join(escape(line) for line in detail) + "</p>")
    elif not held and not note.get("warning"):
        durability_html = "<p>Business durability unverified.</p>"
    links = [f'<a href="{escape(pair[1],quote=True)}">{escape(pair[0])}</a>' for pair in sources
             if pair and pair[1].startswith("https://www.sec.gov/Archives/edgar/data/")]
    if limited:
        links.insert(0, "AI release excerpt only." if note.get("change") or review else "Filings unreviewed.")
    elif summary:
        links.insert(0, "AI review · case unverified.")
    icon, assessment = verdict.split(" ", 1)
    title = f"<p><b>{icon} {escape(heading)} — {assessment}</b>"
    title += ("<br>" + escape(pricing) if pricing else "") + "</p>"
    bullets = "".join("<li>"+escape(line)+"</li>" for line in lines)
    footer = "<small>" + " · ".join(links) + "</small>" if links else ""
    return title + '<ul style="padding-left:22px;margin:4px 0">' + bullets + "</ul>" + durability_html + footer + outside_html(event)


def compose_digest(directory, now, last_shown=None, business_lookup=None, release_lookup=None, external_lookup=None,
                   usage_lookup=None, history=None):
    companies = {}
    for stage in ("early", "followup"):
        report = json.loads((directory / (stage + ".json")).read_text(encoding="utf-8"))
        for event in report["rows"]:
            companies[event["ticker"]] = event
    coverage = json.loads((directory / "coverage.json").read_text(encoding="utf-8"))
    session = coverage["date"]
    # A follow-up quote can arrive after a rally has already used up the upside.
    reviewed_tickers = set(companies)
    for ticker, event in list(companies.items()):
        quote = event.get("quote") or {}
        if quote.get("stable_reference") and not has_room(quote.get("price"), quote["stable_reference"]):
            del companies[ticker]
    companies = dict(list(companies.items())[:DAILY_LIMIT])
    support_path = directory / "support.json"
    support = json.loads(support_path.read_text(encoding="utf-8")) if support_path.exists() else {}
    alerts = {}
    for ticker, technical in support.items():
        if technical["signal"]:
            alerts[ticker] = companies.pop(ticker,{"ticker":ticker,"support_alert":True})
    companies = dict(list((alerts | companies).items())[:DAILY_LIMIT])
    watchlist_path = directory / "watchlist.json"
    if watchlist_path.exists():
        leads = json.loads(watchlist_path.read_text(encoding="utf-8"))
        last_shown = last_shown or {}
        def rotation(event):
            priority = history_priority(event)
            return (priority < 0, -history_band(event), -priority, last_shown.get(event["ticker"],""))
        for lead in sorted(leads,key=rotation):
            if len(companies) == DAILY_LIMIT:
                break
            if lead["ticker"] not in reviewed_tickers:
                companies.setdefault(lead["ticker"], lead)
    count = len(companies)
    parts = [f"<p>{session} US close · {coverage.get('requested',0)} stocks tracked · "
             f"{len(coverage.get('gaps',{}))} data gaps.</p>"]
    if not count:
        parts.append("<p>No recovery setups or watchlist leads found.</p>")
    if business_lookup and companies:
        parts.append("<p>Your pattern · about three stable months, then a fall of 30% or more, "
                     "with 30%+ back to the old price. Dates refer to business events. "
                     "Returns and causes of price moves are unconfirmed.</p>")
        for ticker, event in companies.items():
            event["business_context"] = optional(lambda: business_lookup(ticker, now.astimezone(NY).date())) or {}
    for ticker, event in companies.items():
        event["review_date"] = now.astimezone(NY).date().isoformat()
        limited = (event.get("watchlist_reason") or event.get("support_alert")) and not event.get("status")
        # A newer results release can explain a warning, but cannot lift the hold.
        newer = event.get("status") == "Research hold" and event.get("newer_results")
        if release_lookup and (limited or newer) and not (event.get("hold") or event.get("business_summary")):
            quarter = (event.get("business_context") or {}).get("quarter")
            event["release_context"] = optional(lambda: release_lookup(ticker, quarter)) or {}
            if event["release_context"].get("newer_results"):
                event.update(status="Research hold", newer_results=True,
                             brief="The company released new results since its last full report.")
    def reorder(rows):
        return dict(sorted(rows.items(), key=lambda pair: story_priority(pair[1]), reverse=True))
    companies = reorder(companies)
    if external_lookup and companies:
        external_lookup(companies)
        companies = reorder(companies)
    details = list(parts)
    digest, visible = sections(companies, support, session, history if history is not None else {})
    subject = f"Recovery watch | {visible} {'company' if visible == 1 else 'companies'} | {session}"
    parts.extend(digest)
    for ticker, event in companies.items():
        details.append(brief_company(event, support.get(ticker)))
    if external_lookup and companies:
        parts.append("<p><small>" + coverage_line(companies) + " AI summaries can be wrong.</small></p>")
    if usage_lookup:
        usage = optional(usage_lookup) or "Scanner budget unavailable."
        parts.append("<p><small>" + escape(usage) + "</small></p>")
    run_id = os.getenv("GITHUB_RUN_ID", "")
    if run_id.isdigit():
        parts.append(f'<p><a href="https://github.com/tshprung/fallen-angel-scanner/actions/runs/{run_id}">Full research and sources</a></p>')
    (directory/"research.html").write_text("<!doctype html><meta charset='utf-8'>" + "".join(details),encoding="utf-8")
    write_report(directory, "digest", subject, parts, list(companies.values()), now)
    return session, list(companies)


def write_report(directory, kind, subject, parts, rows, now):
    body="<!doctype html><html lang='en'><meta charset='utf-8'><body style='font:16px/1.5 Arial,sans-serif;max-width:720px;margin:24px auto'>"+ "".join(parts)+"</body></html>"
    msg=EmailMessage(policy=SMTP)
    msg["Subject"]=subject
    from lxml import html
    plain = body.replace("<br>","\n").replace("</p>","</p>\n").replace("</h2>","</h2>\n")
    plain = plain.replace("<li>","<li>• ").replace("</li>","</li>\n").replace("</small>","</small>\n\n")
    plain_tree = html.fromstring(plain)
    for anchor in plain_tree.xpath("//a[@href]"):
        anchor.tail = " (" + anchor.get("href") + ")" + (anchor.tail or "")
    msg.set_content(plain_tree.text_content())
    msg.add_alternative(body,subtype="html")
    (directory/(kind+".eml")).write_bytes(msg.as_bytes())
    (directory/(kind+".html")).write_text(body,encoding="utf-8")
    atomic_json(directory/(kind+".json"), {"generated_at":now.isoformat(),"rows":rows})

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=["early","followup"])
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--cache",type=Path,default=Path("data/watch-prices"))
    parser.add_argument("--repeat-preview",action="store_true",help="Re-render today's early alerts for preview inspection")
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    args.out.mkdir(parents=True,exist_ok=True)
    state=json.loads(args.state.read_text()) if args.state.exists() else {}
    if args.stage=="early":
        coverage=scan(args.out,args.cache,state,now)
        day=now.astimezone(NY).date().isoformat()
        rows=early_batch(state,day)
        if args.repeat_preview and state.get("audience",{}).get(day):
            audience=set(state["audience"][day])
            repeat=[e for e in ranked(state["watch"].values()) if e["ticker"] in audience
                    and e["key"] in state.get("early_seen",[]) and meets_recovery_goal(e)]
            by_ticker={e["ticker"]:e for e in reversed(ranked(rows+repeat))}
            rows=ranked(by_ticker.values())[:DAILY_LIMIT]
        compose(args.out,"early",rows,coverage,now)
        state["early_seen"]=list(dict.fromkeys(state.get("early_seen",[])+[e["key"] for e in rows]))
    else:
        from recovery_followup import followup
        coverage=json.loads((args.out/"coverage.json").read_text())
        rows=followup(state,now)
        compose(args.out,"followup",rows,coverage,now)
        state.setdefault("reviewed",{}).update({e["key"]:e["fingerprint"] for e in rows})
    record_audience(state,rows,now.astimezone(NY).date().isoformat())
    atomic_json(args.state,state)
    print(f"{args.stage} preview: {len(rows)} updates: "+", ".join(e["ticker"] for e in rows))

if __name__=="__main__":
    main()
