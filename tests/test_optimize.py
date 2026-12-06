"""Ottimizzazione dei parametri: spazio di ricerca, separazione addestramento/verifica, criteri."""
import random
from datetime import date

import pytest

from vit import optimize


def test_param_values_inclusive_and_rounded():
    assert optimize.param_values(0.08, 0.20, 0.04) == [0.08, 0.12, 0.16, 0.2]
    assert optimize.param_values(50, 80, 10) == [50, 60, 70, 80]
    assert optimize.param_values(5, 5, 1) == [5]
    with pytest.raises(ValueError):
        optimize.param_values(1, 0, 1)
    with pytest.raises(ValueError):
        optimize.param_values(0, 100, 1)  # troppi valori


def test_grid_exhaustive_or_sampled():
    values = {"a": [1, 2, 3], "b": [10, 20]}
    assert optimize.grid_size(values) == 6
    all_combos = optimize.initial_combos(values, 100, random.Random(1))
    assert len(all_combos) == 6 and {"a": 3, "b": 20} in all_combos
    sample = optimize.initial_combos(values, 4, random.Random(1))
    assert len(sample) == 4 and len({tuple(sorted(c.items())) for c in sample}) == 4  # nessun doppione


def test_neighbours_one_step_one_param():
    values = {"a": [1, 2, 3], "b": [10, 20]}
    nb = optimize.neighbours({"a": 2, "b": 10}, values)
    assert sorted(map(lambda c: (c["a"], c["b"]), nb)) == [(1, 10), (2, 20), (3, 10)]


def test_split_date_on_quarter():
    d = optimize.split_date(date(2012, 1, 1), date(2022, 1, 1), 0.7)
    assert d == date(2019, 1, 1)
    assert optimize.split_date(date(2012, 1, 1), date(2013, 1, 1), 0.9) == date(2012, 10, 1)


def quarters(rets, start_year=2015):
    out = []
    for i, r in enumerate(rets):
        y, q = start_year + i // 4, i % 4
        out.append({"date": f"{y}-{q * 3 + 1:02d}-01", "return": r, "benchmark": 0.02, "equal_weight": 0.02,
                    "invested": 1.0, "turnover": 0.0, "evaluated": 10, "members": 10, "holdings": []})
    return out


def test_summary_and_objectives():
    s = optimize.summary(quarters([0.05] * 8), 1)
    assert s["quarters"] == 8 and s["windows"] == 5
    assert s["window_median"] == pytest.approx(1.05 ** 4 - 1)
    assert s["beat_pct"] == 1.0 and s["max_drawdown"] == 0
    assert optimize.objective_value(s, "window_median") == s["window_median"]
    assert optimize.objective_value(s, "annual_return") == s["annual_return"]
    assert optimize.objective_value(s, "calmar") == pytest.approx(s["annual_return"] / 0.05)  # perdita minima 5%
    assert optimize.objective_value(optimize.summary([], 1), "window_median") is None
    short = optimize.summary(quarters([0.05] * 2), 1)  # periodo più corto di T2: si usa il rendimento annuo
    assert short["window_median"] is None and optimize.objective_value(short, "window_median") == short["annual_return"]


def test_spec_validation():
    from vit import backtest
    from vit.strategies import Limits

    cfg = backtest.Config(start=date(2012, 1, 1), end=date(2020, 1, 1))
    spec = optimize.Spec("giudizio_tool", {}, {"target_return": {"min": 0.1, "max": 0.2, "step": 0.05}}, Limits(), cfg)
    assert spec.values == {"target_return": [0.1, 0.15, 0.2]}
    with pytest.raises(ValueError):
        optimize.Spec("giudizio_tool", {}, {"pippo": {"min": 1, "max": 2, "step": 1}}, Limits(), cfg)
    with pytest.raises(ValueError):
        optimize.Spec("giudizio_tool", {}, {}, Limits(), cfg, objective="boh")
    with pytest.raises(ValueError):
        optimize.Spec("giudizio_tool", {}, {}, Limits(), cfg, train_fraction=0.95)


def test_strategy_search_validation():
    from fastapi import HTTPException

    from vit.main import StrategyIn

    base = {"name": "x", "t1_years": 5, "t2_years": 3, "start_date": "2012-01-01", "end_date": "2020-01-01"}
    assert StrategyIn(**base).validated()["search"] is None  # tutti i parametri fissi
    assert StrategyIn(**base, search={"ranges": {}}).validated()["search"] is None
    ok = StrategyIn(**base, search={"ranges": {"target_return": {"min": 0.1, "max": 0.2, "step": 0.05}}}).validated()
    assert ok["search"]["ranges"]["target_return"]["step"] == 0.05
    with pytest.raises(HTTPException):  # intervallo non valido
        StrategyIn(**base, search={"ranges": {"target_return": {"min": 0.3, "max": 0.2, "step": 0.05}}}).validated()
