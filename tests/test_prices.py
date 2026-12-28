"""Aggiornamento dello storico prezzi: DB finto e fornitore finto (nessuna rete)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from vit import data_provider as dp
from vit import db


def bar(d, close, adj=None, dividend=None, split=None):
    return {"date": d, "open": close, "high": close, "low": close, "close": close,
            "adj_close": close if adj is None else adj, "volume": 100, "dividend": dividend, "split": split}


def series(start, n, price=10.0):
    return [bar(start + timedelta(days=i), price + i) for i in range(n)]


class FakeDB:
    def __init__(self):
        self.company = {"ticker": "TEST", "prices_updated_at": None}
        self.prices: dict[date, dict] = {}
        self.saves = []

    def get_company(self, t):
        return dict(self.company)

    def last_price_date(self, t):
        return max(self.prices) if self.prices else None

    def get_prices(self, t, start=None, end=None, interval="1d"):
        return [dict(v) for d, v in sorted(self.prices.items()) if (start is None or d >= start)]

    def save_prices(self, t, rows, full):
        self.saves.append(("full" if full else "incr", len(rows)))
        if full:
            self.prices = {}
        elif rows:
            first = min(r["date"] for r in rows)
            self.prices = {d: v for d, v in self.prices.items() if d < first}
        self.prices.update({r["date"]: dict(r) for r in rows})
        self.company["prices_updated_at"] = datetime.now(timezone.utc)

    def expire(self):
        self.company["prices_updated_at"] -= timedelta(days=2)


D0 = date(2024, 1, 1)


@pytest.fixture
def env(monkeypatch):
    fake = FakeDB()
    for name in ("get_company", "last_price_date", "get_prices", "save_prices"):
        monkeypatch.setattr(db, name, getattr(fake, name))
    yahoo = {"rows": series(D0, 30)}
    calls = []

    def download(ticker, start=None):
        calls.append(start)
        return [dict(r) for r in yahoo["rows"] if start is None or r["date"] >= start]

    monkeypatch.setattr(dp, "_download_prices", download)
    return fake, yahoo, calls


def test_first_download_is_full(env):
    fake, _, calls = env
    assert dp.update_prices("test") == "full"
    assert calls == [None] and len(fake.prices) == 30


def test_not_stale_does_nothing(env):
    _, _, calls = env
    dp.update_prices("TEST")
    assert dp.update_prices("TEST") == "unchanged"
    assert calls == [None]


def test_incremental_adds_new_days(env):
    fake, yahoo, calls = env
    dp.update_prices("TEST")
    fake.expire()
    yahoo["rows"] = series(D0, 35)
    assert dp.update_prices("TEST") == "incremental"
    assert calls[1] == D0 + timedelta(days=29 - dp.PRICES_OVERLAP_DAYS)
    assert len(fake.prices) == 35 and fake.saves[-1][0] == "incr"


def test_last_day_partial_session_is_not_a_restatement(env):
    fake, yahoo, _ = env
    dp.update_prices("TEST")
    fake.expire()
    rows = series(D0, 31)
    rows[29] = bar(rows[29]["date"], 99.0)  # l'ultimo giorno salvato era una seduta in corso
    yahoo["rows"] = rows
    assert dp.update_prices("TEST") == "incremental"
    assert fake.prices[rows[29]["date"]]["close"] == 99.0


def test_restated_history_triggers_full_download(env):
    fake, yahoo, _ = env
    dp.update_prices("TEST")
    fake.expire()
    yahoo["rows"] = [dict(r, adj_close=r["adj_close"] * 0.98) for r in series(D0, 31)]  # serie rettificata
    assert dp.update_prices("TEST") == "full"
    assert fake.prices[D0]["adj_close"] == pytest.approx(10.0 * 0.98)


def test_new_dividend_triggers_full_download(env):
    fake, yahoo, _ = env
    dp.update_prices("TEST")
    fake.expire()
    rows = series(D0, 31)
    rows[30] = bar(rows[30]["date"], 40.0, dividend=0.5)
    yahoo["rows"] = rows
    assert dp.update_prices("TEST") == "full"


def test_already_saved_dividend_does_not_retrigger(env):
    fake, yahoo, _ = env
    rows = series(D0, 30)
    rows[25] = bar(rows[25]["date"], 35.0, dividend=0.5)
    yahoo["rows"] = rows
    dp.update_prices("TEST")
    fake.expire()
    yahoo["rows"] = rows + series(D0 + timedelta(days=30), 2, 40.0)
    assert dp.update_prices("TEST") == "incremental"


def test_provider_down_keeps_saved_data(env, monkeypatch):
    fake, _, _ = env
    dp.update_prices("TEST")
    fake.expire()

    def fail(ticker, start=None):
        raise dp.DataError("rete assente")

    monkeypatch.setattr(dp, "_download_prices", fail)
    with pytest.raises(dp.DataError):
        dp.update_prices("TEST")  # il batch segnala l'errore
    assert len(db.get_prices("TEST")) == 30  # e i dati salvati restano
