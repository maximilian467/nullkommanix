"""Drei erfundene Firmen, je eine pro Regelwelt (Körperschaft, Einzelunternehmen, Personengesellschaft).

`python -m tests.firmen` schreibt sie als Projektdateien nach beispiele/.
"""

from __future__ import annotations

from pathlib import Path

from ebilanz.modell import (
    KAPITALKONTO,
    Abschluss,
    Anlage,
    Gesellschafter,
    Konto,
    Projekt,
    Unternehmen,
)

FA = "bs.ass.fixAss.tan.otherEquipm"
UV = "bs.ass.currAss"
VB = "bs.eqLiab.liab"
OP = "is.netIncome.regular.operatingTC"
EK = "bs.eqLiab.equity"
PRIVAT = f"{EK}.subscribed.privateAccountSP"


def konto(nummer: str, name: str, euro: float, position: str) -> Konto:
    return Konto(nummer, name, round(euro * 100), position)


def _anschrift(name: str, rechtsform: str, **mehr: str) -> Unternehmen:
    return Unternehmen(
        name=name,
        rechtsform=rechtsform,
        strasse="Musterweg",
        hausnummer="1a",
        plz="50667",
        ort="Köln",
        steuernummer="5215012345678",
        gegenstand="Softwareentwicklung",
        **mehr,
    )


def _betrieb(erloes: str) -> list[Konto]:
    """Laufender Betrieb, für alle drei gleich. Gewinn vor Steuern: 40.000,00 €."""
    return [
        konto("0320", "Pkw", 18000, f"{FA}.passengerCars"),
        konto("0420", "Büroeinrichtung", 6000.50, f"{FA}.office"),
        konto("0480", "Geringwertige Wirtschaftsgüter", 0, f"{FA}.gwg"),
        konto("1200", "Bank", 41499.50, f"{UV}.cashEquiv.bank"),
        konto("1000", "Kasse", 250, f"{UV}.cashEquiv.cash"),
        konto("1400", "Forderungen aus Lieferungen und Leistungen", 11900, f"{UV}.receiv.trade.other"),
        konto("0980", "Aktive Rechnungsabgrenzung", 350, "bs.ass.prepaidExp"),
        konto("1600", "Verbindlichkeiten aus Lieferungen und Leistungen", -3000, f"{VB}.trade.genOther"),
        konto("1790", "Umsatzsteuer Vorjahr", -5000, f"{VB}.other.theroffTax"),
        konto("0970", "Sonstige Rückstellungen", -2000, "bs.eqLiab.accruals.other"),
        konto("8400", "Erlöse 19 % USt", -120000, erloes),
        konto("4120", "Gehälter", 45000, f"{OP}.staff.salaries.misc"),
        konto("4130", "Gesetzliche soziale Aufwendungen", 9000, f"{OP}.staff.social.socExp.other"),
        konto("4210", "Miete", 12000, f"{OP}.otherCost.leaseFix.other"),
        konto("4830", "Abschreibungen auf Sachanlagen", 7500, f"{OP}.deprAmort.fixAss.tan.other"),
        konto("4855", "Sofortabschreibung GWG", 500, f"{OP}.deprAmort.fixAss.tan.lowValueAs"),
        konto("4950", "Rechts- und Beratungskosten", 6000, f"{OP}.otherCost.legalConsulting"),
    ]


def _anlagen() -> list[Anlage]:
    return [
        Anlage(f"{FA}.passengerCars", ahk_beginn=3000000, afa_beginn=600000, afa_planmaessig=600000),
        Anlage(
            f"{FA}.office", ahk_beginn=700050, zugang=200000, afa_beginn=150000, afa_planmaessig=150000
        ),
        # Voll abgeschrieben: Buchwert 0,00, die Bilanzposition muss trotzdem erscheinen
        Anlage(f"{FA}.gwg", zugang=50000, afa_planmaessig=50000),
    ]


def _erloeskonto(form: str) -> str:
    from ebilanz.berechnung import zuordenbar
    from ebilanz.taxonomie import laden

    tax = laden("6.9", Path(__file__).parent.parent / "taxonomien", herunterladen=True)
    treffer = [n for n in zuordenbar(tax, form, "GKV") if n.endswith("grossSales.generalRateVAT")]
    assert len(treffer) == 1, treffer
    return treffer[0]


def gmbh(beginn: str = "2025-01-01", ende: str = "2025-12-31") -> Projekt:
    return Projekt(
        _anschrift("Beispiel Software GmbH", "GMBH"),
        Abschluss(beginn, ende, betriebsvermoegen_vorjahr=3800000, ausschuettungen=1000000),
        _betrieb(_erloeskonto("KSt"))
        + [
            konto("2200", "Körperschaftsteuer", 6000, "is.netIncome.tax.kst"),
            konto("2208", "Solidaritätszuschlag", 330, "is.netIncome.tax.soli"),
            konto("4320", "Gewerbesteuer", 5670, "is.netIncome.tax.gewst"),
            konto("0957", "Gewerbesteuerrückstellung", -5670, "bs.eqLiab.accruals.tax.gewst"),
            konto("0963", "Körperschaftsteuerrückstellung", -6330, "bs.eqLiab.accruals.tax.kst"),
            konto("0800", "Gezeichnetes Kapital", -25000, f"{EK}.subscribed.corp"),
            konto("0860", "Gewinnvortrag vor Verwendung", -3000, f"{EK}.retainedEarnings"),
        ],
        _anlagen(),
        [
            Gesellschafter(
                nummer="1", name="Muster", vorname="Kim", steuer_id="86095742719",
                anteil_zaehler="25000", anteil_nenner="25000",
            )
        ],
    )


def einzelunternehmen(beginn: str = "2025-01-01", ende: str = "2025-12-31") -> Projekt:
    return Projekt(
        _anschrift("Muster Softwareentwicklung e. K.", "EU", steuer_id="86095742719"),
        Abschluss(beginn, ende, betriebsvermoegen_vorjahr=5000000),
        _betrieb(_erloeskonto("EU"))
        + [
            konto("4320", "Gewerbesteuer", 2000, "is.netIncome.tax.gewst"),
            konto("0957", "Gewerbesteuerrückstellung", -2000, "bs.eqLiab.accruals.tax.gewst"),
            konto("0880", "Variables Kapital", -50000, f"{PRIVAT}.beginYear"),
            konto("1800", "Privatentnahmen", 25000, f"{PRIVAT}.incomeUseWithdrawals"),
            konto("1890", "Privateinlagen", -3000, f"{PRIVAT}.incomeUseDeposits"),
        ],
        _anlagen(),
        gewinnermittlung={
            "fpl.additions.tradeTaxEStG4_5b": 200000,
            "fpl.additions.nonDeductableExpEStG4_5EStG4_7": 12345,
            "fpl.deductions.InvestmentDeductionEStG7g.currYear": 500000,
        },
    )


def kg(beginn: str = "2025-01-01", ende: str = "2025-12-31") -> Projekt:
    """GmbH & Co. KG; das Kapital des Kommanditisten B ist negativ."""

    def kapital(nummer: str, name: str, euro: float, wer: str, art: str, bewegung: str) -> Konto:
        return Konto(nummer, name, round(euro * 100), KAPITALKONTO, wer, art, bewegung)

    return Projekt(
        _anschrift("Beispiel Handel GmbH & Co. KG", "GKG"),
        Abschluss(beginn, ende, betriebsvermoegen_vorjahr=5000000),
        _betrieb(_erloeskonto("PG"))
        + [
            konto("4320", "Gewerbesteuer", 2000, "is.netIncome.tax.gewst"),
            konto("0957", "Gewerbesteuerrückstellung", -2000, "bs.eqLiab.accruals.tax.gewst"),
            kapital("0910", "Kommanditkapital A", -40000, "2", "KK", "anfang"),
            kapital("0911", "Verrechnungskonto A", -20000, "2", "VK", "anfang"),
            kapital("1900", "Entnahmen A", 15000, "2", "VK", "entnahme"),
            kapital("0920", "Kommanditkapital B", -10000, "3", "KK", "anfang"),
            kapital("0921", "Verrechnungskonto B", 20000, "3", "VK", "anfang"),
            kapital("1910", "Entnahmen B", 10000, "3", "VK", "entnahme"),
            kapital("1911", "Einlagen B", -3000, "3", "VK", "einlage"),
        ],
        _anlagen(),
        [
            Gesellschafter(
                nummer="1", name="Beispiel Verwaltungs GmbH", steuernummer="5215012345686", rechtsform="KOER",
                gruppe="genPartnerFullyLiable", ergebnisanteil=0,
            ),
            Gesellschafter(
                nummer="2", name="Muster", vorname="Alex", steuer_id="86095742719", anteil_zaehler="4",
                anteil_nenner="5", ergebnisanteil=3040000, sonderbilanz=True,
            ),
            Gesellschafter(
                nummer="3", name="Probe", vorname="Sascha", steuer_id="65929970489", anteil_zaehler="1",
                anteil_nenner="5", ergebnisanteil=760000,
            ),
        ],
        gewinnermittlung={"fpl.additions.tradeTaxEStG4_5b": 200000},
    )


def _ersetzen(projekt: Projekt, nummer: str, euro: float) -> None:
    next(k for k in projekt.konten if k.nummer == nummer).saldo = round(euro * 100)


def _darlehen(euro: float) -> Konto:
    return konto("0630", "Bankdarlehen", -euro, f"{VB}.bank.other")


def gmbh_ueberschuldet(beginn: str = "2025-01-01", ende: str = "2025-12-31") -> Projekt:
    """Verlustvortrag größer als das Stammkapital: nicht gedeckter Fehlbetrag 7.000 €."""
    p = gmbh(beginn, ende)
    _ersetzen(p, "0860", 60000)
    p.konten.append(_darlehen(63000))
    p.abschluss.betriebsvermoegen_vorjahr, p.abschluss.ausschuettungen = -3500000, 0
    return p


def gmbh_gegruendet(beginn: str = "2025-07-01", ende: str = "2025-12-31") -> Projekt:
    """Rumpfwirtschaftsjahr nach Gründung: kein Vorjahr, Stammkapital als Einlage."""
    p = gmbh(beginn, ende)
    _ersetzen(p, "0860", 0)
    p.konten.append(_darlehen(3000))
    a = p.abschluss
    a.betriebsvermoegen_vorjahr, a.ausschuettungen, a.einlagen = 0, 0, 2500000
    p.anlagen = [
        Anlage(f"{FA}.passengerCars", zugang=2400000, afa_planmaessig=600000),
        Anlage(f"{FA}.office", zugang=750050, afa_planmaessig=150000),
        Anlage(f"{FA}.gwg", zugang=50000, afa_planmaessig=50000),
    ]
    return p


def gmbh_ukv(beginn: str = "2025-01-01", ende: str = "2025-12-31") -> Projekt:
    p = gmbh(beginn, ende)
    p.abschluss.verfahren = "UKV"
    op = "is.netIncome.regular.operatingCOGS"
    ziele = {
        "8400": "grossOpProfit.netSales.grossSales.generalRateVAT",
        "4120": "grossOpProfit.cogs",
        "4130": "grossOpProfit.cogs",
        "4950": "adminCost",
    }
    for k in p.konten:
        if k.nummer in ziele or k.nummer in ("4210", "4830", "4855"):
            k.position = f"{op}.{ziele.get(k.nummer, 'salesCost')}"
    return p


def einzelunternehmen_negativ(beginn: str = "2025-01-01", ende: str = "2025-12-31") -> Projekt:
    p = einzelunternehmen(beginn, ende)
    _ersetzen(p, "0880", 60000)
    p.konten.append(_darlehen(110000))
    p.abschluss.betriebsvermoegen_vorjahr = -6000000
    return p


SONDERFAELLE = {
    "gmbh_ueberschuldet": gmbh_ueberschuldet,
    "gmbh_gegruendet": gmbh_gegruendet,
    "gmbh_ukv": gmbh_ukv,
    "einzelunternehmen_negativ": einzelunternehmen_negativ,
}
ALLE = {"gmbh": gmbh, "einzelunternehmen": einzelunternehmen, "gmbh-co-kg": kg}

if __name__ == "__main__":
    ziel = Path(__file__).parent.parent / "beispiele"
    for dateiname, firma in ALLE.items():
        (ziel / f"{dateiname}.json").write_text(firma().als_json(), "utf-8", newline="\n")
