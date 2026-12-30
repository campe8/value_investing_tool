import pytest

from vit.analysis import Settings, analyze, dcf_value, expected_return, price_for_return
from vit.models import CompanyData, YearData
from vit.portfolio import build_portfolio


def make_company(price=50.0, growth=0.08, sector="Consumer Defensive", ni0=1000.0, years=5) -> CompanyData:
    ys = []
    for i in range(years):
        f = (1 + growth) ** i
        rev = 5000 * f
        ni = ni0 * f
        ys.append(YearData(
            year=2020 + i, revenue=rev, gross_profit=rev * 0.6, operating_income=rev * 0.28, ebit=rev * 0.28,
            net_income=ni, interest_expense=20, pretax_income=ni * 1.25, tax_provision=ni * 0.25,
            diluted_shares=1000 - i * 10, total_assets=8000, current_assets=3000, current_liabilities=1500,
            total_liabilities=3000, total_debt=1000, cash=800, equity=5000, shares=1000 - i * 10,
            operating_cf=ni * 1.2, capex=ni * 0.25, fcf=ni * 0.95, dividends_paid=ni * 0.3, sbc=ni * 0.02,
        ))
    return CompanyData(ticker="TEST", name="Test SpA", currency="EUR", price=price,
                       shares_outstanding=960, market_cap=price * 960, sector=sector, years=ys)


def test_irr_matches_price_for_return():
    s = Settings()
    p = price_for_return(2.0, 0.08, 0.15, s)
    assert abs(expected_return(p, 2.0, 0.08, s) - 0.15) < 1e-6


def test_dcf_increases_with_growth():
    s = Settings()
    assert dcf_value(1.0, 0.10, s) > dcf_value(1.0, 0.02, s)


def test_cheap_quality_company_is_buy():
    r = analyze(make_company(price=12.0))
    assert r["verdict"] == "COMPRA", r["verdict_reason"]
    assert r["metrics"]["margin_of_safety"] > 0.25
    assert r["scores"]["qualita"] >= 65


def test_expensive_quality_company_is_watch():
    r = analyze(make_company(price=200.0))
    assert r["verdict"] == "OSSERVA"
    assert r["metrics"]["buy_below_price"] < 200


def test_loss_making_company_is_avoid():
    co = make_company(price=10.0)
    for y in co.years:
        y.net_income = -100
        y.fcf = -50
    r = analyze(co)
    assert r["verdict"] == "EVITA"


def test_insufficient_data():
    r = analyze(make_company(years=2))
    assert r["verdict"] == "DATI INSUFFICIENTI"


def test_financials_skip_industrial_checks():
    r = analyze(make_company(price=12.0, sector="Financial Services"))
    ids = {c["id"] for c in r["checks"]}
    assert "current_ratio" not in ids and "roa" in ids


def test_portfolio_caps_and_cash():
    results = []
    for i, price in enumerate([10.0, 11.0, 12.0]):
        r = analyze(make_company(price=price))
        r["ticker"] = f"T{i}"
        results.append(r)
    p = build_portfolio(results, 10000, "EUR", lambda a, b: 1.0, max_weight=0.2, max_sector=1.0)
    assert len(p["positions"]) == 3
    assert all(pos["weight"] <= 0.2 + 1e-9 for pos in p["positions"])
    assert p["cash"] >= 10000 * 0.4 - 1e-6


def test_portfolio_sector_cap():
    results = []
    for i, sec in enumerate(["A", "A", "B", "C", "D"]):
        r = analyze(make_company(price=10.0 + i, sector=sec))
        r["ticker"] = f"T{i}"
        results.append(r)
    p = build_portfolio(results, 100000, "EUR", lambda a, b: 1.0, max_weight=0.3, max_sector=0.35)
    sec_a = sum(pos["target_weight"] for pos in p["positions"] if pos["sector"] == "A")
    assert sec_a <= 0.35 + 1e-6


def test_linear_score_both_directions():
    from vit.analysis import linear_score
    assert linear_score(0.19, 0.08, 0.30) == pytest.approx(0.5)
    assert linear_score(0.05, 0.08, 0.30) == 0 and linear_score(0.45, 0.08, 0.30) == 1
    assert linear_score(0.425, 0.70, 0.15) == pytest.approx(0.5)  # "meno è meglio": capex / cassa operativa
    assert linear_score(None, 0, 1) is None


def test_four_quality_areas_and_continuous_scores():
    from vit.analysis import AREAS
    r = analyze(make_company(price=12.0))
    assert set(AREAS) <= set(r["scores"])
    assert all(0 <= r["scores"][a] <= 100 for a in AREAS)
    assert r["scores"]["qualita"] == round(sum(r["scores"][a] for a in AREAS) / 4, 1)
    roe = next(c for c in r["checks"] if c["id"] == "roe")
    assert 0 < roe["score"] < 1  # ROE 20%: tra 8% (0) e 30% (1)
    capex = next(c for c in r["checks"] if c["id"] == "capex_ocf")
    assert capex["category"] == "business" and abs(capex["value"] - 0.25 / 1.2) < 1e-9


def test_area_minimum_blocks_buy():
    co = make_company(price=12.0)
    for y in co.years:
        y.total_debt = 20000  # molto debito
    r = analyze(co)
    assert r["scores"]["debt"] < 50
    assert r["verdict"] == "EVITA" and "livello di indebitamento" in r["verdict_reason"]


def test_negative_equity_moves_roe_weight_to_roic():
    co = make_company(price=12.0)
    for y in co.years:
        y.equity = -100
    r = analyze(co)
    ids = {c["id"]: c for c in r["checks"]}
    assert "roe" not in ids and ids["roic"]["weight"] == 4
    assert ids["debt_equity"]["score"] == 0


def test_debt_payback_uses_gross_debt_over_free_cash_flow():
    from dataclasses import replace

    co = make_company(ni0=1000.0, growth=0.0)  # fcf = 950 ogni anno, debito 1000, cassa 800
    co.years = [replace(y, total_debt=4750.0, cash=10_000.0) for y in co.years]
    ch = next(c for c in analyze(co, Settings())["checks"] if c["id"] == "debt_payback")
    assert ch["value"] == pytest.approx(5.0)  # 4750 / 950: la cassa non si toglie
    assert ch["score"] == pytest.approx((5.0 - 8) / (1 - 8))
    co.years = [replace(y, total_debt=None) for y in co.years]  # nessun debito a bilancio
    ch = next(c for c in analyze(co, Settings())["checks"] if c["id"] == "debt_payback")
    assert ch["value"] == 0.0 and ch["score"] == 1.0
