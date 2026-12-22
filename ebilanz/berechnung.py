"""Aus Kontensalden werden Bilanz, GuV, Betriebsvermögensvergleich und die übrigen Berichtsteile.

Die Rechenregeln (welche Position in welche Summe eingeht) stehen in der Taxonomie. Hier
stehen nur die Regeln, die sie nicht ausdrückt: wohin das Jahresergebnis gehört, was mit
negativem Kapital passiert und welche Berichtsteile zueinander passen müssen.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from .modell import (
    BEWEGUNGEN,
    GRUPPEN,
    KAPITALARTEN,
    KAPITALKONTO,
    Anlage,
    Gesellschafter,
    Konto,
    Projekt,
    betrag_text,
    datum,
)
from .steuernummer import LAENDER, ist_gueltig, ist_steuer_id
from .taxonomie import Position, Taxonomie

FIX = "bs.ass.fixAss"
EK = "bs.eqLiab.equity"
FEHLBETRAG = "bs.ass.deficitNotCoveredByCapital"
PRIVAT = f"{EK}.subscribed.privateAccountSP"
PRIVAT_AKTIV = f"{FEHLBETRAG}.privateAccountSP"
ERGEBNIS = "is.netIncome"

KAPITAL_PASSIV = {
    "voll": f"{EK}.subscribed.unlimitedLiablePartners",
    "teil": f"{EK}.subscribed.limitedLiablePartners",
}
KAPITAL_AKTIV = {
    "voll": f"{FEHLBETRAG}.lossUnlimitedLiablePartnerS",
    "teil": f"{FEHLBETRAG}.lossLimitedLiablePartnerS",
}

# Diese Positionen füllt das Programm selbst; Konten dürfen dort nicht direkt landen.
_AUTOMATISCH = (
    FEHLBETRAG,
    f"{EK}.netIncome",
    f"{EK}.profitLoss",
    f"{EK}.deficitNotCoveredByCapital",
    f"{EK}.netIncomePartnershipsHGBs264c",
    f"{EK}.profitLossPartnershipsHGBs264c",
    f"{PRIVAT}.netIncome",
    KAPITAL_PASSIV["voll"],
    KAPITAL_PASSIV["teil"],
)

# In einer Steuerbilanz unzulässig (Kennzeichen notPermittedFor der Taxonomie)
_UNZULAESSIG = {"steuerlich", "Einreichung an Finanzverwaltung"}

# Korrekturen mit fester Wirkung; die übrigen (Beteiligungen, Wechsel der Gewinnermittlung) dürfen negativ sein
_EINE_RICHTUNG = ("fpl.deductions.", "fpl.additions.", "fplgm.add.", "fplgm.deduct.")
_KORREKTUR_GEWST = "fpl.additions.tradeTaxEStG4_5b"
_KORREKTUR_AUSGABEN = "fpl.additions.nonDeductableExpEStG4_5EStG4_7"

# Rechtsformen, die eine Sonderbehandlung brauchen, die es hier nicht gibt
_OHNE_KOMMANDITISTEN = {"GBR", "OHG", "GOHG", "AGOHG", "PG"}
_NICHT_UNTERSTUETZT = {"KGAA", "MU"}

EINKUNFTSARTEN = {
    "trade": "Gewerbebetrieb",
    "selfEmployment": "Selbständige Arbeit",
    "forestryAndAgriculture": "Land- und Forstwirtschaft",
    "other": "Sonstige Fälle",
}
_BRANCHE = {"LFW", "VVAG", "VOER", "OEFSP", "KAOER"}  # Landwirte, Versicherungen, Sparkassen, Kreditanstalten
_NICHT_GEWERBLICH = {"FB", "soSB", "PG", "LFW"}  # freie Berufe, Partnerschaft, Land- und Forstwirte

_RECHTSFORM = "genInfo.company.id.legalStatus.legalStatus"


@dataclass
class Meldung:
    art: str  # fehler | warnung | hinweis
    text: str
    ort: str = ""  # Schritt der Oberfläche: unternehmen, konten, kapital, anlagen, gewinn


@dataclass
class Beleg:
    """Eintrag des Kontennachweises; nummer ist leer, wenn es kein Konto gibt."""

    position: str
    betrag: int
    nummer: str = ""
    name: str = ""


@dataclass
class Ergebnis:
    form: str = ""  # EU | KSt | PG
    werte: dict[str, int] = field(default_factory=dict)
    belege: list[Beleg] = field(default_factory=list)
    # (Nummer des Gesellschafters, Haftung, Kapitalart) -> Bewegung -> Cent, Haben positiv
    kapitalkonten: dict[tuple[str, str, str], dict[str, int]] = field(default_factory=dict)
    # Bilanzposition (auch Summen) -> Zeile des Anlagenspiegels
    anlagen: dict[str, Anlage] = field(default_factory=dict)
    meldungen: list[Meldung] = field(default_factory=list)

    @property
    def fehler(self) -> list[Meldung]:
        return [m for m in self.meldungen if m.art == "fehler"]


# ------------------------------------------------------------- Regeln der Taxonomie


def form_von(tax: Taxonomie, rechtsform: str) -> str:
    p = tax.gcd.get(f"{_RECHTSFORM}.{rechtsform}")
    return p.formen[0] if p and rechtsform and len(p.formen) == 1 else ""


def rechtsformen(tax: Taxonomie) -> list[tuple[str, str, str]]:
    """(Kürzel, Bezeichnung, EU|KSt|PG) aller Rechtsformen, die übermittelt werden dürfen."""
    liste = []
    for name, p in tax.gcd.items():
        if p.auswahl != f"{_RECHTSFORM}.head":
            continue
        kuerzel = name.removeprefix(_RECHTSFORM + ".")
        if len(p.formen) == 1 and not _UNZULAESSIG & set(p.unzulaessig):
            if kuerzel not in _NICHT_UNTERSTUETZT:
                liste.append((kuerzel, p.label.removeprefix("Rechtsform, "), p.formen[0]))
    return sorted(liste, key=lambda e: e[1].lower())


def erlaubt(p: Position, form: str, verfahren: str) -> bool:
    return (
        form in p.formen
        and p.verfahren in ("neutral", verfahren)
        and not p.nur_sonderbilanz
        and not _UNZULAESSIG & set(p.unzulaessig)
    )


def zuordenbar(tax: Taxonomie, form: str, verfahren: str) -> dict[str, str]:
    """Positionen, denen ein Konto zugeordnet werden darf -> Rolle, in Reihenfolge der Gliederung."""
    speicher = tax.__dict__.setdefault("_zuordenbar", {})
    if (form, verfahren) in speicher:
        return speicher[form, verfahren]
    ergebnis: dict[str, str] = {}
    for rolle in ("balanceSheet", "incomeStatement"):
        regeln = tax.rechnung[rolle]
        summen = {
            s
            for kind, (s, _) in regeln.items()
            if (p := tax.gaap[kind]).pflicht and erlaubt(p, form, verfahren)
        }
        for name, _, _ in tax.gliederung[rolle]:
            p = tax.gaap[name]
            if (
                name in regeln
                and name not in summen
                and p.monetaer
                and p.pflicht
                and not p.abstrakt
                and erlaubt(p, form, verfahren)
                and _wurzel(tax, rolle, name) in ("bs.ass", "bs.eqLiab", ERGEBNIS)
                and not _automatisch(name)
            ):
                ergebnis[name] = rolle
    speicher[form, verfahren] = ergebnis
    return ergebnis


def _automatisch(name: str) -> bool:
    if name.endswith(".unpaidCap"):  # nicht eingeforderte Einlagen bucht der Nutzer selbst
        return False
    return any(name == a or name.startswith(a + ".") for a in _AUTOMATISCH)


def _wurzel(tax: Taxonomie, rolle: str, name: str) -> str:
    regeln = tax.rechnung[rolle]
    while name in regeln:
        name = regeln[name][0]
    return name


def kurzname(tax: Taxonomie, name: str) -> str:
    """Beschriftung ohne den wiederholten Namen der übergeordneten Positionen."""
    text = tax.gaap[name].label
    eltern = name
    while "." in eltern:
        eltern = eltern.rsplit(".", 1)[0]
        p = tax.gaap.get(eltern)
        if p and p.label and text.startswith(p.label + ","):
            return text[len(p.label) + 1 :].strip()
    return text


def summieren(tax: Taxonomie, rolle: str, blaetter: dict[str, int]) -> dict[str, int]:
    """Blattwerte bis zur obersten Summe hochrechnen."""
    regeln = tax.rechnung[rolle]
    werte: dict[str, int] = defaultdict(int)
    for name, wert in blaetter.items():
        faktor = 1
        while True:
            werte[name] += faktor * wert
            if name not in regeln:
                break
            name, gewicht = regeln[name]
            faktor *= int(gewicht)
    return dict(werte)


# ---------------------------------------------------------------------- Berechnung


def rechnen(projekt: Projekt, tax: Taxonomie, heute: date | None = None) -> Ergebnis:
    return _Rechnung(projekt, tax, heute or date.today()).ausfuehren()


class _Rechnung:
    def __init__(self, projekt: Projekt, tax: Taxonomie, heute: date) -> None:
        self.p = projekt
        self.tax = tax
        self.heute = heute
        self.e = Ergebnis(form=form_von(tax, projekt.unternehmen.rechtsform))
        self.blatt: dict[str, int] = defaultdict(int)  # Position -> Wert im eigenen Vorzeichen
        self.gesellschafter = {g.nummer: g for g in projekt.gesellschafter if g.nummer}
        # Beide Listen: (Bewegung, Soll, Kontonummer, Kontoname); PG je Gesellschafter
        self.privat: list[tuple[str, int, str, str]] = []
        self.kapitalbelege: dict[str, list[tuple[str, int, str, str]]] = defaultdict(list)

    def melden(self, art: str, text: str, ort: str = "") -> None:
        self.e.meldungen.append(Meldung(art, text, ort))

    def buchen(self, position: str, soll: int, nummer: str = "", name: str = "") -> None:
        """Betrag (Soll positiv) auf eine Position buchen und belegen."""
        wert = soll if self.tax.gaap[position].saldo == "debit" else -soll
        self.blatt[position] += wert
        self.e.belege.append(Beleg(position, wert, nummer, name))

    def ausfuehren(self) -> Ergebnis:
        self.stammdaten()
        if not self.e.form:
            return self.e
        self.konten()
        self.werte_guv()
        self.kapital()
        self.bilanz()
        self.vermoegensvergleich()
        if self.e.form != "KSt":
            self.gewinnermittlung()
        self.anlagenspiegel()
        self.auffaelligkeiten()
        self.kontrollsummen()
        return self.e

    # ---------------------------------------------------------------- Stammdaten

    def stammdaten(self) -> None:
        u, a = self.p.unternehmen, self.p.abschluss
        ort = "unternehmen"
        for wert, name in (
            (u.name, "Name des Unternehmens"),
            (u.strasse, "Straße"),
            (u.hausnummer, "Hausnummer"),
            (u.plz, "Postleitzahl"),
            (u.ort, "Ort"),
        ):
            if not wert:
                self.melden("fehler", f"{name} fehlt.", ort)
        if not u.rechtsform:
            self.melden("fehler", "Bitte die Rechtsform auswählen.", ort)
        elif not self.e.form:
            self.melden("fehler", f"Die Rechtsform {u.rechtsform} wird nicht unterstützt.", ort)
        if not u.steuernummer:
            text = "Die Steuernummer fehlt. Es genügt die Nummer vom Steuerbescheid zusammen mit dem Bundesland."
            self.melden("fehler", text, ort)
        elif not ist_gueltig(u.steuernummer):
            self.melden("fehler", "Die 13-stellige Steuernummer hat nicht das richtige Format.", ort)
        if not u.gegenstand:
            self.melden("hinweis", "Der Unternehmensgegenstand ist leer. Er wird dann ohne Wert gesendet.", ort)
        if self.e.form == "EU":
            if not u.steuer_id:
                self.melden("hinweis", "Die Steuer-Identifikationsnummer des Inhabers fehlt.", ort)
            elif not ist_steuer_id(u.steuer_id):
                self.melden("fehler", "Die Steuer-Identifikationsnummer ist nicht gültig (11 Ziffern mit Prüfziffer).", ort)
        if u.einkunftsart not in EINKUNFTSARTEN:
            self.melden("fehler", "Bitte die Einkunftsart auswählen.", ort)
        elif u.einkunftsart == "trade" and u.rechtsform in _NICHT_GEWERBLICH:
            text = "Als Einkunftsart ist Gewerbebetrieb eingetragen. Das passt zu dieser Rechtsform meist nicht."
            self.melden("warnung", f"{text} Bitte prüfen.", ort)
        if u.rechtsform in _BRANCHE:
            text = "Für diese Branche gibt es eine eigene Taxonomie, die das Programm nicht kennt."
            self.melden("warnung", f"{text} Bitte vor der Abgabe klären, ob diese Datei genügt.", ort)
        if a.verfahren not in ("GKV", "UKV"):
            self.melden("fehler", "Bitte Gesamtkosten- oder Umsatzkostenverfahren wählen.", ort)
        if a.stand not in ("E", "B", "G", "BG"):
            self.melden("fehler", "Der Stand der Übermittlung ist unbekannt.", ort)
        if u.land in LAENDER:
            self.melden("fehler", f"Bei Land gehört der Staat hin, nicht das Bundesland {u.land}.", ort)
        beginn, ende = datum(a.beginn), datum(a.ende)
        if not beginn or not ende:
            self.melden("fehler", "Beginn und Ende des Wirtschaftsjahres fehlen.", ort)
            return
        if ende < beginn:
            self.melden("fehler", "Das Wirtschaftsjahr endet vor seinem Beginn.", ort)
        elif ende >= _ein_jahr_spaeter(beginn):
            self.melden("fehler", "Ein Wirtschaftsjahr darf höchstens zwölf Monate dauern.", ort)
        if ende >= self.heute:
            self.melden("warnung", "Das Wirtschaftsjahr ist noch nicht zu Ende.", ort)
        vb, ve = datum(a.vorjahr_beginn), datum(a.vorjahr_ende)
        if bool(vb) != bool(ve):
            self.melden("fehler", "Vom Vorjahr fehlt Beginn oder Ende.", ort)
        elif vb and ve and not vb <= ve < beginn:
            self.melden("fehler", "Das Vorjahr muss vor dem Wirtschaftsjahr liegen.", ort)

    # -------------------------------------------------------------------- Konten

    def konten(self) -> None:
        moeglich = zuordenbar(self.tax, self.e.form, self.p.abschluss.verfahren)
        offen, unpassend, vorschlaege = [], [], 0
        summe = 0
        for k in self.p.konten:
            summe += k.saldo
            if k.saldo == 0:
                continue
            bez = f"{k.nummer} {k.name}".strip()
            vorschlaege += k.vorschlag
            if not k.position:
                offen.append(bez)
            elif k.position == KAPITALKONTO:
                if self.e.form == "PG":
                    self.kapitalkonto(k, bez)
                else:
                    unpassend.append(bez)
            elif k.position not in moeglich:
                unpassend.append(bez)
            elif k.position.startswith(PRIVAT + "."):
                self.privat.append((k.position[len(PRIVAT) + 1 :], k.saldo, k.nummer, k.name))
            else:
                self.buchen(k.position, k.saldo, k.nummer, k.name)
            if not k.nummer or not k.name:
                self.melden("fehler", f"Konto „{bez or 'ohne Bezeichnung'}“ braucht Nummer und Bezeichnung.", "konten")
        if not any(k.saldo for k in self.p.konten):
            self.melden("fehler", "Es sind keine Konten mit Saldo vorhanden.", "konten")
        if offen:
            self.melden("fehler", f"{_anzahl(offen, 'Konto ist', 'Konten sind')} keiner Position zugeordnet: {_kurz(offen)}", "konten")
        if unpassend:
            self.melden(
                "fehler",
                f"{_anzahl(unpassend, 'Konto liegt', 'Konten liegen')} auf einer Position, die es für diese Rechtsform "
                f"oder dieses GuV-Verfahren nicht gibt: {_kurz(unpassend)}",
                "konten",
            )
        if vorschlaege:
            self.melden(
                "warnung",
                f"{vorschlaege} {'Zuordnung hat' if vorschlaege == 1 else 'Zuordnungen hat'} noch kein Mensch bestätigt. "
                "Das geschieht mit der Freigabe in der Übersicht.",
                "konten",
            )
        if summe:
            self.melden(
                "fehler",
                f"Soll und Haben gehen nicht auf: Die Summe aller Salden ist {betrag_text(summe)} € statt 0,00 €. "
                "Es fehlen Konten, oder ein Vorzeichen stimmt nicht.",
                "konten",
            )

    def kontrollsummen(self) -> None:
        """Vergleich mit der Bilanz aus der Buchhaltung. Steuerlich darf es Unterschiede geben."""
        k = self.p.kontrolle
        for name, soll, position in (
            ("Die Bilanzsumme", k.bilanzsumme, "bs.ass"),
            ("Das Jahresergebnis", k.jahresergebnis, ERGEBNIS),
        ):
            ist = self.e.werte.get(position, 0)
            if soll is not None and soll != ist:
                self.melden(
                    "warnung",
                    f"{name} ist hier {betrag_text(ist)} €, laut {k.quelle or 'Buchhaltung'} aber {betrag_text(soll)} € "
                    f"(Unterschied {betrag_text(ist - soll)} €).",
                    "konten",
                )

    def kapitalkonto(self, k: Konto, bez: str) -> None:
        g = self.gesellschafter.get(k.gesellschafter)
        haftung = GRUPPEN.get(g.gruppe) if g else None
        if not g or not haftung:
            self.melden("fehler", f"Konto {bez}: Bitte den Gesellschafter auswählen.", "konten")
            return
        if k.kapitalart not in KAPITALARTEN[haftung]:
            self.melden("fehler", f"Konto {bez}: Bitte eine passende Kapitalkontenart auswählen.", "konten")
            return
        if k.bewegung not in BEWEGUNGEN or k.bewegung == "ergebnis":
            self.melden("fehler", f"Konto {bez}: Bitte die Art der Kapitalbewegung auswählen.", "konten")
            return
        self.kapital_buchen(g, haftung, k.kapitalart, k.bewegung, -k.saldo)
        self.kapitalbelege[g.nummer].append((k.bewegung, k.saldo, k.nummer, k.name))

    def kapital_buchen(self, g: Gesellschafter, haftung: str, art: str, bewegung: str, haben: int) -> None:
        zeile = self.e.kapitalkonten.setdefault((g.nummer, haftung, art), defaultdict(int))
        zeile[bewegung] += haben

    # ------------------------------------------------------------ GuV und Kapital

    def werte_guv(self) -> None:
        guv = {n: w for n, w in self.blatt.items() if n.startswith("is.")}
        self.e.werte.update(summieren(self.tax, "incomeStatement", guv))
        # Eine angekündigte GuV ohne jeden Wert lehnt ERiC ab, deshalb steht das Ergebnis immer da.
        self.ergebnis = self.e.werte.setdefault(ERGEBNIS, 0)

    def kapital(self) -> None:
        if self.e.form == "KSt":
            self.kapital_koerperschaft()
        elif self.e.form == "EU":
            self.kapital_einzelunternehmen()
        else:
            self.kapital_personengesellschaft()

    def kapital_koerperschaft(self) -> None:
        gesehen: set[str] = set()
        for g in self.p.gesellschafter:
            self.gesellschafter_pruefen(g, f"{g.vorname} {g.name}".strip() or f"Nr. {g.nummer}", gesehen)
            gesehen.add(g.nummer)
        if self.ergebnis:
            self.buchen(f"{EK}.netIncome", -self.ergebnis)
        bilanz = summieren(self.tax, "balanceSheet", {n: w for n, w in self.blatt.items() if n.startswith("bs.")})
        eigen = bilanz.get(EK, 0)
        if eigen < 0:
            # Fehlbetrag auf der Aktivseite; der Gegenposten setzt das Eigenkapital auf null.
            self.buchen(FEHLBETRAG, -eigen)
            self.buchen(f"{EK}.deficitNotCoveredByCapital", eigen)
            self.melden(
                "warnung",
                f"Das Eigenkapital ist negativ. Es steht als nicht gedeckter Fehlbetrag von {betrag_text(-eigen)} € "
                "auf der Aktivseite. Bei einer Kapitalgesellschaft sollte auch geprüft werden, ob sie überschuldet ist.",
                "kapital",
            )

    def kapital_einzelunternehmen(self) -> None:
        if self.ergebnis:
            self.privat.append(("netIncome", -self.ergebnis, "", ""))
        negativ = sum(soll for _, soll, _, _ in self.privat) > 0
        for unter, soll, nummer, name in self.privat:
            if negativ:
                unter = {"adjustment": "reallocation"}.get(unter, unter)
            self.buchen(f"{PRIVAT_AKTIV if negativ else PRIVAT}.{unter}", soll, nummer, name)
        if negativ:
            self.melden("hinweis", "Das Kapitalkonto ist negativ und steht deshalb auf der Aktivseite.", "kapital")

    def kapital_personengesellschaft(self) -> None:
        ort = "kapital"
        if not self.p.gesellschafter:
            self.melden("fehler", "Eine Personengesellschaft braucht Angaben zu ihren Gesellschaftern.", ort)
        gesehen: set[str] = set()
        anteile = 0
        fehlt = []
        for g in self.p.gesellschafter:
            name = f"{g.vorname} {g.name}".strip() or f"Nr. {g.nummer}"
            self.gesellschafter_pruefen(g, name, gesehen)
            gesehen.add(g.nummer)
            haftung = GRUPPEN.get(g.gruppe)
            if g.ergebnisanteil is None:
                fehlt.append(name)
            if not haftung or not g.nummer:
                continue
            if g.ergebnisanteil:
                anteile += g.ergebnisanteil
                art = g.ergebnis_konto
                if art not in KAPITALARTEN[haftung]:
                    self.melden("fehler", f"{name}: Bitte wählen, welchem Konto das Ergebnis gutgeschrieben wird "
                                f"({', '.join(KAPITALARTEN[haftung])}).", ort)  # fmt: skip
                    art = "VK"
                self.kapital_buchen(g, haftung, art, "ergebnis", g.ergebnisanteil)
                self.kapitalbelege[g.nummer].append(("ergebnis", -g.ergebnisanteil, "", ""))
            belege = self.kapitalbelege[g.nummer]
            ziel = KAPITAL_AKTIV if sum(b[1] for b in belege) > 0 else KAPITAL_PASSIV
            if ziel is KAPITAL_AKTIV:
                self.melden("hinweis", f"Das Kapital von {name} ist negativ und steht auf der Aktivseite.", ort)
            for bewegung, soll, nummer, konto in belege:
                self.buchen(f"{ziel[haftung]}.{BEWEGUNGEN[bewegung][1]}", soll, nummer, konto)
        if fehlt and self.ergebnis:
            self.melden("fehler", f"Der Ergebnisanteil fehlt bei: {_kurz(fehlt)}", ort)
        elif anteile != self.ergebnis:
            self.melden(
                "fehler",
                f"Die Ergebnisanteile ergeben {betrag_text(anteile)} €, das Jahresergebnis ist "
                f"{betrag_text(self.ergebnis)} €.",
                ort,
            )
        umbuchungen = sum(z.get("umbuchung", 0) for z in self.e.kapitalkonten.values())
        if umbuchungen:
            self.melden("fehler", f"Umbuchungen zwischen Kapitalkonten gehen nicht auf ({betrag_text(umbuchungen)} €).", ort)

    def gesellschafter_pruefen(self, g: Gesellschafter, name: str, gesehen: set[str]) -> None:
        ort = "kapital"
        if not g.name:
            self.melden("fehler", f"Gesellschafter {g.nummer or '?'}: Name fehlt.", ort)
        if not (g.nummer.isascii() and g.nummer.isdigit() and 0 < int(g.nummer) <= 9999):
            self.melden("fehler", f"{name}: Die laufende Nummer muss zwischen 1 und 9999 liegen.", ort)
        elif g.nummer in gesehen:
            self.melden("fehler", f"Die laufende Nummer {g.nummer} ist doppelt vergeben.", ort)
        if g.gruppe not in GRUPPEN:
            self.melden("fehler", f"{name}: Bitte die Gesellschaftergruppe auswählen.", ort)
        if g.gruppe == "limPartner" and self.p.unternehmen.rechtsform in _OHNE_KOMMANDITISTEN:
            self.melden("fehler", f"{name}: Kommanditisten gibt es nur bei einer KG. Bitte die Stellung auswählen.", ort)
        if g.rechtsform not in ("NPP", "NPB", "PG", "KOER"):
            self.melden("fehler", f"{name}: Bitte die Rechtsform auswählen.", ort)
        if g.steuer_id and not ist_steuer_id(g.steuer_id):
            self.melden("fehler", f"{name}: Die Steuer-Identifikationsnummer ist nicht gültig.", ort)
        if g.steuernummer and not ist_gueltig(g.steuernummer):
            self.melden("fehler", f"{name}: Die 13-stellige Steuernummer hat nicht das richtige Format.", ort)
        if self.e.form == "PG" and not (g.steuer_id or g.steuernummer or g.wirtschafts_id):
            self.melden("fehler", f"{name}: Steuer-ID, Steuernummer oder Wirtschafts-ID angeben.", ort)
        teile = (g.anteil_zaehler, g.anteil_nenner)
        if any(teile) and not (all(t.isascii() and t.isdigit() for t in teile) and int(g.anteil_nenner) > 0):
            self.melden("fehler", f"{name}: Der Anteil braucht Zähler und Nenner als ganze Zahlen.", ort)
        elif not all(teile):
            self.melden("hinweis", f"{name}: Der Beteiligungsanteil fehlt und wird leer gesendet.", ort)

    # ------------------------------------------------------- Bilanz und Vergleiche

    def bilanz(self) -> None:
        blaetter = {n: w for n, w in self.blatt.items() if n.startswith("bs.")}
        self.e.werte.update(summieren(self.tax, "balanceSheet", blaetter))
        aktiva = self.e.werte.setdefault("bs.ass", 0)
        passiva = self.e.werte.setdefault("bs.eqLiab", 0)
        if aktiva != passiva:
            self.melden(
                "fehler",
                f"Die Bilanz geht nicht auf: Aktiva {betrag_text(aktiva)} €, Passiva {betrag_text(passiva)} €, "
                f"Unterschied {betrag_text(aktiva - passiva)} €.",
                "konten",
            )

    def vermoegensvergleich(self) -> None:
        a = self.p.abschluss
        w = self.e.werte
        ende = w.get(EK, 0) - w.get(FEHLBETRAG, 0)
        anpassung, entnahmen, einlagen, ruecklage = a.kapitalanpassung, a.ausschuettungen, a.einlagen, 0
        anfang: int | None = None
        if self.e.form != "KSt":
            # Aus den Kapitalkonten abgeleitet, der Nutzer muss nichts doppelt angeben.
            b = self.bewegungen()
            anfang = b["anfang"]
            if self.e.form == "EU":
                anpassung = entnahmen = einlagen = 0  # Reste einer früher gewählten Rechtsform
            # Bei Personengesellschaften kommt dazu, was unmittelbar in die gemeinsame Rücklage ging.
            anpassung, einlagen, ruecklage = anpassung + b["anpassung"], einlagen + b["einlage"], b["ruecklage6b"]
            entnahmen -= b["entnahme"]
        rechnerisch = ende - self.ergebnis + entnahmen - einlagen - ruecklage - anpassung
        angegeben = a.betriebsvermoegen_vorjahr
        if angegeben is None:
            angegeben = rechnerisch
            self.melden(
                "warnung",
                f"Bitte mit der Vorjahresbilanz vergleichen: Das Betriebsvermögen am Ende des Vorjahres müsste "
                f"{betrag_text(rechnerisch)} € gewesen sein.",
                "kapital",
            )
        elif angegeben != rechnerisch:
            self.melden(
                "fehler",
                f"Der Betriebsvermögensvergleich passt nicht zur GuV. Mit einem Betriebsvermögen von "
                f"{betrag_text(angegeben)} € im Vorjahr fehlt eine Veränderung von "
                f"{betrag_text(rechnerisch - angegeben)} €.",
                "kapital",
            )
        elif anfang is not None and anfang != angegeben:
            self.melden(
                "hinweis",
                f"Die Anfangsbestände der Kapitalkonten ({betrag_text(anfang)} €) weichen vom Betriebsvermögen des "
                f"Vorjahres ({betrag_text(angegeben)} €) ab. Das ist nur richtig, wenn es weiteres Eigenkapital gibt.",
                "kapital",
            )
        bvv = "BVV.profitLoss"
        w[f"{bvv}.assetsCurrentYear"] = ende
        w[f"{bvv}.assetsPreviousYear.assets"] = angegeben
        if anpassung:
            w[f"{bvv}.assetsPreviousYear.capAdjustments"] = anpassung
        w[f"{bvv}.assetsPreviousYear"] = angegeben + anpassung
        if entnahmen:
            w[f"{bvv}.withdrawalDistrib"] = entnahmen
        if einlagen:
            w[f"{bvv}.contribution"] = einlagen
        if ruecklage:
            w[f"{bvv}.EStG6b"] = ruecklage
        w[bvv] = ende - angegeben - anpassung + entnahmen - einlagen - ruecklage

    def bewegungen(self) -> dict[str, int]:
        """Kapitalbewegungen aller Inhaber oder Gesellschafter, Haben positiv."""
        summe: dict[str, int] = defaultdict(int)
        if self.e.form == "PG":
            for zeile in self.e.kapitalkonten.values():
                for bewegung, wert in zeile.items():
                    summe[bewegung] += wert
        else:
            je_unterposition = {unter: b for b, (_, unter, _) in BEWEGUNGEN.items()}
            for unter, soll, _, _ in self.privat:
                summe[je_unterposition.get(unter, "umbuchung")] -= soll
        return summe

    # --------------------------------------------------- Steuerliche Gewinnermittlung

    def gewinnermittlung(self) -> None:
        eingaben = {n: w for n, w in self.p.gewinnermittlung.items() if w}
        moeglich = korrekturen(self.tax, self.e.form)
        for name in [n for n in eingaben if n not in moeglich]:
            del eingaben[name]
            self.melden("fehler", f"Die Korrektur {name} gibt es für diese Rechtsform nicht.", "gewinn")
        fpl = {n: w for n, w in eingaben.items() if n.startswith("fpl.")}
        fpl["fpl.netIncome"] = self.ergebnis
        werte = summieren(self.tax, "determinationOfTaxableIncome", fpl)
        self.e.werte.update(werte)
        if self.e.form == "PG":
            gm = {n: w for n, w in eingaben.items() if n.startswith("fplgm.")}
            gm["fplgm.net"] = werte["fpl"]
            self.e.werte.update(summieren(self.tax, "determinationOfTaxableIncomeBusinessPartnership", gm))
        wert = self.e.werte.get
        steuer = "is.netIncome.tax"
        gewst = wert(f"{steuer}.gewst", 0) + wert(f"{steuer}.prevPeriodPaid", 0)
        gewst -= wert(f"{steuer}.prevPeriodReceived", 0) + wert(f"{steuer}.releaseTaxProv", 0)
        ausgaben = sum(
            w for n, w in self.blatt.items() if ".limitedDeductible." in n and n.lower().endswith((".nondeductible", ".nondeduct"))
        )
        erwartet = {
            _KORREKTUR_GEWST: (gewst, "Gewerbesteuer einschließlich Vorjahren (§ 4 Abs. 5b EStG)"),
            _KORREKTUR_AUSGABEN: (ausgaben, "nicht abziehbare Ausgaben, etwa Bewirtung und Geschenke (§ 4 Abs. 5 EStG)"),
        }
        for name, (betrag, was) in erwartet.items():
            # Weitere nicht abziehbare Ausgaben können auf anderen Konten stehen, deshalb ist dort mehr erlaubt.
            reicht = name == _KORREKTUR_AUSGABEN and eingaben.get(name, 0) > betrag > 0
            if betrag and eingaben.get(name, 0) != betrag and not reicht:
                self.melden(
                    "warnung",
                    f"In der GuV stehen {betrag_text(betrag)} € {was}, bei den Korrekturen aber "
                    f"{betrag_text(eingaben.get(name, 0))} €. Das Programm rechnet sie nicht selbst hinzu. Bitte unter "
                    f"„{kurzname(self.tax, name)}“ eintragen, eine Erstattung mit Minus.",
                    "gewinn",
                )
        sonstige = sum(w for n, w in self.blatt.items() if n.endswith(".limitedDeductible.other"))
        if sonstige and eingaben.get(_KORREKTUR_AUSGABEN, 0) <= ausgaben:
            self.melden(
                "warnung",
                f"In der GuV stehen {betrag_text(sonstige)} € sonstige beschränkt abziehbare Ausgaben. Der nicht abziehbare "
                f"Teil gehört zusätzlich zu „{kurzname(self.tax, _KORREKTUR_AUSGABEN)}“.",
                "gewinn",
            )
        for name, betrag in eingaben.items():
            if betrag < 0 and name.startswith(_EINE_RICHTUNG) and not erwartet.get(name, (0,))[0]:
                self.melden(
                    "warnung",
                    f"Die Korrektur „{kurzname(self.tax, name)}“ ist negativ ({betrag_text(betrag)} €) und wirkt dadurch "
                    "umgekehrt. Beträge stehen hier ohne Minus, außer es geht um eine Erstattung.",
                    "gewinn",
                )

    # -------------------------------------------------------------- Anlagenspiegel

    def anlagenspiegel(self) -> None:
        ort = "anlagen"
        w = self.e.werte
        zeilen: dict[str, Anlage] = {}
        moeglich = zuordenbar(self.tax, self.e.form, self.p.abschluss.verfahren)
        regeln = self.tax.rechnung["balanceSheet"]
        felder = [f for f in Anlage.__dataclass_fields__ if f != "position"]
        for a in self.p.anlagen:
            if not any(getattr(a, f) for f in felder):
                continue
            if a.position not in moeglich or not a.position.startswith(FIX + "."):
                self.melden("fehler", "Jede Zeile des Anlagenspiegels braucht eine Position des Anlagevermögens.", ort)
                continue
            if minus := [f for f in felder if getattr(a, f) < 0 and "umbuchung" not in f]:
                self.melden(
                    "fehler",
                    f"{kurzname(self.tax, a.position)}: Im Anlagenspiegel stehen alle Beträge ohne Minus, auch Abgänge und "
                    f"Abschreibungen ({', '.join(minus)}).",
                    ort,
                )
            name = a.position
            while name != "bs.ass":
                ziel = zeilen.setdefault(name, Anlage(position=name))
                for f in felder:
                    setattr(ziel, f, getattr(ziel, f) + getattr(a, f))
                name = regeln[name][0]
        blaetter = [n for n in w if n in moeglich and n.startswith(FIX + ".")]
        if not zeilen:
            if blaetter:
                self.melden(
                    "warnung",
                    "Es gibt Anlagevermögen, aber keinen Anlagenspiegel. Das Finanzamt erwartet ihn.",
                    ort,
                )
            return
        for name in dict.fromkeys(blaetter + [n for n in zeilen if n in moeglich]):
            soll = w.get(name, 0)
            ist = zeilen[name].buchwert if name in zeilen else 0
            if soll != ist:
                self.melden(
                    "fehler",
                    f"{kurzname(self.tax, name)}: Der Anlagenspiegel ergibt {betrag_text(ist)} €, in der Bilanz stehen "
                    f"{betrag_text(soll)} €.",
                    ort,
                )
        gesamt = zeilen[FIX]
        if gesamt.umbuchung or gesamt.afa_umbuchung:
            self.melden("fehler", "Umbuchungen im Anlagenspiegel müssen zusammen 0,00 € ergeben.", ort)
        self.anlagen_und_guv(gesamt)
        # Voll abgeschriebene Anlagen: Die Bilanz muss den Buchwert 0,00 ausdrücklich nennen.
        for name in zeilen:
            if name not in w:
                w[name] = 0
                if name in moeglich:
                    self.e.belege.append(Beleg(name, 0))
        self.e.anlagen = zeilen

    def anlagen_und_guv(self, gesamt: Anlage) -> None:
        """Eine im Jahr verkaufte Anlage hat den Buchwert 0. Dass sie fehlt, zeigt nur der Vergleich mit der GuV."""
        if self.p.abschluss.verfahren != "GKV":
            return  # beim Umsatzkostenverfahren stehen Abschreibungen in den Funktionskosten

        def guv(*namen: str) -> int:
            return sum(self.e.werte.get(f"is.netIncome.regular.{n}", 0) for n in namen)

        afa = guv("operatingTC.deprAmort.fixAss", "fin.netParticipation.amortFinanc")
        afa -= guv("fin.netParticipation.amortFinanc.secCurrAss")
        abgang = guv("operatingTC.otherOpRevenue.disposFixAss.bookValue", "operatingTC.otherCost.disposFixAss.bookValue")
        for was, ist, soll in (
            ("Abschreibungen des Jahres", gesamt.afa_jahr, afa),
            ("Restbuchwerte der Abgänge", gesamt.abgang - gesamt.afa_abgang, abgang),
        ):
            if soll and ist != soll:
                self.melden(
                    "warnung",
                    f"{was}: Im Anlagenspiegel stehen {betrag_text(ist)} €, in der GuV {betrag_text(soll)} €. Fehlt eine "
                    "Anlage, die in diesem Jahr abging, oder ein sofort abgeschriebenes geringwertiges Gut?",
                    "anlagen",
                )

    # ------------------------------------------------------------------- Hinweise

    def auffaelligkeiten(self) -> None:
        belegt = dict.fromkeys(b.position for b in self.e.belege if b.nummer)
        for name in belegt:
            if self.e.werte[name] < 0 and name.startswith(("bs.ass.", "bs.eqLiab.liab", "bs.eqLiab.accruals")):
                if name.startswith(FEHLBETRAG):
                    continue
                konten = [f"{b.nummer} {b.name}" for b in self.e.belege if b.position == name]
                self.melden(
                    "warnung",
                    f"„{kurzname(self.tax, name)}“ ist insgesamt negativ ({betrag_text(self.e.werte[name])} €). "
                    f"Gehört etwas davon auf die andere Bilanzseite? Konten: {_kurz(konten)}",
                    "konten",
                )
        self.einkauf_und_darlehen()
        self.ug_ruecklage()
        auffang = [name for name in belegt if "zuordenbar" in self.tax.gaap[name].label]
        if auffang:
            self.melden(
                "hinweis",
                f"{len(auffang)} Auffangpositionen („nicht zuordenbar“) werden benutzt. Das ist erlaubt, eine genauere "
                "Zuordnung führt aber seltener zu Rückfragen.",
                "konten",
            )
        if self.tax.version == "6.9" and not all(
            any(b.nummer and b.position.startswith(teil) for b in self.e.belege) for teil in ("bs.", "is.")
        ):
            if not self.p.abschluss.kontennachweis_grund:
                self.melden(
                    "fehler",
                    "Der Kontennachweis braucht mindestens ein Konto in der Bilanz und eines in der GuV. Wenn das nicht "
                    "geht (etwa im Gründungsjahr), bitte eine Begründung angeben.",
                    "unternehmen",
                )

    def einkauf_und_darlehen(self) -> None:
        wert = self.e.werte.get
        for teil in ("material.purchased", "material.rawMatConsSup", "services"):
            for name, betrag in self.e.werte.items():
                if name.endswith(f".materialServices.{teil}") and betrag < 0:
                    self.melden(
                        "warnung",
                        f"„{kurzname(self.tax, name)}“ ist insgesamt negativ ({betrag_text(betrag)} €). Skonti, Nachlässe und "
                        "Bestandsveränderungen gehören zu dem Einkauf, auf den sie sich beziehen.",
                        "konten",
                    )
        zinsen = "is.netIncome.regular.fin.netInterest.expenses"
        darlehen = wert("bs.eqLiab.liab.shareholders", 0) + wert("bs.eqLiab.liab.other.shareholders", 0)
        if self.e.form == "KSt" and darlehen > 0 and wert(zinsen, 0) and not wert(f"{zinsen}.regularInterest.PartnersLoans"):
            self.melden(
                "hinweis",
                "Es gibt Schulden gegenüber Gesellschaftern und Zinsaufwand. Zinsen für Gesellschafterdarlehen haben eine "
                "eigene Position (Suche: „Gesellschafterdarlehen“). Bitte klären, ob welche dabei sind.",
                "konten",
            )

    def ug_ruecklage(self) -> None:
        """§ 5a Abs. 3 GmbHG: ein Viertel des um den Verlustvortrag geminderten Jahresüberschusses."""
        wert = self.e.werte.get
        # Eine Vorabausschüttung mindert den Vortrag, ist aber kein Verlustvortrag.
        vortrag = wert("bs.eqLiab.equity.retainedEarnings", 0) + self.p.abschluss.ausschuettungen
        ueberschuss = wert(ERGEBNIS, 0) + min(0, vortrag)
        kapital = wert("bs.eqLiab.equity.subscribed.corp", 0)
        if self.p.unternehmen.rechtsform == "UG" and ueberschuss > 0 and kapital < 25_000_00:
            self.melden(
                "hinweis",
                f"Eine UG muss ein Viertel des Jahresüberschusses zurücklegen, hier {betrag_text(ueberschuss // 4)} € "
                "(§ 5a GmbHG). Das Programm zeigt das Ergebnis vor dieser Einstellung in die gesetzliche Rücklage. "
                "Bitte prüfen, ob der Jahresabschluss sie enthält.",
                "kapital",
            )


def korrekturen(tax: Taxonomie, form: str) -> list[str]:
    """Eingabefelder der steuerlichen Gewinnermittlung (ohne Summen und berechnete Werte)."""
    felder: list[str] = []
    rollen = ["determinationOfTaxableIncome"]
    if form == "PG":
        rollen.append("determinationOfTaxableIncomeBusinessPartnership")
    if form == "KSt":
        return felder
    for rolle in rollen:
        regeln = tax.rechnung[rolle]
        summen = {s for s, _ in regeln.values()}
        for name, _, _ in tax.gliederung[rolle]:
            p = tax.gaap[name]
            if name in regeln and name not in summen and name not in ("fpl.netIncome", "fplgm.net"):
                if p.monetaer and erlaubt(p, form, "GKV"):
                    felder.append(name)
    return felder


def _ein_jahr_spaeter(tag: date) -> date:
    try:
        return tag.replace(year=tag.year + 1)
    except ValueError:  # 29. Februar
        return date(tag.year + 1, 3, 1)


def _anzahl(liste: list[str], einzahl: str, mehrzahl: str) -> str:
    return f"{len(liste)} {einzahl if len(liste) == 1 else mehrzahl}"


def _kurz(liste: list[str], n: int = 5) -> str:
    rest = f" und {len(liste) - n} weitere" if len(liste) > n else ""
    return ", ".join(liste[:n]) + rest
