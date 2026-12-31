"""Decide what deserves another full paragraph without changing research or safety gates."""
from html import escape
import re

from recovery_digest import assessment, findings, matches_pattern, review_window, story


def snapshot(row, session, technical=None):
    verdict, reason = assessment(row)
    note = row.get("release_context") or {}
    context = row.get("business_context") or {}
    _, driver, risks, outside = findings(row)
    drop = (row.get("outside") or {}).get("findings", {}).get("drop")
    sources = [note.get("source"), note.get("notice"), *row.get("sources", [])]
    # Compare dates and categories, never the phrasing of regenerated summaries.
    dates = [day for pair in sources if pair for day in re.findall(r"\d{4}-\d{2}-\d{2}", pair[0])]
    return dict(session=session, verdict=verdict, reason=reason,
                review_gap=bool(row.get("review_gap") or note.get("review_gap")),
                window=review_window(row, session), pattern=matches_pattern(row),
                drop30=row.get("drop", 0) <= -30, quarter=context.get("quarter"),
                filing=max(dates, default=None), driver=bool(driver), risk=bool(risks),
                outside=max((r["published"] for r in outside if r.get("published")), default=None),
                drop_report=drop["published"] if drop else None,
                debt_update=bool(note.get("debt_update")), cash_burn=bool(row.get("negative_cash_flow")),
                signal=(technical or {}).get("signal"), issuer=row.get("issuer_website"),
                falling=(row.get("closing_trend") or {}).get("falling"))


def changes(previous, current, row):
    """Compare with the last substantial mention, so small moves can accumulate."""
    updates = []
    if current["window"] == "near" and previous.get("window") != "near":
        updates.append("Now on the short-term list")
    elif previous.get("window") == "near" and current["window"] != "near":
        updates.append("No longer meets the short-term checks")
    if current["drop_report"] and current["drop_report"] > (previous.get("drop_report") or ""):
        updates.append("New reporting on the fall")
    for key, label in (("quarter", "New quarterly figures"), ("filing", "New company filing"),
                       ("outside", "New outside warning")):
        if current[key] and current[key] > (previous.get(key) or previous["session"]):
            updates.append(f"{label} dated {current[key]}")
    for key, label in (("cash_burn", "Operations now use more cash than they bring in"),
                       ("debt_update", "A new filing calls for a debt check"),
                       ("risk", "The review flagged a potential lasting risk"),
                       ("driver", "New evidence supports a possible recovery")):
        if key == "driver" and (current["verdict"] == "Skip" or current["reason"] == "Research hold"):
            continue
        if current[key] and not previous.get(key):
            updates.append(label)
    if current["signal"] and current["signal"] != previous.get("signal"):
        updates.append(current["signal"])
    if matches_pattern(row) and not previous.get("drop30"):
        updates.append("The drop reached 30% and now fits your pattern")
    elif current["pattern"] and previous.get("pattern") is False:
        updates.append("Returning to the old price would again mean a gain of at least 30%")
    # Use the historical close re-expressed on today's split and distribution basis.
    anchor = row.get("comparison_close")
    if anchor and row.get("latest_close") and row.get("comparison_session") == previous["session"]:
        move = row["latest_close"] / anchor - 1
        if abs(move) >= .10 - 1e-9:
            updates.append(f"The adjusted price {'rose' if move > 0 else 'fell'} {abs(move):.1%} since {previous['session']}")
    old, new = previous["verdict"], current["verdict"]
    if (old != new and current["filing"] and current["filing"] == previous.get("filing")
            and current["quarter"] == previous.get("quarter")
            and current["risk"] != previous.get("risk") and not current["review_gap"]):
        updates.insert(0, "AI assessment changed. The latest filing date is unchanged")
    if current["reason"] == "Research hold" and previous["reason"] != "Research hold" and not row.get("review_gap"):
        updates.append("A research hold was added")
    elif current["reason"] == "Check external risk" and previous["reason"] != current["reason"]:
        if not any(line.startswith("New outside warning") for line in updates):
            updates.append("An outside source flagged a risk")
    elif previous["reason"] == "Research hold" and current["reason"] != "Research hold" and not updates:
        updates.append("The previous hold no longer appears in this review")
    elif current["review_gap"] and new == "Wait":
        # Missing research cannot be evidence of an improvement since a Skip.
        if old in ("Interesting", "Possible") and not updates:
            updates.append("Previous assessment could not be verified")
    elif old != new and not updates:
        updates.append(f"The assessment changed from {old} to {new}")
    elif previous.get("falling") and (row.get("closing_trend") or {}).get("above_average"):
        updates.append("The price has moved back above its 50-day average")
    return updates


def coverage_line(companies):
    outside = [r.get("outside") or {} for r in companies.values()]
    counts = [sum(o.get("run") == kind for o in outside) for kind in ("fresh","reused","unfinished")]
    useful = sum(bool(o.get("findings")) for o in outside)
    gaps = [r.get("web_gap") for r in companies.values() if (r.get("outside") or {}).get("run") == "fresh"]
    reasons = [f"{gaps.count(code)} {label}" for code, label in
               (("source_rejected", "had sources rejected"), ("no_evidence", "found no evidence"),
                ("other", "had unusable answers")) if code in gaps]
    detail = " Fresh searches — " + ", ".join(reasons) + "." if reasons else ""
    filings = sum(bool(r.get("business_summary") or (r.get("release_context") or {}).get("durability"))
                  for r in companies.values())
    return (f"AI filing reviews available for {filings} of {len(companies)} companies reviewed. "
            f"Web checks · {counts[0]} fresh · {counts[1]} reused · {counts[2]} unfinished. "
            f"{useful} with usable sources." + detail)


def sections(companies, support, session, history):
    """Keep all rows in the research artifacts, even if omitted from the email."""
    groups = {"What changed": [], "Next 2–3 months": [], "Longer watch · 50%+ to old price": [],
              "Your price pattern": [], "Other stocks to watch": []}
    waiting, skips = [], []
    visible = 0
    for ticker, row in companies.items():
        technical = support.get(ticker)
        current = snapshot(row, session, technical)
        prior = history.get(ticker)
        if prior and prior.get("issuer") and current["issuer"] and prior["issuer"] != current["issuer"]:
            prior = None
        updates = changes(prior, current, row) if prior else []
        verdict = current["verdict"]
        pattern = current["pattern"]
        window = current["window"]
        row["digest_update"] = dict(verdict=verdict, matches_pattern=pattern, changes=updates, window=window)
        if prior and not updates and verdict == "Skip":
            row["digest_update"]["section"] = "omitted"
            continue
        visible += 1
        if prior and not updates and verdict == "Wait":
            flags = []
            if pattern:
                flags.append("pattern")
            if current["reason"] == "Research hold":
                flags.append("hold")
            label = ticker + (" (" + ", ".join(flags) + ")" if flags else "")
            waiting.append(escape(label))
            row["digest_update"]["section"] = "Still waiting"
            continue
        history[ticker] = current
        if verdict == "Skip" and not updates:
            reason = "cash outflow" if current["cash_burn"] else current["reason"].lower()
            skips.append(escape(f"{ticker} ({reason})"))
            row["digest_update"]["section"] = "New skips"
            continue
        group = "Your price pattern" if pattern else "Other stocks to watch"
        if window == "near":
            group = "Next 2–3 months"
        elif window == "longer":
            group = "Longer watch · 50%+ to old price"
        if updates:
            group = "What changed"
        row["digest_update"]["section"] = group
        groups[group].append(story(row, technical, updates=updates, pattern=pattern, window=window))

    parts = []
    incomplete = [escape(ticker) for ticker, row in companies.items()
                  if row.get("review_gap") or (row.get("release_context") or {}).get("review_gap")]
    if companies and not any(r["digest_update"]["window"] == "near" for r in companies.values()):
        parts.append("<p>No stock passed the 2–3 month checks with the evidence available.</p>")
    for heading, stories in groups.items():
        if stories:
            parts.append(f"<h2>{heading}</h2>")
            parts.extend(stories)
    if not any(groups.values()) and companies:
        parts.append("<p>No new or changed recovery cases today.</p>")
    if waiting:
        parts.append("<p><strong>Still waiting</strong> · " + ", ".join(waiting) + "</p>")
    if skips:
        parts.append("<p><strong>New skips</strong> · " + ", ".join(skips) + "</p>")
    if incomplete:
        parts.append("<p><strong>AI review hit its length limit</strong> · " + ", ".join(incomplete) + "</p>")
    return parts, visible
