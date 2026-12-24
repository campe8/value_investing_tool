from datetime import date
from types import SimpleNamespace

from tests.test_analysis import make_company
from vit import focus


def _ds():
    d1, d2, d3 = date(2020, 1, 1), date(2020, 4, 1), date(2020, 7, 1)
    a, b = make_company(price=12.0), make_company(price=200.0)
    b.ticker = "EXP"
    return SimpleNamespace(dates=[d1, d2, d3], snapshots={d1: [a, b], d2: [a], d3: []})


def test_build_table_params_and_indicators():
    t = focus.build(_ds())
    assert t.dates == [date(2020, 1, 1), date(2020, 4, 1)]  # l'ultima data chiude l'ultimo trimestre
    assert t.params[date(2020, 1, 1)].shape == (2, 6)
    ids = [i["id"] for i in t.indicators]
    assert "roe" in ids and "capex_ocf" in ids and "current_ratio" in ids
    ov = focus.overview(t)
    assert [p["key"] for p in ov["params"]] == ["business", "earnings", "debt", "balance", "margin", "expected"]
    assert ov["params"][0]["default"] == 60


def test_company_history_and_nearest_date():
    t = focus.build(_ds())
    h = focus.company(t, "TEST")
    assert [x["d"] for x in h] == ["2020-01-01", "2020-04-01"]
    assert len(h[0]["p"]) == 6 and len(h[0]["v"]) == len(t.indicators)
    assert [x["d"] for x in focus.company(t, "EXP")] == ["2020-01-01"]
    assert focus.company(t, "NONE") == []
    assert focus.nearest(t, date(2020, 5, 15)) == date(2020, 4, 1)
    assert focus.nearest(t, None) == date(2020, 4, 1)
    rows = focus.at_date(t, date(2020, 1, 1), {"TEST": "Test SpA"})["rows"]
    assert rows[0]["n"] == "Test SpA" and rows[0]["ok"] is True
