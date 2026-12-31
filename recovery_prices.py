"""Daily US market inputs for the recovery watch. All signal windows end at a completed close."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import re

import numpy as np
import pandas as pd
import requests

from ai_research import atomic_json
from paper_sessions import us_equity_close
from scanner_history import distribution_adjusted_close, validate_price_bars

NY = ZoneInfo("America/New_York")
SECTOR_FUNDS = {"Technology": "XLK", "Consumer Cyclical": "XLY", "Healthcare": "XLV",
                "Financial Services": "XLF", "Industrials": "XLI", "Communication Services": "XLC",
                "Basic Materials": "XLB", "Energy": "XLE", "Real Estate": "XLRE",
                "Utilities": "XLU", "Consumer Defensive": "XLP"}

def chart(symbol, params):
    if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.\-^]{0,14}", symbol):
        raise ValueError("Invalid symbol")
    resp = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + symbol,
                        params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=(5, 18))
    resp.raise_for_status()
    item = resp.json()["chart"]["result"][0]
    if item["meta"]["symbol"] != symbol or item["meta"]["currency"] != "USD":
        raise ValueError("Quote identity or currency mismatch")
    return item

def recover_regular_close(bars, data, end):
    """Use the same response's closing print only for a matching, unadjusted final session."""
    if len(bars) < 2 or bars.index[-1].date() != end:
        return
    last = bars.iloc[-1]
    if not (pd.isna(last["Close"]) and pd.isna(last["Adj Close"])):
        return
    meta = data.get("meta", {})
    stamp = meta.get("regularMarketTime")
    if meta.get("exchangeTimezoneName") != "America/New_York" or type(stamp) is not int:
        return
    scheduled = us_equity_close(end)
    if scheduled is None:
        return
    close_time = datetime.combine(end, scheduled, NY)
    if not close_time.timestamp() <= stamp < (close_time + timedelta(minutes=5)).timestamp():
        return
    # Never infer an adjustment across a split, distribution or changed price basis.
    if last["Dividends"] or last["Capital Gains"]:
        return
    for split in data.get("events", {}).get("splits", {}).values():
        if pd.Timestamp(split["date"], unit="s", tz="UTC").tz_convert(NY).date() == end:
            return
    prior = bars.iloc[-2]
    if not (prior["Close"] > 0 and prior["Close"] == prior["Adj Close"]):
        return
    price = meta.get("regularMarketPrice")
    if type(price) not in (int, float) or not np.isfinite(price) or price <= 0:
        return
    if not (last.get("Volume", 0) > 0 and last["Volume"] == meta.get("regularMarketVolume")):
        return
    for field in ("Low", "High"):
        value = meta.get("regularMarketDay" + field)
        # Quote metadata rounds to $0.001, while daily bars carry binary32 prices.
        # Allow half a displayed unit plus the binary representation error.
        if type(value) not in (int, float) or not np.isclose(
                last.get(field, np.nan), value, atol=.0005, rtol=2**-24):
            return
    # Keep the actual close inside the daily range at the bar's native precision.
    if not (0 < np.float32(last["Low"]) <= np.float32(price) <= np.float32(last["High"])
            and last["Low"] <= last.get("Open", np.nan) <= last["High"]):
        return
    bars.loc[bars.index[-1], ["Close", "Adj Close"]] = price
    bars.attrs["regular_close_recovered"] = True


def fetch_daily(symbol, end, lookback_days=440):
    start = end - timedelta(days=lookback_days)

    def stamp(day):
        return int(datetime.combine(day, time(), timezone.utc).timestamp())
    data = chart(symbol, {"period1": stamp(start), "period2": stamp(end+timedelta(days=1)),
                          "interval": "1d", "events": "div,splits,capitalGains"})
    index = pd.to_datetime(data["timestamp"], unit="s", utc=True).tz_convert(NY).tz_localize(None).normalize()
    bars = pd.DataFrame(data["indicators"]["quote"][0], index=index).rename(columns=str.title)
    bars["Adj Close"] = data["indicators"]["adjclose"][0]["adjclose"]
    for field, name in (("dividends","Dividends"), ("capitalGains","Capital Gains")):
        bars[name] = 0.
        for event in data.get("events", {}).get(field, {}).values():
            day = pd.Timestamp(event["date"], unit="s", tz="UTC").tz_convert(NY).tz_localize(None).normalize()
            # The feed can include distributions outside its requested trading dates.
            if not start <= day.date() <= end:
                continue
            if day not in bars.index:
                raise ValueError(f"Distribution without price bar on {day.date()}")
            bars.at[day,name] += event["amount"]
    if not index.is_unique or not index.is_monotonic_increasing:
        raise ValueError("Invalid daily calendar")
    recover_regular_close(bars, data, end)
    validate_price_bars(bars)
    return bars

def collect(symbols, end, cache):
    folder = Path(cache) / end.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    recovered = []
    missing = f"No verified close for {end}"
    def fetch(symbol, retry=False):
        path = folder / (symbol + ".json")
        try:
            if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}",symbol):
                raise ValueError("Invalid symbol")
            if not path.exists():
                if retry:
                    # Request a fresh, complete series. Never splice in a quote
                    # from a different adjustment basis or change the scan window.
                    bars = fetch_daily(symbol, end, lookback_days=441)
                    bars = bars.loc[pd.Timestamp(end - timedelta(days=440)):]
                else:
                    bars = fetch_daily(symbol, end)
                if (bars.empty or bars.index[-1].date() != end or pd.isna(bars.Close.iloc[-1])
                        or not np.isfinite(bars.Close.iloc[-1]) or bars.Close.iloc[-1] <= 0):
                    raise ValueError(missing)
                if bars.attrs.get("regular_close_recovered"):
                    recovered.append(symbol)
                atomic_json(path, json.loads(bars.to_json(orient="split", date_format="iso")))
            return symbol, None
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            return symbol, str(exc)[:180]
    with ThreadPoolExecutor(max_workers=6) as pool:
        gaps = {s:e for s,e in pool.map(fetch, sorted(set(symbols))) if e}
        pending = [s for s, error in gaps.items() if error == missing]
        # Bound work during a provider outage. Always retry the benchmark first.
        pending.sort(key=lambda s: s != "SPY")
        retries = pending[:150]
        for symbol, error in pool.map(lambda s: fetch(s, retry=True), retries):
            if error:
                gaps[symbol] = error
            else:
                del gaps[symbol]
        if retries:
            print(f"Verified {sum(s not in gaps for s in retries)} of {len(retries)} retried closes on {end}")
    if recovered:
        print(f"Matched regular closing quotes for {len(recovered)} symbols on {end} (SPY: {'SPY' in recovered})")
    return folder, gaps

def read_bars(folder, symbol):
    d = json.loads((folder/(symbol+".json")).read_text())
    return pd.DataFrame(d["data"], columns=d["columns"], index=pd.to_datetime(d["index"]))


def historical_reference(bars, calendar, event):
    """Compare 60 completed month ends before the pre-drop peak, on one adjusted basis."""
    peak = pd.Timestamp(event["peak_day"])
    adjusted = distribution_adjusted_close(bars.loc[:peak])
    if peak not in adjusted or not np.isfinite(adjusted.at[peak]) or adjusted.at[peak] <= 0:
        return None
    periods = pd.period_range(end=peak.to_period("M")-1, periods=60, freq="M")
    month_ends = calendar.to_series().groupby(calendar.to_period("M")).max().reindex(periods)
    if month_ends.isna().any():
        return None
    prices = adjusted.reindex(pd.DatetimeIndex(month_ends))
    prices = prices.loc[prices.index >= adjusted.index[0]]
    if prices.empty or not (np.isfinite(prices) & (prices > 0)).all():
        return None
    near = prices.between(.9*adjusted.at[peak], 1.1*adjusted.at[peak])
    blocks = (len(periods)-len(near)+np.arange(len(near)))//12
    older = prices.iloc[-39:-3]
    return {"months":len(near), "near":int(near.sum()), "years_with_three":int((near.groupby(blocks).sum()>=3).sum()),
            "older_median_to_peak":float(older.median()/adjusted.at[peak]) if len(older)==36 else None}


def recovery_context(adjusted, calendar, peak_day, baseline):
    """Compare the pre-drop range to independent history and the close to its own decade."""
    end = calendar[-1]
    peak = pd.Timestamp(peak_day)
    if peak not in calendar or adjusted.empty or adjusted.index[-1] != end:
        return {}
    prices = adjusted.reindex(calendar)
    def complete(series):
        return bool(len(series) and (np.isfinite(series) & (series > 0)).all())

    context = {}
    # Use a full exchange calendar, including ordinary down days and distributions.
    # A missing year (or session) must never look like a short-lived high.
    boundaries = [end - pd.DateOffset(years=i) for i in range(5, -1, -1)]
    five = prices.loc[prices.index > boundaries[0]]
    if calendar[0] <= boundaries[0] and complete(five):
        periods = [five.loc[(five.index > a) & (five.index <= b)]
                   for a, b in zip(boundaries, boundaries[1:])]
        if all(len(year) >= 240 for year in periods):
            medians = [float(year.median()) for year in periods]
            declines = sum(b < a for a, b in zip(medians, medians[1:]))
            context.update(
                five_year_medians=medians,
                above_goal_days=int((five >= five.iloc[-1] * 1.4).sum()),
                five_year_days=len(five),
                eroding=declines >= 3 and medians[-1] <= .8 * max(medians[:2]),
            )
    # Exclude the 63 sessions that formed the baseline from all trend comparisons.
    before = prices.loc[:peak].iloc[:-63]
    prior = before.iloc[-3*252:]
    if len(prior) == 3*252 and complete(prior):
        first, middle, last = np.median(prior.to_numpy().reshape(3,252), axis=1)
        context["declining"] = bool(middle <= .9*first and last <= .9*middle
                                    and (baseline or prices.at[peak]) <= .9*last)
    start = end - pd.DateOffset(years=10)
    decade = prices.loc[start:]
    if calendar[0] <= start and len(decade) >= 2450 and complete(decade):
        context["decade_percentile"] = round(100 * float((decade <= decade.iloc[-1]).mean()), 1)
        older = decade.loc[decade.index < end - pd.DateOffset(years=3)]
        if baseline and len(older) >= 6*252:
            context["elevated"] = bool(baseline >= 1.5 * older.median())
    return context


def historical_support(adjusted, calendar, historical_through=None):
    """Find repeated closing lows followed by rebounds, then check for a new test."""
    closes = adjusted.reindex(calendar[-1260:])
    closes = closes.loc[closes.index >= adjusted.index[0]] if not adjusted.empty else closes.iloc[:0]
    if len(closes)<252 or not (np.isfinite(closes) & (closes>0)).all():
        return None

    lows = closes.eq(closes.rolling(21, center=True).min())
    prices = closes.to_numpy()
    pivots = [(i, prices[i]) for i in np.flatnonzero(lows.to_numpy()) if 10<=i<len(prices)-30
              and (historical_through is None or closes.index[i]<=pd.Timestamp(historical_through))
              and prices[i+1:i+31].max()>=1.10*prices[i]]
    levels = set()
    for i, low in pivots:
        for earlier, old_low in pivots:
            if i-earlier>=40 and 0.94<=low/old_low<=1.06:
                levels.add(float((low+old_low)/2))
    # Freeze the zone choice across the last three closes to evaluate a bounce.
    possible = [level for level in levels if level<=1.05*prices[-3] and level<=1.05*prices[-1]]
    if not possible:
        return None
    level = max(possible)
    lower, upper = .95*level, 1.05*level
    signal = None
    if lower<=prices[-3]<=upper and prices[-3]<prices[-2]<prices[-1] and prices[-1]<=1.10*level:
        signal = "Bounce attempt near support"
    elif lower<=prices[-1]<=upper and prices[-2]>upper:
        signal = "Testing historical support"
    return {"level":level,"signal":signal}


def pre_drop_median(adjusted, calendar, peak_day):
    """Three months of completed, comparable closes ending at the start of the fall."""
    peak = pd.Timestamp(peak_day)
    window = calendar[calendar <= peak][-63:]
    if len(window) != 63 or window[-1] != peak:
        return None
    closes = adjusted.reindex(window)
    if not (np.isfinite(closes) & (closes > 0)).all():
        return None
    median = float(closes.median())
    near = closes.between(.9 * median, 1.1 * median)
    drift = closes.iloc[-10:].median() / closes.iloc[:10].median() - 1
    if near.sum() < 51 or not near.iloc[-1] or abs(drift) > .10:
        return None
    return median

def current_quote(symbol, now):
    """Timestamped regular or extended-hours print; refuse a stale historical 'current' price."""
    data = chart(symbol, {"interval":"1m", "range":"1d", "includePrePost":"true"})
    for ts, price in reversed(list(zip(data["timestamp"], data["indicators"]["quote"][0]["close"]))):
        if price and np.isfinite(price) and price > 0 and 0 <= now.timestamp()-ts <= 20*60:
            return {"price":price, "at":datetime.fromtimestamp(ts, timezone.utc).isoformat()}
    return None

def drop_events(bars, calendar, start, minimum_drop=.30):
    """Detect sharp or month-long losses once per continuous drawdown."""
    data = bars.reindex(calendar)
    close = distribution_adjusted_close(bars).reindex(calendar)
    threshold = -minimum_drop + 1e-12
    # Compare consecutive complete windows independently. A missing close or
    # the first available longer window must not manufacture a crossing.
    losses = {}
    crossings = {}
    for window in (10, 21):
        loss = close / close.shift(1).rolling(window, min_periods=window).max() - 1
        losses[window] = loss
        crossed = (loss <= threshold) & (loss.shift() > threshold)
        for i in np.flatnonzero(crossed.to_numpy()):
            # Keep the original short-window peak when both trigger together.
            crossings.setdefault(i, window)

    rows = []
    last = None
    for i, window in sorted(crossings.items()):
        # A slide can accelerate through the short threshold a few days later.
        # Re-arm only after a confirmed exit, even if the first hit predates start.
        if last is not None:
            episode = losses[21].iloc[last:i]
            if not episode.notna().any():
                episode = losses[10].iloc[last:i]
            if not (episode > threshold).any():
                continue
        last = i
        day = calendar[i]
        if day < start:
            continue
        peak_day = close.iloc[i-window:i].iloc[::-1].idxmax()
        peak = close.at[peak_day]
        prior_year = close.iloc[max(0, i-window-252):i-window]
        near_reference = None
        if len(prior_year) == 252 and prior_year.notna().all():
            near_reference = int(prior_year.between(0.90 * peak, 1.10 * peak).sum())
        raw = float(data.at[day,"Close"])
        # Express the earlier reference in signal-day share/distribution units.
        scale = raw/close.iloc[i]
        rows.append({"day":day.date().isoformat(), "close":raw, "drop":round(100*losses[window].iloc[i],2),
                     "window_sessions":window, "drop_sessions":int(i-calendar.get_loc(peak_day)),
                     "peak_day":peak_day.date().isoformat(), "reference":float(peak*scale),
                     "near_reference_sessions":near_reference,
                     "range":([float(prior_year.min()*scale), float(prior_year.max()*scale)]
                              if len(prior_year)==252 and prior_year.notna().all() else None)})
    return rows


def closing_trend(adjusted, calendar):
    """Compare like-for-like completed closes. Never fill gaps or predict a bottom."""
    prices = adjusted.reindex(calendar[-252:])
    recent = prices.tail(70)
    if len(recent) < 70 or not np.isfinite(recent).all() or (recent <= 0).any():
        return {}
    close = recent.iloc[-1]
    average = recent.tail(50).mean()
    previous = recent.head(50).mean()
    falling = close < average < previous
    if len(prices) == 252 and np.isfinite(prices).all() and prices.min() > 0 and close == prices.min():
        pattern = "At a 52-week closing low."
    elif close > recent.iloc[-2] > recent.iloc[-3]:
        pattern = "Two higher closes."
    elif close == recent.tail(20).min():
        pattern = "At a 20-session closing low."
    else:
        pattern = ""
    direction = "falling " if average < previous else "rising " if average > previous else ""
    position = "Below" if close < average else "Above" if close > average else "At"
    line = f"{position} {direction}50-day average (${average:,.2f})."
    return {"text": " ".join(filter(None, (pattern, line))), "falling": bool(falling),
            "above_average": bool(close > average), "two_higher": bool(close > recent.iloc[-2] > recent.iloc[-3])}


def bounce_status(bars, calendar, signal):
    """Describe completed closes since the alert. Never count an intraday print as confirmation."""
    window = calendar[calendar >= pd.Timestamp(signal)]
    prices = distribution_adjusted_close(bars).reindex(window)
    if prices.empty or prices.isna().any():
        return "Post-alert closing history incomplete."
    if len(prices) == 1:
        return "No completed session since the alert."
    last = prices.iloc[-1]
    low = prices.min()
    if last == low:
        return "Latest close is at the post-alert low."
    low_day = prices[prices == low].index[-1]
    since_low = prices.loc[low_day:]
    gain = 100 * (last / low - 1)
    return (f"Latest close is {gain:.1f}% above the {low_day.date()} closing low. "
            + ("At least two consecutive higher closes." if len(since_low) >= 3
               and since_low.iloc[-3] < since_low.iloc[-2] < last else "A sustained rebound is unconfirmed."))
