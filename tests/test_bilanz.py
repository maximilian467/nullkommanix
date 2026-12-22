"""Rechnen, Fehler erkennen, XBRL und Umschlag."""

import os
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from ebilanz import ansicht
from ebilanz.berechnung import rechnen, zuordenbar
from ebilanz.modell import Gesellschafter
from ebilanz.xbrl import instanz, umschlag
from tests.firmen import ALLE, SONDERFAELLE, gmbh, kg, konto

HEUTE = date(2028, 6, 1)
JAHRE = {"6.9": 2025, "6.10": 2027}
FAELLE = {**ALLE, **SONDERFAELLE}


def _firma(name, version):
    j = JAHRE[version]
    beginn = f"{j}-07-01" if name == "gmbh_gegruendet" else f"{j}-01-01"
    return FAELLE[name](beginn, f"{j}-12-31")


@pytest.mark.parametrize("version", JAHRE)
@pytest.mark.parametrize("name", FAELLE)
def test_rechnung_geht_auf(tax, name, version):
    e = rechnen(_firma(name, version), tax[version], HEUTE)
    assert not e.fehler, [m.text for m in e.fehler]
    assert e.werte["bs.ass"] == e.werte["bs.eqLiab"]
    assert e.werte["BVV.profitLoss"] == e.werte["is.netIncome"]


def test_bekannte_zahlen(tax):
    """Von Hand nachgerechnet: 40.000 vor Steuern, 12.000 Steuern der GmbH, 2.000 GewSt sonst."""
    werte = {n: rechnen(_firma(n, "6.9"), tax["6.9"], HEUTE).werte for n in FAELLE}
    assert werte["gmbh"]["is.netIncome"] == 2800000 and werte["gmbh"]["bs.ass"] == 7800000
    assert werte["gmbh_ukv"]["is.netIncome"] == 2800000
    assert werte["einzelunternehmen"]["is.netIncome"] == 3800000
    # 38.000 + 2.000 GewSt + 123,45 - 5.000 Investitionsabzugsbetrag
    assert werte["einzelunternehmen"]["fpl"] == 3512345
    # Fehlbetrag 7.000 zusätzlich auf der Aktivseite
    assert werte["gmbh_ueberschuldet"]["bs.ass.deficitNotCoveredByCapital"] == 700000
    assert werte["gmbh_ueberschuldet"]["bs.ass"] == 8500000


def _fehlertexte(projekt, tax):
    return " ".join(m.text for m in rechnen(projekt, tax["6.9"], HEUTE).fehler)


def test_erkennt_fehlendes_konto(tax):
    p = ALLE["gmbh"]()
    p.konten.pop(3)
    assert _fehlertexte(p, tax)


def test_erkennt_falsches_vorjahr(tax):
    p = ALLE["gmbh"]()
    p.abschluss.betriebsvermoegen_vorjahr += 1
    assert "0,01" in _fehlertexte(p, tax)


def test_erkennt_falschen_anlagenspiegel(tax):
    p = ALLE["gmbh"]()
    p.anlagen[0].zugang += 100
    e = rechnen(p, tax["6.9"], HEUTE)
    assert any(m.ort == "anlagen" and m.art in ("fehler", "warnung") for m in e.meldungen)


def test_erkennt_offene_zuordnung_und_falsche_ergebnisanteile(tax):
    p = ALLE["gmbh"]()
    p.konten[0].position = ""
    assert "0320" in _fehlertexte(p, tax)
    p = ALLE["gmbh-co-kg"]()
    p.gesellschafter[1].ergebnisanteil -= 1
    assert _fehlertexte(p, tax)


def _meldungen(projekt, tax, art, heute=HEUTE):
    return [m.text for m in rechnen(projekt, tax["6.9"], heute).meldungen if m.art == art]


def _gewinn(tax, konten, **korrekturen):
    """Einzelunternehmen mit zusätzlichen Konten gegen die Bank; Warnungen zum steuerlichen Gewinn und der Gewinn selbst."""
    p = ALLE["einzelunternehmen"]()
    p.konten += [konto(nummer, "Zusatz", euro, position) for nummer, euro, position in konten]
    next(k for k in p.konten if k.nummer == "1200").saldo -= round(sum(e for _, e, _ in konten) * 100)
    p.gewinnermittlung = korrekturen
    e = rechnen(p, tax["6.9"], HEUTE)
    assert not e.fehler, [m.text for m in e.fehler]
    return [m.text for m in e.meldungen if m.ort == "gewinn"], e.werte["fpl"]


GEWST, AUSGABEN = "fpl.additions.tradeTaxEStG4_5b", "fpl.additions.nonDeductableExpEStG4_5EStG4_7"
BEWIRTUNG = "is.netIncome.regular.operatingTC.otherCost.limitedDeductible.entertainment.nonDeductible"


def test_nicht_abziehbare_ausgaben_werden_angemahnt(tax):
    zeilen = [("4654", 3000, BEWIRTUNG), ("2281", 1500, "is.netIncome.tax.prevPeriodPaid")]
    texte, _ = _gewinn(tax, zeilen, **{GEWST: 200000})
    assert len(texte) == 2 and "3.500,00 € Gewerbesteuer" in texte[0] and "3.000,00 € nicht abziehbare" in texte[1]
    texte, gewinn = _gewinn(tax, zeilen, **{GEWST: 350000, AUSGABEN: 310000})  # mehr steht auf anderen Konten
    assert not texte and gewinn == 3800000 - 450000 + 350000 + 310000


def test_vorzeichen_der_korrekturen(tax):
    iab = "fpl.deductions.InvestmentDeductionEStG7g.currYear"
    assert "wirkt dadurch umgekehrt" in _gewinn(tax, [], **{GEWST: 200000, iab: -500000})[0][0]
    # Erstattung: Hier ist das Minus richtig, ohne Minus zählte sie doppelt.
    erstattung = [("4321", -2500, "is.netIncome.tax.gewst")]
    assert not _gewinn(tax, erstattung, **{GEWST: -50000})[0]
    assert "-500,00" in _gewinn(tax, erstattung, **{GEWST: 50000})[0][0]


def test_gesellschafter_der_gmbh_werden_geprueft(tax):
    p = ALLE["gmbh"]()
    p.gesellschafter[0].steuer_id = "12345678901"
    p.gesellschafter[0].rechtsform = "GMBH"
    p.gesellschafter[0].anteil_zaehler = "100 %"
    assert len(_meldungen(p, tax, "fehler")) == 3
    p.gesellschafter[0] = Gesellschafter("1", name="Muster")  # die Kennung ist hier freiwillig
    assert not _meldungen(p, tax, "fehler")


def test_stammdaten_mit_falschen_werten(tax):
    p = ALLE["einzelunternehmen"]()
    p.unternehmen.einkunftsart = "Gewerbebetrieb"
    p.unternehmen.land = "Bayern"
    assert "Einkunftsart auswählen" in _fehlertexte(p, tax) and "nicht das Bundesland Bayern" in _fehlertexte(p, tax)
    p = ALLE["einzelunternehmen"]()
    p.unternehmen.rechtsform = "FB"
    assert any("Einkunftsart" in t for t in _meldungen(p, tax, "warnung"))
    p.unternehmen.einkunftsart = "selfEmployment"
    assert not any("Einkunftsart" in t for t in _meldungen(p, tax, "warnung"))


@pytest.mark.parametrize(
    "beginn, ende, zu_lang",
    [
        ("2025-01-01", "2025-12-31", False), ("2025-01-01", "2026-01-01", True), ("2025-07-01", "2026-07-01", True),
        ("2027-07-01", "2028-06-30", False), ("2028-02-29", "2029-02-28", False), ("2028-02-29", "2029-03-01", True),
    ],
)  # fmt: skip
def test_hoechstens_zwoelf_monate(tax, beginn, ende, zu_lang):
    assert ("zwölf Monate" in " ".join(_meldungen(ALLE["gmbh"](beginn, ende), tax, "fehler"))) == zu_lang


def test_einzahlung_in_die_gemeinsame_ruecklage(tax):
    p = ALLE["gmbh-co-kg"]()
    ruecklage = next(n for n in zuordenbar(tax["6.9"], "PG", "GKV") if n.endswith("reservesPartnership"))
    p.konten.append(konto("0940", "Gemeinsame Rücklage", -10000, ruecklage))
    next(k for k in p.konten if k.nummer == "1200").saldo += 1000000
    assert "10.000,00" in _fehlertexte(p, tax)
    p.abschluss.einlagen = 1000000
    e = rechnen(p, tax["6.9"], HEUTE)
    assert not e.fehler and e.werte["BVV.profitLoss.contribution"] == 1300000


def test_anlagenspiegel_ohne_minus(tax):
    p = gmbh()
    zeile = next(a for a in p.anlagen if a.zugang)
    zeile.zugang, zeile.abgang = 0, -zeile.zugang  # rechnerisch gleich, trotzdem falsch
    meldungen = [m.text for m in rechnen(p, tax["6.9"]).fehler]
    assert len(meldungen) == 1 and "ohne Minus" in meldungen[0] and "abgang" in meldungen[0]


def test_vergessener_abgang_faellt_auf(tax):
    """Eine im Jahr verkaufte Anlage hat den Buchwert 0 und fehlt deshalb leicht."""
    p = gmbh()
    warnungen = lambda: [m.text for m in rechnen(p, tax["6.9"]).meldungen if "in der GuV" in m.text]  # noqa: E731
    assert not warnungen()
    zeile = next(a for a in p.anlagen if a.afa_planmaessig)
    zeile.afa_planmaessig, zeile.afa_beginn = zeile.afa_planmaessig - 100, zeile.afa_beginn + 100
    assert len(warnungen()) == 1 and "Abschreibungen des Jahres" in warnungen()[0]
    p = gmbh()
    tan = "is.netIncome.regular.operatingTC.otherOpRevenue.disposFixAss"
    p.konten += [konto("2315", "Restbuchwert", 30, f"{tan}.bookValue.tan"), konto("8820", "Verkauf", -30, f"{tan}.sale.tan")]
    assert len(warnungen()) == 1 and "Restbuchwerte der Abgänge" in warnungen()[0]


def test_negativer_einkauf_und_gesellschafterdarlehen(tax):
    p = gmbh()
    material = "is.netIncome.regular.operatingTC.grossTradingProfit.materialServices.material.rawMatConsSup.generalRateVAT"
    p.konten += [konto("3738", "Skonti", -50, material), konto("0730", "Darlehen Muster", -50, "bs.eqLiab.liab.shareholders.gmbh")]
    p.konten += [konto("2120", "Zinsen", 100, "is.netIncome.regular.fin.netInterest.expenses.regularInterest.other")]
    texte = " ".join(m.text for m in rechnen(p, tax["6.9"]).meldungen)
    assert "insgesamt negativ (-50,00 €). Skonti" in texte and "Schulden gegenüber Gesellschaftern" in texte
    p.konten[-1].position = "is.netIncome.regular.fin.netInterest.expenses.regularInterest.PartnersLoans.other"
    assert "Schulden gegenüber" not in " ".join(m.text for m in rechnen(p, tax["6.9"]).meldungen)


def test_gesellschafter_ohne_anteil(tax):
    p = kg()
    p.gesellschafter[0].anteil_zaehler, p.gesellschafter[0].anteil_nenner = "0", "1000"
    assert not rechnen(p, tax["6.9"]).fehler
    p.gesellschafter[0].anteil_zaehler, p.gesellschafter[0].anteil_nenner = "1", "0"
    assert rechnen(p, tax["6.9"]).fehler


def test_rechtsformen_mit_eigener_taxonomie(tax):
    p = gmbh()
    p.unternehmen.rechtsform = "VVAG"
    assert any(m.art == "warnung" and "eigene Taxonomie" in m.text for m in rechnen(p, tax["6.9"]).meldungen)


def test_gutschrift_auf_unbekanntes_konto_ist_ein_fehler(tax):
    p = ALLE["gmbh-co-kg"]()
    p.gesellschafter[1].ergebnis_konto = "Festkapital"
    assert "welchem Konto" in _fehlertexte(p, tax)


def test_feststellung_steht_in_der_uebersicht(tax):
    p = ALLE["gmbh-co-kg"]()
    p.gewinnermittlung["fplgm.add.taxExempt"] = 400000
    zeilen = ansicht.baeume(tax["6.9"], rechnen(p, tax["6.9"], HEUTE))["feststellung"]
    assert zeilen[0]["betrag"] == 4400000 and any(z["betrag"] == 400000 for z in zeilen)


def test_ruecklage_der_ug_nach_vorabausschuettung(tax):
    p = ALLE["gmbh"]()
    p.unternehmen.rechtsform = "UG"
    kapital, vortrag = (next(k for k in p.konten if k.nummer == n) for n in ("0800", "0860"))
    kapital.saldo, vortrag.saldo = -100000, 100000  # 1.000 € Kapital, 1.000 € vorab ausgeschüttet
    p.abschluss.ausschuettungen = 100000
    texte = " ".join(_meldungen(p, tax, "hinweis"))
    assert "7.000,00 €" in texte, texte  # ein Viertel von 28.000


def test_sonderzeichen_bleiben_wohlgeformt(tax):
    p = ALLE["gmbh"]()
    p.unternehmen.name = 'A & B <GmbH> "Test"\x07'
    p.konten[0].name = "]]> & <"
    xml = instanz(p, rechnen(p, tax["6.9"], HEUTE), tax["6.9"], HEUTE)
    assert 'A & B <GmbH> "Test"' in [e.text for e in ET.fromstring(xml).iter()]


@pytest.mark.parametrize("test", [True, False])
def test_umschlag(tax, test):
    p = ALLE["gmbh"]()
    xml = umschlag(p, instanz(p, rechnen(p, tax["6.9"], HEUTE), tax["6.9"], HEUTE), "12345", test)
    baum = ET.fromstring(xml.encode("utf-8"))
    lokal = {}
    for e in baum.iter():
        lokal.setdefault(e.tag.rsplit("}", 1)[-1], []).append((e.text or "").strip())
    assert baum.tag == "{http://www.elster.de/elsterxml/schema/v11}Elster"
    assert lokal["DatenArt"] == ["Bilanz"] and lokal["Verfahren"] == ["ElsterBilanz"]
    assert lokal["HerstellerID"][0] == "12345"
    # Der Testmerker entscheidet darüber, ob es eine echte Abgabe ist.
    assert lokal.get("Testmerker", []) == (["700000004"] if test else [])
    assert "xbrl" in lokal


@pytest.mark.arelle
def test_arelle_bestaetigt_alle_faelle(tax, tmp_path):
    """Unabhängige Prüfung gegen das amtliche Schema, die Dimensionen und Summenregeln."""
    pytest.importorskip("arelle")
    from tests.arelle_pruefung import paket, pruefen

    auftraege = []
    for v in JAHRE:
        paket(v, tmp_path)
        dateien = []
        for name in FAELLE:
            p = _firma(name, v)
            ziel = tmp_path / f"{name}-{v}.xbrl"
            ziel.write_text(instanz(p, rechnen(p, tax[v], HEUTE), tax[v], HEUTE), "utf-8")
            dateien.append(ziel)
        auftraege += [(dateien[i::4], v, tmp_path) for i in range(4)]
    # Je Prozess rund 0,5 GB Speicher und ein Kern
    with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) // 2))) as pool:
        ergebnisse = list(pool.map(lambda a: pruefen(*a), auftraege))
    assert [z for beanstandungen, _ in ergebnisse for z in beanstandungen] == []


@pytest.mark.arelle
def test_arelle_findet_falsche_summe(tax, tmp_path):
    """Gegenprobe: Die Prüfung oben ist nur etwas wert, wenn sie Fehler auch meldet."""
    pytest.importorskip("arelle")
    from tests.arelle_pruefung import pruefen

    p = ALLE["gmbh"]()
    xml = instanz(p, rechnen(p, tax["6.9"], HEUTE), tax["6.9"], HEUTE)
    kaputt = xml.replace(">78000.00<", ">78000.01<", 1)
    assert kaputt != xml
    (tmp_path / "kaputt.xbrl").write_text(kaputt, "utf-8")
    assert pruefen([tmp_path / "kaputt.xbrl"], "6.9", tmp_path)[0]
