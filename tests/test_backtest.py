"""Ricostruzione point-in-time e motore di backtest, con dati sintetici (nessun DB)."""
from datetime import date

import pytest

from vit import backtest, history
from vit.history import TickerHistory
from vit.models import CompanyData
from vit.strategies import Limits, Strategy, equal_weights, let_run, score_weights


def make_history(splits=()):
    """Tre esercizi in campi standard; il 2021 viene corretto nel 2023 (seconda versione)."""
    fy = [date(2019, 12, 31), date(2020, 12, 31), date(2021, 12, 31)]
    versions = {}
    for i, e in enumerate(fy):
        filed = date(e.year + 1, 2, 20)
        versions[e] = [(filed, {"ricavi": 1000.0 + 100 * i, "utile_netto": 100.0 + 10 * i,
                                "azioni_medie_diluite": 50.0, "patrimonio_netto": 500.0})]
    versions[fy[2]][0][1]["utile_netto"] = 120.0
    versions[fy[2]].append((date(2023, 3, 1), versions[fy[2]][0][1] | {"utile_netto": 90.0}))
    days = [date(2019, 1, 1), date(2022, 1, 3), date(2022, 6, 30), date(2023, 6, 30)]
    return TickerHistory(
        ticker="TST", name="Test", sector="Industrials", industry=None, country="US", currency="USD",
        versions=versions, fy_ends=[(e, date(e.year + 1, 2, 20)) for e in fy],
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


def test_statements_converted_to_quote_currency():
    h = make_history()
    h.fx = 2.0  # bilancio in un'altra valuta
    y = h.years_as_of(date(2022, 6, 30), 5)[-1]
    assert y.revenue == 2400.0 and y.diluted_shares == 50.0  # le azioni non si convertono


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


def fake_dataset():
    cfg = backtest.Config(start=date(2020, 1, 1), end=date(2021, 1, 1), t2_years=0.5, cost=0.01)
    dates = backtest.quarter_dates(cfg.start, cfg.end)
    snaps = [CompanyData(ticker=t, name=t, currency="USD", price=1, shares_outstanding=1) for t in "AB"]
    ds = backtest.Dataset(name="test", start=cfg.start, end=cfg.end, t1_years=5, benchmark="SPY", dates=dates,
                          snapshots={d: snaps for d in dates}, returns={d: {"A": 0.10, "B": -0.05} for d in dates},
                          bench={d: 0.02 for d in dates}, members={d: 4 for d in dates})
    return ds, cfg


def test_simulate_quarterly_rebalance_costs_and_windows():
    only_a = Strategy("x", "x", "", [], lambda cos, p: [("A", 1.0)])
    ds, cfg = fake_dataset()
    res = backtest.simulate(only_a, {}, ds, cfg, Limits(max_weight=0.5))
    q = res["quarters"]
    assert len(q) == 4
    assert q[0]["return"] == pytest.approx(0.5 * 0.10 - 0.5 * 0.01)  # primo acquisto: costo sul 50% comprato
    assert q[0]["equal_weight"] == pytest.approx(0.025)
    assert q[1]["turnover"] < 0.05  # solo il ribilanciamento della deriva dei prezzi
    m = res["metrics"]
    assert m["windows"]["count"] == 3 and m["windows"]["beat_benchmark_pct"] == 1.0
    assert m["avg_invested"] == 0.5 and m["coverage"] == 0.5  # 2 titoli valutabili su 4 componenti


def test_metrics_recomputed_for_other_t2():
    ds, cfg = fake_dataset()
    res = backtest.simulate(Strategy("x", "x", "", [], lambda cos, p: [("A", 1.0)]), {}, ds, cfg, Limits(max_weight=1))
    assert backtest.metrics(res["quarters"], 1.0)["windows"]["count"] == 1


def test_names_match():
    from vit.sp500 import names_match
    assert names_match("Abercrombie & Fitch", "ABERCROMBIE & FITCH CO /DE/")
    assert names_match("Alcoa", "Alcoa Corp")
    assert not names_match("Anadarko Petroleum", "APOLLO GLOBAL MANAGEMENT")


def test_limits_filters_and_sector_cap():
    def co(t, sector, cap):
        return CompanyData(ticker=t, name=t, currency="USD", price=1, shares_outstanding=1, market_cap=cap * 1e9,
                           sector=sector)
    cos = [co("A", "Energy", 50), co("B", "Technology", 50), co("C", "Technology", 50), co("D", "Technology", 1),
           co("E", "Utilities", 50)]
    s = Strategy("x", "x", "", [], lambda pool, p: [(c.ticker, 1.0) for c in pool])  # ordine di arrivo
    lim = Limits(max_positions=3, max_weight=0.5, max_per_sector=1, min_market_cap=10, exclude_sectors=["Energy"])
    assert s.select(cos, {}, lim) == {"B": 0.5, "E": 0.5}  # A escluso (settore), C (tetto settore), D (capitalizzazione)
    assert set(s.select(cos, {}, Limits(max_positions=2))) == {"A", "B"}


def test_limits_from_dict_sanitizes():
    lim = Limits.from_dict({"max_positions": "12", "max_weight": 5, "exclude_sectors": ["Energy", "Pippo"], "x": 1})
    assert (lim.max_positions, lim.max_weight, lim.exclude_sectors) == (12, 1.0, ["Energy"])


def test_score_weights_proportional_with_cap():
    assert score_weights({"A": 3.0, "B": 1.0}, 0.6) == pytest.approx({"A": 0.6, "B": 0.4})  # eccesso di A va a B
    assert score_weights({"A": 3.0, "B": 1.0}, 0.2) == pytest.approx({"A": 0.2, "B": 0.2})  # pochi titoli: liquidità
    assert score_weights({"A": 2.0, "B": 1.0, "C": 1.0}, 1.0) == pytest.approx({"A": 0.5, "B": 0.25, "C": 0.25})
    assert score_weights({"A": 0.0, "B": 1.0}, 0.5) == {"A": 0.5, "B": 0.5}  # punteggi non validi: pesi uguali


def test_let_run_keeps_holdings_and_funds_new_entries_with_cash():
    target = {"A": 0.25, "B": 0.25, "C": 0.25, "D": 0.25}
    w = let_run(target, {"A": 0.40, "B": 0.30, "X": 0.30})  # X esce, A e B restano al peso raggiunto
    assert w == pytest.approx({"A": 0.40, "B": 0.30, "C": 0.15, "D": 0.15})
    assert let_run({"A": 0.5}, {}) == {"A": 0.5}


def test_simulate_let_run_avoids_trading_held_positions():
    ds, cfg = fake_dataset()
    both = Strategy("x", "x", "", [], lambda cos, p: [("A", 2.0), ("B", 1.0)])
    full = backtest.simulate(both, {}, ds, cfg, Limits(max_weight=0.5))
    run = backtest.simulate(both, {}, ds, cfg, Limits(max_weight=0.5, rebalance="let_run"))
    assert full["quarters"][1]["turnover"] > 0.05      # riporta A e B al 50%
    assert run["quarters"][1]["turnover"] == 0          # nessuna operazione sui titoli già detenuti
    assert run["quarters"][1]["holdings"][0]["weight"] > 0.5  # A (salito) pesa più del 50%
    scored = backtest.simulate(both, {}, ds, cfg, Limits(max_weight=1, weighting="score"))
    assert scored["quarters"][0]["holdings"][0] == {"ticker": "A", "weight": pytest.approx(2 / 3, abs=1e-4), "return": 0.1}


def test_one_share_class_per_company():
    cos = [CompanyData(ticker=t, name=n, currency="USD", price=1, shares_outstanding=1)
           for t, n in (("FOXA", "Fox Corporation"), ("FOX", "Fox Corporation"), ("KO", "Coca-Cola"))]
    s = Strategy("x", "x", "", [], lambda pool, p: [(c.ticker, 1.0) for c in pool])
    assert set(s.select(cos, {}, Limits(max_positions=3))) == {"FOXA", "KO"}
