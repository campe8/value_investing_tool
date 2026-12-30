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
    """La vista restituisce le righe del DB così come sono, nell'ordine di voci_bilancio."""
    from datetime import date

    from vit import sec_standard

    row = {"period_end": date(2010, 12, 31), "filed": date(2011, 2, 1), "fiscal_year": 2010, "source": "sec",
           "currency": "USD"}
    data = {"conto_economico": [{**row, "utile_netto": 5.0, "costo_venduto": -3.0,
                                 "fonti": {"utile_netto": "NetIncomeLoss"}}],
            "stato_patrimoniale": [{**row, "totale_attivo": 9.0, "fonti": {"totale_attivo": "Assets"}}],
            "cash_flow": [{**row, "fonti": {}}]}
    for t, rows in data.items():  # colonne assenti = vuote
        for r in rows:
            for f in sec_standard.SECTIONS[t][1]:
                r.setdefault(f.key, None)
    monkeypatch.setattr(views.db, "get_standard_latest", lambda t: data)
    monkeypatch.setattr(views.db, "get_catalogue", lambda: sec_standard.catalogue())
    v = views.statements_view("X", "standard")
    ce = {r["key"]: r for r in v["sections"][0]["rows"] if "key" in r}
    assert v["years"] == [2010] and v["origin"] == ["SEC EDGAR"] and v["currency"] == "USD"
    assert ce["utile_netto"]["values"] == {"2010": 5.0} and ce["costo_venduto"]["values"] == {"2010": -3.0}
    assert ce["utile_netto"]["sources"] == {"2010": "SEC EDGAR: NetIncomeLoss"}
    assert v["sections"][0]["rows"][0] == {"header": "Ricavi e margine lordo", "level": 1}
    assert ce["utile_netto"]["role"] == "totale"


def test_prospetti_cover_every_field_once():
    from vit import sec_standard

    keys = [k for _t, rows in sec_standard.PROSPETTI.values() for role, k in rows if role not in sec_standard.HEADERS]
    assert sorted(keys) == sorted(f.key for f in sec_standard.FIELDS)


def test_derived_rows_make_columns_add_up():
    """Nel DB: costi e uscite negativi, e in ogni gruppo voci + riga "Altre ..." = totale."""
    from vit import sec_standard

    tags = {"NetIncomeLoss": 100.0, "ProfitLoss": 104.0, "DepreciationDepletionAndAmortization": 30.0,
            "ShareBasedCompensation": 10.0, "NetCashProvidedByUsedInOperatingActivities": 150.0,
            "PaymentsToAcquirePropertyPlantAndEquipment": 40.0, "NetCashProvidedByUsedInInvestingActivities": -55.0,
            "Revenues": 1000.0, "CostOfRevenue": 600.0, "SellingGeneralAndAdministrativeExpense": 150.0,
            "OperatingIncomeLoss": 200.0, "AssetsCurrent": 300.0, "CashAndCashEquivalentsAtCarryingValue": 120.0,
            "Assets": 1000.0, "InventoryNet": 50.0}
    v, src = sec_standard.standardize(tags.get)
    assert v["capex"] == -40.0 and v["costo_venduto"] == -600.0
    assert v["utile_netto_cf"] + v["ammortamenti"] + v["compensi_in_azioni"] + v["altre_rettifiche"] == 150.0
    assert v["capex"] + v["altri_investimenti"] == -55.0
    assert "altre_voci_lordo" not in v  # differenza nulla: campo vuoto
    assert v["utile_lordo"] + v["spese_generali"] + v["altri_costi_operativi"] == 200.0
    assert v["attivo_non_corrente"] == 700.0 and v["altre_attivita_correnti"] == 130.0
    assert src["altre_rettifiche"].startswith("calcolato")
