"""Descriptive vendor checks for the final digest. Never clear a hold or set a target."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import re

import pandas as pd
import yfinance as yf


# Prefer a direct operating peer over an industry leader from an adjacent business.
# Each pair must still have matching industry keys and comparable reporting dates.
PEER_GROUPS = (
    ("ORLY", "AZO", "AAP"), ("ETD", "LZB"), ("MLKN", "HNI"),
    ("HD", "LOW"), ("COST", "BJ"), ("NKE", "UAA", "LULU"),
    ("FSLR", "ENPH", "SEDG"), ("NVDA", "AMD", "INTC"),
)

# These classifications span unrelated products. A shared key alone does not
# support a sales comparison or the "possibly cyclical" interpretation.
BROAD_INDUSTRIES = {"specialty-business-services", "conglomerates", "other-industrial-metals-mining"}


def number(value):
    return not isinstance(value, (str, bool)) and pd.notna(value) and math.isfinite(value)


def amount(value):
    if value == 0:
        return "$0"
    if value >= 1e9:
        billions = (Decimal(str(value)) / 10**9).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        return f"${billions}B"
    return f"${value / 1e6:.1f}M" if value >= 1e5 else "<$0.1M"


def financing(sheet, quarter, reported_debt, *, facts=None):
    """Use one USD balance sheet. Never assign an unexplained difference to leases."""
    if sheet.empty or not sheet.columns.is_unique or not sheet.index.is_unique:
        return None
    latest = max(sheet.columns)
    # Vendor statement dates are normalized to month ends, unlike fiscal period ends.
    if abs((latest.date() - quarter).days) > 31:
        return None
    row = sheet[latest]
    total, leases = row.get("Total Debt"), row.get("Capital Lease Obligations")
    if not all(number(v) and v >= 0 for v in (total, leases, reported_debt)) or leases > total:
        return None
    borrowing = total - leases
    current, long_term = row.get("Current Debt"), row.get("Long Term Debt")
    components = [v for v in (current, long_term) if number(v)]
    if any(v < 0 for v in components) or sum(components) > borrowing + 1:
        return None
    if len(components) == 2 and not math.isclose(sum(components), borrowing, abs_tol=1):
        return None
    matches = math.isclose(reported_debt, total, rel_tol=1e-6, abs_tol=1)
    if not matches:
        # Some statements break out long-term leases only. Quote that line explicitly.
        if (len(components) != 2 or not number(row.get("Long Term Capital Lease Obligation"))
                or row["Long Term Capital Lease Obligation"] != leases or reported_debt <= total):
            return None
        lease_label = "long-term leases"
    else:
        lease_label = "leases"
    cash = row.get("Cash And Cash Equivalents")
    text = f"Borrowings {amount(borrowing)}, {lease_label} {amount(leases)}"
    if number(cash) and cash >= 0:
        text += f", cash {amount(cash)}"
        if facts is not None:
            facts.update(borrowing=float(borrowing), leases=float(leases), cash=float(cash))
    return text + "."


def quarter_end(info, ticker, as_of):
    stamp = info.get("mostRecentQuarter")
    if (info.get("symbol") != ticker or info.get("quoteType") != "EQUITY"
            or info.get("financialCurrency") != "USD" or not number(stamp)):
        return None
    day = datetime.fromtimestamp(stamp, timezone.utc).date()
    return day if 0 <= (as_of - day).days <= 145 else None


def sales_trend(annual, quarterly, quarter, growth, peer_growth=None):
    """Describe persistence, without claiming to know the cause of the price move."""
    if not number(growth):
        return "Duration unclear."
    if "Operating Revenue" in annual.index and annual.columns.is_unique:
        sales = annual.loc["Operating Revenue"].sort_index(ascending=False).iloc[:3]
        if (len(sales) == 3 and all(number(v) and v > 0 for v in sales)
                and -31 <= (quarter - sales.index[0].date()).days <= 320
                and all(330 <= (a-b).days <= 400 for a,b in zip(sales.index, sales.index[1:]))):
            if sales.iloc[0] < sales.iloc[1] < sales.iloc[2]:
                if growth < 0:
                    return "Two annual declines. Structural risk."
                if growth > 0:
                    return "Growth after two annual declines. Durability unclear."
            if (sales.iloc[0] > sales.iloc[1] > sales.iloc[2] and growth < 0
                    and number(peer_growth) and peer_growth <= growth):
                return "Both down after company growth. Possibly cyclical."
    margins = comparable_margins(quarterly,quarter)
    if margins:
        old, new = margins
        if old-new >= .01:
            return f"Operating margin {old:.1%} → {new:.1%}. Duration unclear."
        if new-old >= .01:
            return f"Operating margin {old:.1%} → {new:.1%}. Recovery unconfirmed."
    return "Duration unclear."


def comparable_margins(quarterly, quarter):
    if ({"Operating Revenue","Operating Income"}.issubset(quarterly.index)
            and quarterly.columns.is_unique and quarterly.index.is_unique):
        frames = quarterly.sort_index(axis=1, ascending=False)
        if (len(frames.columns) >= 5 and abs((frames.columns[0].date()-quarter).days) <= 31
                and 340 <= (frames.columns[0]-frames.columns[4]).days <= 390):
            revenue = frames.loc["Operating Revenue"].iloc[[0,4]]
            profit = frames.loc["Operating Income"].iloc[[0,4]]
            if all(number(v) and v > 0 for v in revenue) and all(number(v) for v in profit):
                new, old = profit / revenue
                return old, new


def operating_readout(growth, margins):
    """Describe results only. A margin improvement may still leave an operating loss."""
    if not number(growth):
        return {}
    watch = "Check for a return to sales growth." if growth < 0 else "Check whether profits keep pace with sales."
    if not margins:
        return {"watch":watch}
    old, new = margins
    sales = "Sales rose" if growth > 0 else "Sales fell" if growth < 0 else "Sales were flat"
    if new < 0:
        view = "Operations remain loss-making." if old < 0 else "Operations turned loss-making."
        watch = "Watch for an operating profit."
    elif old < 0 < new:
        view = "Operations returned to profit."
        watch = "Check if profitability holds next quarter."
    elif old-new >= .01:
        view = "Profit per dollar of sales fell."
        watch = "Check for a margin recovery."
    elif new-old >= .01:
        view = "Profit per dollar of sales improved."
    else:
        view = "Operating margin changed little."
    result = {"readout":sales + ". " + view, "watch":watch}
    if new < 0 or old-new >= .01:
        result["operating_warning"] = view
    return result


def peer_choices(ticker, industry):
    for group in PEER_GROUPS:
        if ticker in group:
            return [t for t in group if t != ticker]
    if (not isinstance(industry,str) or industry in BROAD_INDUSTRIES
            or not re.fullmatch(r"[a-z0-9-]+",industry)):
        return []
    return [t for t in yf.Industry(industry).top_companies.index
            if t != ticker and re.fullmatch(r"[A-Z][A-Z0-9-]{0,9}", t)][:2]


def comparison(ticker, info, quarter, as_of, choices, profile):
    growth, industry = info.get("revenueGrowth"), info.get("industryKey")
    if not number(growth):
        return {}
    result = {"sales":f"Sales {growth:+.1%}", "quarter":quarter.isoformat()}
    for peer in choices[:2]:
        if not industry or peer == ticker:
            continue
        other = optional(lambda: profile(peer)) or {}
        end = quarter_end(other,peer,as_of)
        if (end and abs((end-quarter).days) <= 35 and other.get("industryKey") == industry
                and number(other.get("revenueGrowth"))):
            group = "" if any(ticker in g and peer in g for g in PEER_GROUPS) else "industry peer "
            result["sales"] += f" vs {group}{peer} {other['revenueGrowth']:+.1%}"
            result.update(peer=peer,peer_quarter=end.isoformat(),peer_growth=float(other["revenueGrowth"]))
            break
    return result


def optional(fetch):
    # Provider exception types vary. Optional context must not abort the daily email.
    try:
        return fetch()
    except Exception:
        return None


def business_context(ticker, as_of):
    stock = yf.Ticker(ticker)
    info = stock.get_info()
    quarter = quarter_end(info,ticker,as_of)
    if not quarter:
        return {}
    choices = optional(lambda: peer_choices(ticker,info.get("industryKey"))) or []
    result = comparison(ticker,info,quarter,as_of,choices,lambda peer: yf.Ticker(peer).get_info())
    result["quarter"] = quarter.isoformat()
    result["financing"] = optional(lambda: financing(stock.quarterly_balance_sheet,quarter,info.get("totalDebt"),
                                                    facts=result))
    growth = info.get("revenueGrowth")
    if number(growth):
        result["sales_growth"] = float(growth)
    quarterly = optional(lambda: stock.quarterly_income_stmt)
    result["trend"] = optional(lambda: sales_trend(stock.income_stmt,quarterly,quarter,growth,result.get("peer_growth")))
    margins = optional(lambda: comparable_margins(quarterly,quarter))
    result.update(operating_readout(growth, margins))
    flow = info.get("operatingCashflow")
    result["profitable_and_generating_cash"] = bool(margins and margins[1] > 0 and number(flow) and flow > 0)
    return result
