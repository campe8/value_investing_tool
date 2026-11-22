"""Ricostruzione point-in-time e motore di backtest, con dati sintetici (nessun DB)."""
from datetime import date

import pytest

from vit import backtest, history
from vit.history import TickerHistory, _Versions
from vit.models import CompanyData
from vit.strategies import Param, Strategy, equal_weights


def versions(*pairs):
    v = _Versions()
    for filed, value in pairs:
        v.filed.append(filed)
        v.values.append(value)
    return v


def make_history(splits=()):
    fy = [date(2019, 12, 31), date(2020, 12, 31), date(2021, 12, 31)]
    annual, instant = {}, {}
    for i, e in enumerate(fy):
        filed = date(e.year + 1, 2, 20)
        annual[("Revenues", e)] = versions((filed, 1000.0 + 100 * i))
        annual[("NetIncomeLoss", e)] = versions((filed, 100.0 + 10 * i))
        annual[("WeightedAverageNumberOfDilutedSharesOutstanding", e)] = versions((filed, 50.0))
        instant[("StockholdersEquity", e)] = versions((filed, 500.0))
    # Il 2021 viene corretto nel 2023: prima di allora si deve vedere il valore originale
    annual[("NetIncomeLoss", fy[2])] = versions((date(2022, 2, 20), 120.0), (date(2023, 3, 1), 90.0))
    days = [date(2019, 1, 1), date(2022, 1, 3), date(2022, 6, 30), date(2023, 6, 30)]
    return TickerHistory(
        ticker="TST", name="Test", sector="Industrials", industry=None, country="US",
        annual=annual, instant=instant, fy_ends=[(e, date(e.year + 1, 2, 20)) for e in fy],
        price_dates=days, closes=[10.0, 20.0, 22.0, 25.0], adj_closes=[10.0, 20.0, 22.0, 25.0],
        dividends=[(date(2022, 5, 1), 0.5)], splits=list(splits))


def test_only_filed_statements_are_visible():
    h = make_history()
    assert [y.year for y in h.years_as_of(date(2022, 1, 15), 5)] == [2019, 2020]  # 2021 non ancora depositato
    assert [y.year for y in h.years_as_of(date(2022, 3, 1), 5)] == [2019, 2020, 2021]


def test_restatement_not_visible_before_it_was_filed():
    h = make_history()
    assert h.years_as_of(date(2022, 6, 30), 5)[-1].net_income == 120.0
    assert h.years_as_of(date(2023, 6, 30), 5)[-1].net_income == 90.0


def test_window_t1_limits_years():
    h = make_history()
    assert [y.year for y in h.years_as_of(date(2022, 3, 1), 1.5)] == [2020, 2021]
    assert [y.year for y in h.years_as_of(date(2022, 3, 1), 1.0)] == [2021]


def test_snapshot_price_dividends_and_shares():
    h = make_history()
    co = h.snapshot(date(2022, 7, 1), 5)
    assert co.price == 22.0 and co.dividend_per_share == 0.5
    assert co.shares_outstanding == 50.0 and co.market_cap == 1100.0


def test_split_after_filing_rescales_shares():
    h = make_history(splits=[(date(2022, 4, 1), 2.0)])  # split 2:1 dopo il deposito del bilancio 2021
    assert h.years_as_of(date(2022, 6, 30), 5)[-1].diluted_shares == 100.0


def test_inconsistent_share_count_is_rejected():
    h = make_history()
    h.share_ratio = 1e-4  # azioni di un'altra classe: capitalizzazione assurda
    assert h.snapshot(date(2022, 7, 1), 5) is None


def test_no_snapshot_without_recent_price():
    assert make_history().snapshot(date(2018, 6, 1), 5) is None


def test_quarter_dates_and_rating():
    assert backtest.quarter_dates(date(2020, 2, 15), date(2020, 12, 31)) == [
        date(2020, 4, 1), date(2020, 7, 1), date(2020, 10, 1)]
    assert [backtest.rating(r) for r in (0.05, 0.10, 0.17, 0.25)] == ["scarso", "buono", "ottimo", "eccellente"]
    assert backtest._annualized([0.1] * 4) == pytest.approx(1.1 ** 4 - 1)
    assert backtest._max_drawdown([0.1, -0.5, 0.2]) == pytest.approx(-0.5)


def test_equal_weights_keep_cash_when_few():
    assert equal_weights(["A", "B"], 0.2) == {"A": 0.2, "B": 0.2}
    assert equal_weights(["A", "B", "C", "D", "E", "F"], 0.2) == pytest.approx({t: 1 / 6 for t in "ABCDEF"})


class FakeUniverse:
    def __init__(self):
        self.cfg = backtest.Config(start=date(2020, 1, 1), end=date(2021, 1, 1), t2_years=0.5, cost=0.01)
        self.dates = backtest.quarter_dates(self.cfg.start, self.cfg.end)
        self.rets = {"A": 0.10, "B": -0.05}

    def snapshots(self, d):
        return [CompanyData(ticker=t, name=t, currency="USD", price=1, shares_outstanding=1) for t in self.rets]

    def total_return(self, t, d0, d1):
        return self.rets[t]

    def bench_return(self, d0, d1):
        return 0.02


def test_simulate_quarterly_rebalance_costs_and_windows():
    only_a = Strategy("x", "x", "", [Param("w", "", 0.5, 0, 1, 0.1)], lambda cos, p: {"A": p["w"]})
    res = backtest.simulate(only_a, {"w": 0.5}, FakeUniverse())
    q = res["quarters"]
    assert len(q) == 4
    assert q[0]["return"] == pytest.approx(0.5 * 0.10 - 0.5 * 0.01)  # primo acquisto: costo sul 50% comprato
    assert q[0]["equal_weight"] == pytest.approx(0.025)
    assert q[1]["turnover"] < 0.05  # solo il ribilanciamento della deriva dei prezzi
    m = res["metrics"]
    assert m["windows"]["count"] == 3 and m["windows"]["beat_benchmark_pct"] == 1.0
    assert m["avg_invested"] == 0.5
