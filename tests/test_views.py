from vit import db, views


def test_labels():
    assert views.label_for("NetPPEPurchaseAndSale") == "Net PPE Purchase And Sale"
    assert views.label_for("EBITDA") == "EBITDA"
    assert views.label_for("OtherGandA") == "Other G&A"


def test_item_kinds():
    assert views.kind_for("total_revenue") == "money"
    assert views.kind_for("diluted_eps") == "per_share"
    assert views.kind_for("diluted_extraordinary") == "per_share"
    assert views.kind_for("diluted_ni_availto_com_stockholders") == "money"
    assert views.kind_for("diluted_average_shares") == "shares"
    assert views.kind_for("share_issued") == "shares"
    assert views.kind_for("tax_rate_for_calcs") == "pct"
    assert views.kind_for("repurchase_of_capital_stock") == "money"


def test_statements_view_hides_empty_items_and_orders_years(monkeypatch):
    monkeypatch.setattr(db, "get_yahoo_statements", lambda t, with_period_end=True: {
        "yahoo_conto_economico": {2023: {"total_revenue": 1.0}, 2024: {"total_revenue": 2.0, "ebitda": 5.0}},
        "yahoo_stato_patrimoniale": {}, "yahoo_cash_flow": {2024: {"voce_nuova": 3.0}},
    })
    v = views.statements_view("X", "yahoo")
    assert v["years"] == [2023, 2024]
    ce = v["sections"][0]
    assert [r["key"] for r in ce["rows"]] == ["total_revenue", "ebitda"]  # ordine Yahoo
    assert ce["rows"][1]["values"] == {"2023": None, "2024": 5.0}
    assert v["sections"][1]["rows"] == []
    assert v["sections"][2]["rows"][0]["label"] == "Voce Nuova"  # voce fuori catalogo


def test_sec_statements_view(monkeypatch):
    monkeypatch.setattr(db, "get_sec_statements", lambda t: {
        "sec_conto_economico": {2010: {"net_income_loss": 5.0, "earnings_per_share_diluted": 1.2}},
        "sec_stato_patrimoniale": {2010: {"assets": 9.0}}, "sec_cash_flow": {},
    })
    v = views.statements_view("X", "sec_voci")  # voci US-GAAP originali
    ce = {r["key"]: r for r in v["sections"][0]["rows"]}
    assert v["years"] == [2010] and v["sections"][0]["title"] == "Conto economico"
    assert ce["net_income_loss"]["label"] == "Net Income" and ce["net_income_loss"]["key_item"]
    assert ce["earnings_per_share_diluted"]["kind"] == "per_share"



def test_standard_statements_view(monkeypatch):
    from datetime import date

    from vit import bilanci

    monkeypatch.setattr(bilanci, "latest", lambda t: [
        bilanci.Version(date(2010, 12, 31), date(2011, 2, 1), "sec", "USD", {"utile_netto": 5.0, "totale_attivo": 9.0},
                        {"utile_netto": "NetIncomeLoss", "totale_attivo": "Assets"})])
    v = views.statements_view("X", "standard")
    ce = {r["key"]: r for r in v["sections"][0]["rows"]}
    sp = {r["key"]: r for r in v["sections"][1]["rows"]}
    assert v["years"] == [2010] and v["origin"] == ["SEC EDGAR"] and v["currency"] == "USD"
    assert ce["utile_netto"]["values"] == {"2010": 5.0}
    assert ce["utile_netto"]["sources"] == {"2010": "SEC EDGAR: NetIncomeLoss"}
    assert sp["totale_attivo"]["values"] == {"2010": 9.0} and "debito_totale" not in sp
