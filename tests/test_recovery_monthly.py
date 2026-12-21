import pandas as pd
import pytest

from recovery_prices import drop_events, pre_drop_median
from recovery_watch import brief_company, early_batch, watchlist_batch


def history(values):
    return pd.DataFrame({"Close": values, "Adj Close": values},
                        index=pd.bdate_range("2024-01-02", periods=len(values)))


@pytest.mark.parametrize("threshold,finish", [(0.15, 85.), (0.30, 70.)])
def test_gradual_decline_reaches_each_queue(threshold, finish):
    # The last 10 sessions alone never meet the threshold.
    h = history([100.] * 270 + [100 - (100 - finish) * i / 21 for i in range(1, 22)])
    assert (h.Close / h.Close.shift().rolling(10).max()).min() > 1 - threshold
    event, = drop_events(h, h.index, h.index[-1], threshold)
    assert (event["window_sessions"], event["drop_sessions"]) == (21, 21)
    assert event["drop"] == -100 * threshold
    assert event["reference"] == 100.
    assert event["near_reference_sessions"] == 252
    assert event["peak_day"] == h.index[-22].date().isoformat()
    median = pre_drop_median(h.Close, h.index, event["peak_day"])
    lead = dict(event, ticker="TEST", cap=1e10, key="TEST@" + event["day"],
                latest_day=event["day"], latest_close=finish,
                stable_reference=median, latest_reference=100.)
    if threshold == .15:
        assert not drop_events(h, h.index, h.index[0])
        assert watchlist_batch([lead], event["day"])[0]["ticker"] == "TEST"
        assert not early_batch({"watch": {"test": lead}}, event["day"])
    else:
        assert early_batch({"watch": {"test": lead}}, event["day"]) == [lead]
    assert "over 21 trading sessions" in brief_company(lead)


def test_one_episode_when_a_slide_accelerates_then_rearms_after_recovery():
    h = history([100.] * 63 + [100. - 1.5 * i for i in range(1, 21)] + [50., 49., 100., 65.])
    first, second = drop_events(h, h.index, h.index[0])
    assert (first["window_sessions"], first["drop_sessions"]) == (21, 20)
    assert (second["window_sessions"], second["drop_sessions"]) == (10, 1)
    assert drop_events(h, h.index, h.index[-4]) == [second]
    assert second["day"] == h.index[-1].date().isoformat()


def test_monthly_crossing_requires_complete_adjusted_history():
    h = history([100.] * 63 + [100. - 1.5 * i for i in range(1, 21)])
    assert not drop_events(h.drop(h.index[-17]), h.index, h.index[0])
    assert not drop_events(h.iloc[:-1], h.index[:-1], h.index[0])
    # A cash distribution explains the final move across the threshold.
    h["Dividends"] = 0.
    h.loc[h.index[-1], "Dividends"] = 5.
    assert not drop_events(h, h.index, h.index[0])


def test_no_monthly_signal_just_because_a_longer_window_becomes_available():
    h = history([100. - 1.5 * i for i in range(22)])
    assert not drop_events(h, h.index, h.index[0])
