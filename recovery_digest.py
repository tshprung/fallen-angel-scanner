"""Short explanations for human review, separate from the full evidence report."""
from html import escape
from math import isclose
from calendar import monthrange
from datetime import date

from recovery_business import amount
from recovery_external import accepted_host


def has_room(price, prior, percent=30):
    """Compare the unrounded scenario, allowing only floating-point roundoff."""
    if not price or price <= 0 or not prior:
        return False
    hurdle = price * (100 + percent) / 100
    return prior >= hurdle or isclose(prior, hurdle, rel_tol=1e-12)


def matches_pattern(row):
    return row.get("drop", 0) <= -30 and has_room(*prices(row))


def history_band(row):
    """Neutral for incomplete records. Compare adjusted closes to the scan close."""
    history = row.get("price_context") or {}
    if not history.get("five_year_days"):
        return 0
    ratio = history["above_goal_days"] / history["five_year_days"]
    if ratio < .20:
        return -1
    return int(ratio >= .50 and not history.get("elevated"))


def prices(row):
    quote = row.get("quote") or {}
    return (quote.get("price") or row.get("latest_close"),
            quote.get("stable_reference") if quote else row.get("stable_reference"))


def findings(row):
    note = row.get("release_context") or {}
    review = row.get("durability") or note.get("durability") or {}
    checks = review.get("checks", {})
    driver = checks.get("recovery_driver", {})
    reason = driver.get("reason") if driver.get("status") == "documented" and driver.get("source") else None
    risks = [item for item in checks.values() if item.get("status") in ("risk", "structural")]
    external = [item for item in (row.get("outside") or {}).get("findings", {}).values()
                if item.get("signal") == "risk"]
    return review, reason, risks, external


def assessment(row):
    note = row.get("release_context") or {}
    context = row.get("business_context") or {}
    history = row.get("price_context") or {}
    chart = row.get("closing_trend") or {}
    review, driver, risks, external = findings(row)
    price, prior = prices(row)
    if row.get("hold") or row.get("status") == "Research hold" or note.get("warning"):
        return "Wait", "Research hold"
    if risks or review.get("outlook") == "Structural risk":
        return "Skip", "Structural risk"
    if row.get("negative_cash_flow") or "Structural risk" in (context.get("trend") or ""):
        return "Skip", "Financial weakness"
    if history.get("declining") or history.get("eroding"):
        return "Skip", "Prices have slipped for years"
    if external:
        return "Wait", "Check external risk"
    if history_band(row) < 0:
        return "Skip", "Rarely traded 40% higher"
    if review.get("outlook") == "Risk unverified":
        return "Wait", "Risk unverified"
    if note.get("debt_update") or not price or not prior or history.get("elevated"):
        return "Wait", "More evidence needed"
    if not driver:
        return "Wait", "No clear reason for recovery yet"
    if "borrowing" not in context or not chart or not history.get("five_year_days"):
        return "Wait", "Incomplete checks"
    if (has_room(price, prior) and history_band(row) > 0 and chart.get("falling") is False
            and context.get("profitable_and_generating_cash") and not context.get("operating_warning")):
        return "Interesting", "Worth a closer look"
    return "Possible", "Second tier"


def review_window(row, session=None):
    """Rank the timing of an issuer milestone, never the timing of a return."""
    if assessment(row)[0] != "Interesting" or not matches_pattern(row):
        return None
    driver = findings(row)[0]["checks"]["recovery_driver"]
    if driver.get("milestone_date"):
        try:
            today = date.fromisoformat(row.get("review_date") or session or row.get("latest_day"))
            start = date.fromisoformat(driver["earliest"])
            end = date.fromisoformat(driver["latest"])
        except (KeyError, ValueError, TypeError):
            return None
        year, month = divmod(today.month + 2, 12)
        year += today.year
        month += 1
        deadline = date(year, month, min(today.day, monthrange(year, month)[1]))
        if today < start <= end <= deadline:
            return "near"
        if start <= today:
            return None
    if has_room(*prices(row), percent=50):
        return "longer"
    return None


def story_priority(row):
    """Order after research. Preserve the existing shortlist order on ties."""
    verdict, reason = assessment(row)
    _, driver, _, external = findings(row)
    price, prior = prices(row)
    context = row.get("business_context") or {}
    note = row.get("release_context") or {}
    financing = "borrowing" in context and not note.get("debt_update")
    chart = row.get("closing_trend") or {}
    return ({"near": 2, "longer": 1, None: 0}[review_window(row)],
            {"Interesting": 3, "Possible": 2, "Wait": 1, "Skip": 0}[verdict],
            reason != "Research hold", not external, bool(row.get("support_alert")),
            bool(driver), history_band(row), financing,
            has_room(price, prior), bool(chart.get("two_higher")), bool(chart.get("above_average")))


def business_line(context):
    if "Structural risk" in (context.get("trend") or ""):
        return "Sales fell for two years and again in the latest quarter."
    if context.get("readout"):
        return context["readout"]
    growth = context.get("sales_growth")
    if growth is not None:
        if abs(growth) < .001:
            return "Quarterly sales were nearly flat year over year."
        return f"Quarterly sales {'rose' if growth > 0 else 'fell'} {abs(growth):.1%} from a year earlier."
    return (context.get("sales") or "").split(" vs ")[0] or "The business outlook is unclear."


def debt_line(context):
    if "borrowing" not in context:
        return "Debt breakdown unavailable."
    debt, cash = context["borrowing"], context["cash"]
    if debt == 0:
        return ("It reported no borrowings, but has lease payments." if context["leases"]
                else "It reported no borrowings.")
    return f"It reported {amount(debt)} in borrowings and {amount(cash)} in cash."


def operating_line(context, summary, note):
    """Keep adverse comparable results visible even if the release highlights growth."""
    narrative = summary.get("business_change") or note.get("change")
    if not narrative:
        return business_line(context)
    if context.get("sales_growth") is not None and context["sales_growth"] < 0:
        return business_line(context)
    if context.get("operating_warning"):
        return narrative.rstrip(".") + ". " + context["operating_warning"]
    return narrative


def story(row, technical=None, *, updates=(), pattern=False, window=None):
    """Build one paragraph. Avoid treating company news as proof of a stock move."""
    ticker = row["ticker"]
    name = row.get("name")
    title = f"{name} ({ticker})" if name and name != ticker else ticker
    verdict, reason = assessment(row)
    context = row.get("business_context") or {}
    note = row.get("release_context") or {}
    summary = row.get("business_summary") or {}
    history = row.get("price_context") or {}
    review, driver, risks, external = findings(row)
    price, prior = prices(row)
    if price:
        title += f" · ${price:,.2f}"
        if row.get("quote") and price != row.get("latest_close"):
            title += " (updated quote)"
        if prior:
            title += f" · {prior/price-1:+.1%} back to ${prior:,.2f}"
    held = reason == "Research hold"
    evidence = (row.get("outside") or {}).get("findings", {})
    drop = evidence.get("drop")
    parts = []
    if updates:
        title += " · " + ("Your price pattern" if pattern else "Outside your pattern")
        parts.extend(updates[:2])
    if reason == "Risk unverified":
        parts.append("The cited filing doesn’t establish the risk flagged by AI")
    if window == "near":
        stamp = review["checks"]["recovery_driver"]["milestone_date"]
        title += f" · +30% needs ${price*1.3:,.2f}"
        parts.append(f"Company milestone expected {stamp}")
    elif window == "longer":
        parts.append("Longer watch. No confirmed milestone in the next three months")
    elif verdict == "Interesting":
        parts.append("No confirmed near-term milestone for this setup")
    if drop and not held:
        parts.append(f"Possible reason for the fall ({drop['published']}) — {drop['finding']}")
    elif not held and verdict != "Skip" and row.get("drop", 0) < 0:
        # Both percentages use the peak-to-alert period, even after a later rebound.
        if row.get("peer") and row.get("peer_move") is not None and row.get("peak_day") and row.get("day"):
            title += f" · At alert {row['drop']:+.1f}% vs sector fund {row['peer_move']:+.1f}%"
        elif prior and not pattern and row["drop"] > -30:
            parts.append(f"The initial fall was {abs(row['drop']):.1f}%, below your 30% mark.")
    if updates and verdict == "Skip":
        # A downgrade belongs up front, with the main risk and the new verdict.
        if risks:
            parts.append(risks[0]["reason"])
        elif row.get("negative_cash_flow"):
            parts.append("Operations used more cash than they brought in over the past year.")
        else:
            parts.append(operating_line(context, summary, note))
    elif held:
        if not row.get("review_gap"):
            parts.append(note.get("warning") or row.get("hold") or row.get("brief") or "Review required.")
        if row.get("newer_results") and note.get("change"):
            parts.append(note["change"])
        if row.get("newer_results"):
            parts.append("The last balance sheet predates this update.")
            if note.get("watch"):
                parts.append(note["watch"])
    else:
        parts.append(operating_line(context, summary, note))
        if risks:
            parts.append(risks[0]["reason"])
        warning = next((item for item in external if item is not drop), None)
        if warning:
            parts.append(warning["finding"])
        elif not drop and evidence and not risks and verdict != "Skip":
            # One short piece of context, never a recovery driver or an upgrade.
            parts.append(next(iter(evidence.values()))["finding"])
        if row.get("negative_cash_flow"):
            parts.append("Operations used more cash than they brought in over the past year.")
        if note.get("debt_update"):
            parts.append("Recheck debt after newer filing.")
        elif summary.get("risk"):
            parts.append(summary["risk"])
        elif not risks and not external and not row.get("negative_cash_flow"):
            parts.append(debt_line(context))
        if driver and verdict != "Skip" and not external and reason != "Risk unverified":
            parts.append(driver)
        if (verdict != "Skip" or summary) and not external:
            checkpoint = summary.get("checkpoint") or note.get("watch") or context.get("watch")
            if checkpoint:
                parts.append(checkpoint)
    if technical and technical.get("signal") and technical["signal"] not in updates:
        parts.append(f"{technical['signal']} around ${technical['level']:,.2f}.")
    elif history.get("five_year_days") and (history_band(row) < 0 or not prior):
        fraction = history["above_goal_days"] / history["five_year_days"]
        frequency = f"{fraction:.0%}" if fraction >= .01 else ("under 1%" if fraction else "0%")
        if fraction == 0:
            parts.append("No adjusted close in five years was 40% higher.")
        else:
            prefix = "Only " if fraction < .2 else ""
            parts.append(f"{prefix}{frequency} of closes in five years were at least 40% higher.")
    elif (row.get("closing_trend") or {}).get("falling") and verdict != "Skip":
        parts.append("The price is still trending down.")
    elif not held and ((row.get("closing_trend") or {}).get("two_higher")
                       or "two consecutive higher" in (row.get("chart") or "")):
        parts.append("Two higher closes suggest an early bounce.")
    if history.get("eroding") or history.get("declining"):
        parts.append("Its typical price has fallen over several years.")
    elif history.get("elevated"):
        parts.append("The recent high range was unusual for this stock.")
    if not prior and not held and not row.get("support_alert"):
        parts.append("No stable pre-drop price confirmed.")
    if not held and "Structural risk" in (context.get("trend") or ""):
        parts.append("Sales fell for two years and again in the latest quarter.")
    if reason == "Structural risk" and not risks:
        parts.append("The business faces a lasting risk.")
    if not held and not summary and not note.get("change") and not review and not risks and not note.get("review_gap"):
        parts.append("Filings unreviewed.")
    links = {}
    sources = [note.get("source"), note.get("notice"), *row.get("sources", [])[:2]]
    for item in (review.get("checks") or {}).values():
        if item.get("status") in ("risk", "structural", "documented", "unverified"):
            sources.append(item.get("source"))
    for source in sources:
        if source and source[1].startswith("https://www.sec.gov/Archives/edgar/data/"):
            links[source[1]] = source[0]
    for topic, item in evidence.items():
        if accepted_host(topic, item["url"], row.get("issuer_website")):
            links[item["url"]] = item["host"]
    links_html = " · ".join(f'<a href="{escape(url,quote=True)}">{escape(label)}</a>'
                            for url, label in links.items())
    sentences = dict.fromkeys(s.strip().rstrip(".") + "." for s in parts if s and s.strip())
    body = escape(" ".join(sentences))
    explain = held or reason in ("Structural risk", "Check external risk", "Second tier",
                                 "No clear reason for recovery yet", "Incomplete checks")
    conclusion = ("Now " if updates else "") + verdict + (" — " + reason if explain else "")
    return (f"<p><b>{escape(title)}</b> — " + (body + " " if body else "") + f"<strong>{conclusion}.</strong>"
            + (f" <small>{links_html}</small>" if links_html else "") + "</p>")
