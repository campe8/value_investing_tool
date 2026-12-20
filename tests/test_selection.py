"""Selezione al trimestre: scelta della data e validazione della strategia."""
from datetime import date

import pytest

from vit import selection


def test_nearest_date_on_rebalance_dates():
    dates = [date(2020, 1, 1), date(2020, 4, 1), date(2020, 7, 1), date(2020, 10, 1)]
    assert selection.nearest_date(dates, None) == date(2020, 7, 1)  # l'ultima chiude solo il trimestre
    assert selection.nearest_date(dates, date(2020, 5, 15)) == date(2020, 4, 1)
    assert selection.nearest_date(dates, date(2019, 1, 1)) == date(2020, 1, 1)
    assert selection.nearest_date(dates, date(2030, 1, 1)) == date(2020, 7, 1)
    with pytest.raises(ValueError):
        selection.nearest_date([date(2020, 1, 1)], None)


def test_settings_for_tool_verdict_only():
    params, s = selection.settings_for("giudizio_tool", {"min_business": 55, "discount_rate": 0.09})
    assert params["min_business"] == 55 and s.min_business == 55 and s.target_return == 0.15
    assert "discount_rate" not in params and s.discount_rate == 0.10  # parametro eliminato: valore fisso
    with pytest.raises(ValueError):
        selection.settings_for("altra", {})
