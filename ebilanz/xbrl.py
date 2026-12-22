"""XBRL-Instanz und ELSTER-Umschlag schreiben.

Die Instanz enthält Stammdaten (Modul GCD) und Abschluss (Modul GAAP). Pflichtfelder ohne
Wert werden nicht weggelassen, sondern ausdrücklich leer gesendet (xsi:nil). So
verlangt es die Finanzverwaltung (NIL-Regel).
"""

from __future__ import annotations

import re
from datetime import date
from xml.sax.saxutils import escape, quoteattr

from .berechnung import Ergebnis, erlaubt
from .modell import BEWEGUNGEN, GRUPPEN, Anlage, Gesellschafter, Projekt, datum, vorjahr
from .taxonomie import Taxonomie

PRODUKT = "Nullkommanix"
PRODUKT_VERSION = "0.2.0"
TESTMERKER = "700000004"

_NS = {
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
    "link": "http://www.xbrl.org/2003/linkbase",
    "xlink": "http://www.w3.org/1999/xlink",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "iso4217": "http://www.xbrl.org/2003/iso4217",
}
_ELSTER = "http://www.elster.de/elsterxml/schema/v11"
_EBILANZ = "http://rzf.fin-nrw.de/RMS/EBilanz/2016/XMLSchema"
_STEUERNUMMER = "http://www.rzf-nrw.de/Steuernummer"

# Zeile des Anlagenspiegels: Fakt -> Wert. Vorzeichen wie in der Rechenregel der Taxonomie.
_ANLAGENSPIEGEL = {
    "all": lambda a: a.buchwert,
    "gross": lambda a: a.ahk_ende,
    "grossCost.beginning": lambda a: a.ahk_beginn,
    "gross.addition": lambda a: a.zugang,
    "gross.release": lambda a: a.abgang,
    "gross.movements": lambda a: a.umbuchung,
    "accDepr": lambda a: a.afa_ende,
    "accDepr.beginning": lambda a: a.afa_beginn,
    "accDepr.DeprPeriod": lambda a: a.afa_jahr,
    "accDepr.DeprPeriod.regular": lambda a: a.afa_planmaessig,
    "accDepr.DeprPeriod.extraordinary": lambda a: a.afa_ausserplanmaessig,
    "accDepr.DeprPeriod.impairment": lambda a: a.afa_sonder,
    "accDepr.DeprPeriod.EStG7g_2": lambda a: a.afa_7g,
    "accDepr.DeprPeriod.EStG6b_3": lambda a: a.afa_6b,
    "accDepr.addition": lambda a: 0,
    "accDepr.release": lambda a: a.afa_abgang,
    "accDepr.movements": lambda a: a.afa_umbuchung,
    "revaluation": lambda a: a.zuschreibung,
}


class XbrlFehler(ValueError):
    pass


def dezimal(cent: int) -> str:
    return f"{'-' if cent < 0 else ''}{abs(cent) // 100}.{abs(cent) % 100:02d}"


def _sauber(text: str) -> str:
    """Steuerzeichen entfernen, die in XML verboten sind, und Leerraum zusammenfassen."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)).strip()


class _Instanz:
    def __init__(self, projekt: Projekt, e: Ergebnis, tax: Taxonomie, heute: date) -> None:
        self.p, self.e, self.tax, self.heute = projekt, e, tax, heute
        beginn, ende = datum(projekt.abschluss.beginn), datum(projekt.abschluss.ende)
        if not beginn or not ende or not e.form:
            raise XbrlFehler("Rechtsform und Wirtschaftsjahr müssen feststehen.")
        self.beginn, self.ende = beginn, ende
        self.kontexte: list[str] = []
        self.fakten: list[str] = []

    # ----------------------------------------------------------------- Bausteine

    def kontext(self, kennung: str, zeitpunkt: bool, dimensionen: str = "") -> None:
        zeit = (
            f"<xbrli:instant>{self.ende}</xbrli:instant>"
            if zeitpunkt
            else f"<xbrli:startDate>{self.beginn}</xbrli:startDate><xbrli:endDate>{self.ende}</xbrli:endDate>"
        )
        szenario = f"<xbrli:scenario>{dimensionen}</xbrli:scenario>" if dimensionen else ""
        self.kontexte.append(
            f'<xbrli:context id="{kennung}"><xbrli:entity><xbrli:identifier scheme="{_STEUERNUMMER}">'
            f"{escape(self.p.unternehmen.steuernummer)}</xbrli:identifier></xbrli:entity>"
            f"<xbrli:period>{zeit}</xbrli:period>{szenario}</xbrli:context>"
        )

    def betrag(self, name: str, cent: int | None, kontext: str = "") -> str:
        """Geldbetrag der GAAP-Taxonomie; None ergibt ein ausdrücklich leeres Feld."""
        kontext = kontext or self._kontext_fuer(name)
        tag = f"de-gaap-ci:{name}"
        if cent is None:
            einheit = ' unitRef="EUR"' if self.tax.gaap[name].monetaer else ""
            return f'<{tag} contextRef="{kontext}"{einheit} xsi:nil="true"/>'
        return f'<{tag} contextRef="{kontext}" unitRef="EUR" decimals="2">{dezimal(cent)}</{tag}>'

    def _kontext_fuer(self, name: str) -> str:
        return "I" if self.tax.gaap[name].zeitraum == "instant" else "D"

    def gcd(self, name: str, wert: str | None = None, attribute: str = "") -> str:
        """Stammdatenfeld; ohne Wert ausdrücklich leer."""
        tag = f"de-gcd:genInfo.{name}"
        wert = _sauber(wert) if wert else ""
        if not wert:
            return f'<{tag} contextRef="D"{attribute} xsi:nil="true"/>'
        return f'<{tag} contextRef="D"{attribute}>{escape(wert)}</{tag}>'

    @staticmethod
    def tupel(name: str, *inhalt: str) -> str:
        return f"<de-gcd:genInfo.{name}>{''.join(inhalt)}</de-gcd:genInfo.{name}>"

    def auswahl(self, tupel: str, element: str) -> str:
        """Gewählter Eintrag einer Liste: Das leere Element selbst ist die Aussage."""
        return self.tupel(tupel, f'<de-gcd:genInfo.{element} contextRef="D"/>')

    def pflicht_gcd(self, name: str) -> bool:
        p = self.tax.gcd.get(f"genInfo.{name}")
        return bool(p and p.pflicht and self.e.form in p.formen)

    # ------------------------------------------------------------------ Stammdaten

    def berichtsteile(self) -> dict[str, bool]:
        form = self.e.form
        belege = [b for b in self.e.belege if b.nummer]
        nachweis = bool(self.e.belege) if self.tax.version != "6.9" else all(
            any(b.position.startswith(teil) for b in belege) for teil in ("bs.", "is.")
        )
        return {
            "B": True,
            "GuV": True,
            "BVV": True,
            "KS": nachweis,
            "BAL": bool(self.e.anlagen),
            "SGE": form in ("EU", "PG"),
            "SGEP": form == "PG",
            "KKE": form == "PG",
        }

    def stammdaten(self) -> list[str]:
        u, a, form = self.p.unternehmen, self.p.abschluss, self.e.form
        teile = self.berichtsteile()
        basis = "report.id.reportElement.reportElements"
        elemente = []
        for name, p in self.tax.gcd.items():
            kurz = name.removeprefix("genInfo.")
            if not kurz.startswith(basis + ".") or not p.pflicht or form not in p.formen:
                continue
            kuerzel = kurz[len(basis) + 1 :]
            if kuerzel == "transmissionNotYetPossible":
                continue
            if teile.get(kuerzel):
                elemente.append(f'<de-gcd:{name} contextRef="D"/>')
            else:
                elemente.append(self.gcd(kurz))

        vb, ve = datum(a.vorjahr_beginn), datum(a.vorjahr_ende)
        if not (vb and ve):
            vb, ve = vorjahr(self.beginn)
            if self.gruendung():
                vb = ve = None
        feld = self.gcd
        ohne_nachweis = []
        if self.pflicht_gcd(f"{basis}.transmissionNotYetPossible"):  # nur 6.9
            grund = a.kontennachweis_grund or "Es liegen nicht zu Bilanz und GuV Kontensalden vor."
            ohne_nachweis.append(feld(f"{basis}.transmissionNotYetPossible", None if teile["KS"] else grund))
        f = [
            feld("doc.id.generationDate", str(self.heute)),
            self.auswahl("report.id.reportStatus", "report.id.reportStatus.reportStatus.E"),
            self.auswahl("report.id.revisionStatus", f"report.id.revisionStatus.revisionStatus.{a.stand}"),
            self.tupel("report.id.reportElement", *elemente),
            *ohne_nachweis,
            self.auswahl("report.id.statementType", "report.id.statementType.statementType.E"),
        ]
        if form == "PG":
            f.append(self.auswahl("report.id.statementType.tax", "report.id.statementType.tax.statementTypeTax.GHB"))
        f += [
            feld("report.id.incomeStatementendswithBalProfit", "false"),
            self.auswahl("report.id.accountingStandard", "report.id.accountingStandard.accountingStandard.AO"),
            self.auswahl("report.id.specialAccountingStandard", "report.id.specialAccountingStandard.K"),
            self.auswahl(
                "report.id.incomeStatementFormat",
                f"report.id.incomeStatementFormat.incomeStatementFormat.{a.verfahren}",
            ),
            self.auswahl("report.id.consolidationRange", "report.id.consolidationRange.consolidationRange.EA"),
            self.tupel(
                "report.id.accordingTo",
                feld("report.id.accordingTo.name"),
                self.tupel(
                    "report.id.accordingTo.idNo",
                    *[
                        feld(f"company.id.idNo.type.companyId.{art}")
                        for art in ("ST13", "STWID", "BF4")
                        if self.pflicht_gcd(f"company.id.idNo.type.companyId.{art}")
                    ],
                ),
                feld("report.id.accordingTo.yearEnd"),
            ),
            feld("report.period.fiscalYearBegin", str(self.beginn)),
            feld("report.period.fiscalYearEnd", str(self.ende)),
            feld("report.period.balSheetClosingDate", str(self.ende)),
            feld("report.period.fiscalPreviousYearBegin", vb and str(vb)),
            feld("report.period.fiscalPreviousYearEnd", ve and str(ve)),
            feld("report.period.balSheetClosingDatePreviousYear", ve and str(ve)),
            feld("company.id.name", u.name),
            self.auswahl("company.id.legalStatus", f"company.id.legalStatus.legalStatus.{u.rechtsform}"),
            feld("company.id.location.street", u.strasse),
            feld("company.id.location.houseNo", u.hausnummer),
            feld("company.id.location.zipCode", u.plz),
            feld("company.id.location.city", u.ort),
            feld("company.id.location.country", u.land),
            self.tupel(
                "company.id.idNo",
                feld("company.id.idNo.type.companyId.ST13", u.steuernummer),
                feld("company.id.idNo.type.companyId.STID", u.steuer_id if form == "EU" else None),
                feld("company.id.idNo.type.companyId.STWID", u.wirtschafts_id),
                feld("company.id.idNo.type.companyId.BF4", u.steuernummer[:4]),
            ),
            feld("company.id.business", u.gegenstand),
            self.auswahl("company.id.incomeClassification", f"company.id.incomeClassification.{u.einkunftsart}"),
        ]
        if form == "PG":
            f.append(feld("company.id.optionKStGs1a", "false"))
        f.append(self.besondere_betriebe())
        f.append(
            self.tupel(
                "company.id.domesticBranchOfForeignCompany", feld("company.id.domesticBranchOfForeignCompany.other")
            )
        )
        if form == "PG":
            f += [self.gesellschafter(g) for g in self.p.gesellschafter]
        elif form == "KSt":
            f += [self.gesellschafter(g) for g in self.p.gesellschafter] or [self.gesellschafter(Gesellschafter())]
        return f

    def gruendung(self) -> bool:
        """Neu gegründet: im Vorjahr gab es kein Betriebsvermögen und keine Anfangsbestände."""
        return self.p.abschluss.betriebsvermoegen_vorjahr == 0 and not self.e.werte.get(
            "BVV.profitLoss.assetsPreviousYear"
        )

    def besondere_betriebe(self) -> str:
        """Angaben zu Betrieben mit Sonderregeln (Handelsschiffe u. a.): hier immer leer."""
        tupel = "genInfo.company.id.entityWithTaxablePurposeBusiness"
        kinder = [n for n, _ in self.tax.gcd[tupel].tupel]
        moeglich = [
            n for n, p in self.tax.gcd.items() if (n in kinder or p.auswahl in kinder) and self.e.form in p.formen
        ]
        return self.tupel(tupel.removeprefix("genInfo."), self.gcd(moeglich[0].removeprefix("genInfo.")))

    def gesellschafter(self, g: Gesellschafter) -> str:
        b = "company.id.shareholder"
        feld = self.gcd
        pg = self.e.form == "PG"
        leer = not g.name
        teile = [feld(f"{b}.name", g.name)]
        if g.vorname:
            teile.append(feld(f"{b}.FirstName", g.vorname))
        # Der Schlüssel ist derselbe wie in der Kapitalkontenentwicklung.
        teile.append(feld(f"{b}.id", _schluessel(g.nummer) if g.nummer else None))
        if pg:
            teile.append(self.auswahl(f"{b}.group", f"{b}.group.{g.gruppe}"))
            teile.append(feld(f"{b}.currentnumber", g.nummer, ' unitRef="PURE" decimals="0"'))
        teile += [
            feld(f"{b}.taxnumber", g.steuernummer),
            feld(f"{b}.taxid", g.steuer_id),
            feld(f"{b}.WID", g.wirtschafts_id),
        ]
        status = f"{b}.legalStatus.legalStatus.{g.rechtsform or 'NPP'}"
        teile.append(self.tupel(f"{b}.legalStatus", feld(status)) if leer else self.auswahl(f"{b}.legalStatus", status))
        teile.append(
            self.tupel(
                f"{b}.ShareDivideKey",
                feld(f"{b}.ShareDivideKey.numerator", g.anteil_zaehler),
                feld(f"{b}.ShareDivideKey.denominator", g.anteil_nenner),
            )
        )
        if pg:
            teile.append(feld(f"{b}.SpecialBalanceRequired", "true" if g.sonderbilanz else "false"))
            teile.append(feld(f"{b}.extensionRequired", "true" if g.ergaenzungsbilanz else "false"))
        return self.tupel(b, *teile)

    # ------------------------------------------------------------------- Abschluss

    def abschluss(self) -> list[str]:
        rollen = ["balanceSheet", "incomeStatement", "transfersTaxAssets"]
        if self.e.form in ("EU", "PG"):
            rollen.append("determinationOfTaxableIncome")
        if self.e.form == "PG":
            rollen.append("determinationOfTaxableIncomeBusinessPartnership")
        fakten, gesendet = [], set()
        for rolle in rollen:
            for name, _, _ in self.tax.gliederung[rolle]:
                p = self.tax.gaap[name]
                if name in gesendet or p.abstrakt or p.tupel:
                    continue
                if name in self.e.werte:
                    fakten.append(self.betrag(name, self.e.werte[name]))
                elif p.pflicht in ("M", "S") and erlaubt(p, self.e.form, self.p.abschluss.verfahren):
                    fakten.append(self.betrag(name, None))
                else:
                    continue
                gesendet.add(name)
        fehlt = set(self.e.werte) - gesendet
        if fehlt:
            raise XbrlFehler(f"Positionen ohne Platz in der Gliederung: {sorted(fehlt)[:5]}")
        return fakten

    def kontennachweis(self) -> list[str]:
        basis = "de-gaap-ci:detailedInformation"
        ab_610 = self.tax.version != "6.9"
        zeilen = []
        for b in self.e.belege:
            if not b.nummer and not ab_610:
                continue  # In 6.9 gibt es keinen Eintrag ohne Konto.
            feld = f"{basis}.accountbalances"

            def text(name: str, wert: str) -> str:
                wert = _sauber(wert)
                if not wert:
                    return f'<{feld}.{name} contextRef="D" xsi:nil="true"/>'
                return f'<{feld}.{name} contextRef="D">{escape(wert)}</{feld}.{name}>'

            inhalt = (
                text("positionName", f"de-gaap-ci:{b.position}")
                + text("accountNumber", b.nummer)
                + text("accountDescription", b.name)
                + f'<{feld}.amount contextRef="D" unitRef="EUR" decimals="2">{dezimal(b.betrag)}</{feld}.amount>'
            )
            if ab_610:
                inhalt += text("notPossible", "" if b.nummer else "true")
            zeilen.append(f"<{basis}.accountBalances>{inhalt}</{basis}.accountBalances>")
        return zeilen

    def kapitalkonten(self) -> list[str]:
        """Kapitalkontenentwicklung: je Gesellschafter für Kontoart, Haftungsgruppe und insgesamt."""
        alle = "table.kke.allKindsOfEquityAccounts"
        gruppen = {"voll": f"{alle}.unlimitedPartners", "teil": f"{alle}.limitedPartners"}
        summen: dict[tuple[str, str], dict[str, int]] = {}
        for g in self.p.gesellschafter:
            haftung = GRUPPEN[g.gruppe]
            for ebene in (alle, gruppen[haftung]):
                summen[g.nummer, ebene] = dict.fromkeys(BEWEGUNGEN, 0)
            for (nummer, h, art), zeile in self.e.kapitalkonten.items():
                if nummer != g.nummer:
                    continue
                for ebene in (alle, gruppen[h], f"{gruppen[h]}.{art}"):
                    ziel = summen.setdefault((nummer, ebene), dict.fromkeys(BEWEGUNGEN, 0))
                    for bewegung, wert in zeile.items():
                        ziel[bewegung] += wert
        fakten = [self.betrag("kke", None)]
        basis = "table.kke.sumEquityAccounts.sumYearEnd"
        for i, ((nummer, ebene), zeile) in enumerate(summen.items(), 1):
            kennung = f"K{i}"
            self.kontext(
                kennung,
                False,
                _dimension("dim_kindsOfEquityAccounts", ebene)
                + _dimension("dim_taxTrans", "dim_taxBal")
                + '<xbrldi:typedMember dimension="de-gaap-ci:dim_partnerKey"><de-gaap-ci:dim_keyType>'
                + f"{_schluessel(nummer)}</de-gaap-ci:dim_keyType></xbrldi:typedMember>",
            )
            fakten.append(self.betrag(basis, sum(zeile.values()), kennung))
            for bewegung, (fakt, _, _) in BEWEGUNGEN.items():
                wert = zeile[bewegung]
                fakten.append(self.betrag(f"{basis}.{fakt}", -wert if bewegung == "entnahme" else wert, kennung))
        return fakten

    def anlagenspiegel(self) -> list[str]:
        fakten = []
        reihenfolge = [n for n, _, _ in self.tax.gliederung["balanceSheet"] if n in self.e.anlagen]
        for i, position in enumerate(reihenfolge, 1):
            zeile: Anlage = self.e.anlagen[position]
            kennung = f"A{i}"
            self.kontext(
                kennung,
                False,
                _dimension("dim_changes.nt.ass.gross", position) + _dimension("dim_taxTrans", "dim_taxBal"),
            )
            for name, wert in _ANLAGENSPIEGEL.items():
                cent = wert(zeile)
                pflicht = self.tax.gaap[name].pflicht in ("M", "S")
                if cent or name in ("all", "gross", "accDepr"):
                    fakten.append(self.betrag(name, cent, kennung))
                elif pflicht:
                    fakten.append(self.betrag(name, None, kennung))
        return fakten

    def schreiben(self) -> str:
        self.kontext("I", True)
        self.kontext("D", False)
        fakten = self.stammdaten() + self.abschluss()
        teile = self.berichtsteile()
        if teile["KKE"]:
            fakten += self.kapitalkonten()
        if teile["BAL"]:
            fakten += self.anlagenspiegel()
        if teile["KS"]:
            fakten += self.kontennachweis()
        ns = {**_NS, "de-gcd": self.tax.ns_gcd, "de-gaap-ci": self.tax.ns_gaap}
        kopf = " ".join(f'xmlns:{k}="{v}"' for k, v in ns.items())
        return (
            f"<xbrli:xbrl {kopf}>"
            + "".join(
                f'<link:schemaRef xlink:type="simple" xlink:href="{s}"/>'
                for s in (self.tax.schema_gcd, self.tax.schema_gaap)
            )
            + "".join(self.kontexte)
            + '<xbrli:unit id="EUR"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>'
            + '<xbrli:unit id="PURE"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>'
            + "".join(fakten)
            + "</xbrli:xbrl>"
        )


def _schluessel(nummer: str) -> str:
    return nummer.zfill(4)


def _dimension(dimension: str, wert: str) -> str:
    return f'<xbrldi:explicitMember dimension="de-gaap-ci:{dimension}">de-gaap-ci:{wert}</xbrldi:explicitMember>'


# ----------------------------------------------------------------------- Öffentlich


def instanz(projekt: Projekt, ergebnis: Ergebnis, tax: Taxonomie, heute: date | None = None) -> str:
    """XBRL-Instanz ohne ELSTER-Umschlag."""
    return _Instanz(projekt, ergebnis, tax, heute or date.today()).schreiben()


def datenlieferant(projekt: Projekt) -> str:
    """Absenderangabe: zehn mit Semikolon getrennte Teile, höchstens 256 Zeichen."""
    u = projekt.unternehmen
    teile = [u.name, u.strasse, u.hausnummer, "", "", u.plz, u.ort, u.land, u.telefon, u.email]
    ersatz = str.maketrans({";": ",", "–": "-", "—": "-", "·": "-", "„": '"', "“": '"', "”": '"', "’": "'"})
    sauber = [_sauber(t).translate(ersatz) for t in teile]
    zuviel = len("; ".join(sauber)) - 256
    if zuviel > 0:  # Den Namen kürzen, damit die Zahl der Teile stimmt
        sauber[0] = sauber[0][: max(1, len(sauber[0]) - zuviel)]
    return "; ".join(sauber)[:256]


def umschlag(projekt: Projekt, xbrl: str, hersteller_id: str, test: bool) -> str:
    """Vollständiger ELSTER-Datensatz der Datenart Bilanz, bereit für ERiC."""
    if not re.fullmatch(r"[0-9]{5}", hersteller_id):
        raise XbrlFehler("Die Hersteller-ID hat fünf Ziffern.")
    stnr = projekt.unternehmen.steuernummer
    ende = datum(projekt.abschluss.ende)
    if not ende:
        raise XbrlFehler("Das Ende des Wirtschaftsjahres fehlt.")
    merker = f"<Testmerker>{TESTMERKER}</Testmerker>" if test else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Elster xmlns="{_ELSTER}"><TransferHeader version="11"><Verfahren>ElsterBilanz</Verfahren>'
        f"<DatenArt>Bilanz</DatenArt><Vorgang>send-Auth</Vorgang>{merker}<HerstellerID>{hersteller_id}</HerstellerID>"
        f"<DatenLieferant>{escape(datenlieferant(projekt))}</DatenLieferant>"
        "<Datei><Verschluesselung>CMSEncryptedData</Verschluesselung><Kompression>GZIP</Kompression>"
        "<TransportSchluessel></TransportSchluessel></Datei></TransferHeader>"
        '<DatenTeil><Nutzdatenblock><NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
        f'<Empfaenger id="F">{escape(stnr[:4])}</Empfaenger><Hersteller><ProduktName>{escape(PRODUKT)}</ProduktName>'
        f"<ProduktVersion>{PRODUKT_VERSION}</ProduktVersion></Hersteller></NutzdatenHeader>"
        f'<Nutzdaten><ebilanz:EBilanz version="000002" xmlns:ebilanz={quoteattr(_EBILANZ)}>'
        f"<ebilanz:stichtag>{ende:%Y%m%d}</ebilanz:stichtag>{xbrl}</ebilanz:EBilanz></Nutzdaten>"
        "</Nutzdatenblock></DatenTeil></Elster>"
    )
