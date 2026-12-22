"""Projektdaten: alles, was der Nutzer eingibt, als eine JSON-Datei.

Beträge sind immer ganze Cent (int). Kontensalden stehen im Soll positiv und im
Haben negativ, so wie in einer Summen- und Saldenliste mit Vorzeichen.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import date, timedelta
from typing import Any

FORMAT = 1

# Kapitalkonten der Gesellschafter: Bewegung -> (Fakt der Kapitalkontenentwicklung, Unterposition
# der Bilanz). Die Entnahmen sind in beiden Fällen ein Abzugsposten.
BEWEGUNGEN: dict[str, tuple[str, str, str]] = {
    "anfang": ("begin", "beginYear", "Anfangsbestand"),
    "anpassung": ("capitalAdjustmentOther", "capAdjust", "Kapitalanpassung"),
    "einlage": ("deposits", "incomeUseDeposits", "Einlagen"),
    "entnahme": ("withdrawals", "incomeUseWithdrawals", "Entnahmen"),
    "ruecklage6b": ("capAdjust6bRes", "capAdjust6bRes", "Übertragung § 6b-Rücklage"),
    "ergebnis": ("incomeShare", "netIncome", "Ergebnisanteil"),
    "umbuchung": ("capitalMovements", "capMovements", "Umbuchung zwischen Kapitalkonten"),
}

# Kapitalkontenarten, je Haftung zulässig
KAPITALARTEN: dict[str, dict[str, str]] = {
    "voll": {
        "FK": "Festkapital",
        "VK": "Variables Kapital",
        "VVK": "Verlustvortragskonto",
    },
    "teil": {
        "KK": "Kommanditkapital",
        "FK": "Festkapital",
        "VK": "Variables Kapital",
        "VVK": "Verlustvortragskonto",
    },
}

# Gesellschaftergruppe -> Haftung
GRUPPEN: dict[str, str] = {
    "genPartnerFullyLiable": "voll",
    "genPartnerPersLiableOHG": "voll",
    "genPartnerOther": "voll",
    "genPartnerTrustee": "voll",
    "limPartner": "teil",
    "limPartnerOther": "teil",
    "limPartnerTrustee": "teil",
}

# Pseudo-Position für Konten, die einem Gesellschafter gehören
KAPITALKONTO = "kapitalkonto"


class ModellFehler(ValueError):
    pass


@dataclass
class Unternehmen:
    name: str = ""
    rechtsform: str = ""  # Endung des GCD-Elements, z. B. GMBH, UG, KG, EU
    strasse: str = ""
    hausnummer: str = ""
    plz: str = ""
    ort: str = ""
    land: str = "Deutschland"
    steuernummer: str = ""  # 13-stellig (ELSTER-Format)
    steuer_id: str = ""  # nur Einzelunternehmen
    wirtschafts_id: str = ""
    gegenstand: str = ""
    einkunftsart: str = "trade"
    telefon: str = ""
    email: str = ""


@dataclass
class Abschluss:
    beginn: str = ""
    ende: str = ""
    vorjahr_beginn: str = ""
    vorjahr_ende: str = ""
    verfahren: str = "GKV"  # GKV | UKV
    stand: str = "E"  # E erstmalig, B berichtigt, G geändert, BG beides
    betriebsvermoegen_vorjahr: int | None = None
    kapitalanpassung: int = 0
    ausschuettungen: int = 0  # Kapitalgesellschaften: Ausschüttungen
    einlagen: int = 0  # Kapitalgesellschaften: Kapitalzuführungen
    kontennachweis_grund: str = ""  # nur falls der Nachweis nicht möglich ist (6.9)


@dataclass
class Konto:
    nummer: str = ""
    name: str = ""
    saldo: int = 0  # Soll positiv
    position: str = ""  # Taxonomie-Position oder KAPITALKONTO
    gesellschafter: str = ""  # laufende Nummer, nur bei KAPITALKONTO
    kapitalart: str = ""
    bewegung: str = ""
    vorschlag: bool = False  # vom Programm oder einer KI zugeordnet, vom Menschen noch nicht bestätigt
    automatisch: bool = False  # nur aus der Tabelle des Kontenrahmens, niemand hat es bewusst gewählt
    notiz: str = ""  # Begründung oder Quelle, erscheint in der Übersicht


@dataclass
class Anlage:
    """Eine Zeile des Anlagenspiegels (brutto) je Bilanzposition."""

    position: str = ""
    ahk_beginn: int = 0
    zugang: int = 0
    abgang: int = 0
    umbuchung: int = 0
    afa_beginn: int = 0
    afa_planmaessig: int = 0
    afa_ausserplanmaessig: int = 0
    afa_sonder: int = 0
    afa_7g: int = 0
    afa_6b: int = 0
    afa_abgang: int = 0
    afa_umbuchung: int = 0
    zuschreibung: int = 0

    @property
    def ahk_ende(self) -> int:
        return self.ahk_beginn + self.zugang - self.abgang + self.umbuchung

    @property
    def afa_jahr(self) -> int:
        return (
            self.afa_planmaessig
            + self.afa_ausserplanmaessig
            + self.afa_sonder
            + self.afa_7g
            + self.afa_6b
        )

    @property
    def afa_ende(self) -> int:
        return self.afa_beginn + self.afa_jahr - self.afa_abgang + self.afa_umbuchung

    @property
    def buchwert(self) -> int:
        return self.ahk_ende - self.afa_ende + self.zuschreibung


@dataclass
class Gesellschafter:
    nummer: str = ""  # laufende Nummer 1..9999, über die Jahre gleich lassen
    name: str = ""
    vorname: str = ""
    steuernummer: str = ""
    steuer_id: str = ""
    wirtschafts_id: str = ""
    rechtsform: str = "NPP"  # NPP, NPB, PG, KOER
    gruppe: str = "limPartner"
    anteil_zaehler: str = ""
    anteil_nenner: str = ""
    ergebnisanteil: int | None = None  # nur bei Personengesellschaften
    ergebnis_konto: str = "VK"  # Kapitalart, der das Ergebnis gutgeschrieben wird
    sonderbilanz: bool = False
    ergaenzungsbilanz: bool = False


@dataclass
class Kontrolle:
    """Summen aus der Buchhaltung, gegen die das Ergebnis verglichen wird."""

    bilanzsumme: int | None = None
    jahresergebnis: int | None = None
    quelle: str = ""


@dataclass
class Notiz:
    """Annahme oder offene Frage, die der Mensch vor dem Senden sehen soll."""

    text: str = ""
    ort: str = ""  # Schritt der Oberfläche wie bei den Meldungen
    geklaert: bool = False


@dataclass
class Projekt:
    unternehmen: Unternehmen = field(default_factory=Unternehmen)
    abschluss: Abschluss = field(default_factory=Abschluss)
    konten: list[Konto] = field(default_factory=list)
    anlagen: list[Anlage] = field(default_factory=list)
    gesellschafter: list[Gesellschafter] = field(default_factory=list)
    # Position der steuerlichen Gewinnermittlung (fpl… / fplgm…) -> Cent
    gewinnermittlung: dict[str, int] = field(default_factory=dict)
    kontrolle: Kontrolle = field(default_factory=Kontrolle)
    notizen: list[Notiz] = field(default_factory=list)
    freigabe: str = ""  # Fingerabdruck der Daten, die der Mensch geprüft hat

    # --------------------------------------------------------------- Freigabe

    def fingerabdruck(self) -> str:
        daten = asdict(self)
        del daten["freigabe"]
        return hashlib.sha256(json.dumps(daten, sort_keys=True).encode()).hexdigest()

    def inhalt(self) -> str:
        """Fingerabdruck nur dessen, was im Datensatz landet. Eine Notiz nach dem Senden macht keine neue Fassung."""
        daten = asdict(self)
        for k in ("freigabe", "notizen", "kontrolle"):
            del daten[k]
        for konto in daten["konten"]:
            for k in ("vorschlag", "automatisch", "notiz"):
                del konto[k]
        return hashlib.sha256(json.dumps(daten, sort_keys=True).encode()).hexdigest()

    @property
    def freigegeben(self) -> bool:
        """Jede Änderung nach der Freigabe hebt sie von selbst auf."""
        return self.freigabe == self.fingerabdruck()

    def freigeben(self) -> None:
        for k in self.konten:
            k.vorschlag = False
        for n in self.notizen:
            n.geklaert = True
        self.freigabe = self.fingerabdruck()

    # ------------------------------------------------------------------ JSON

    def als_dict(self) -> dict[str, Any]:
        return {"format": FORMAT, **asdict(self)}

    def als_json(self) -> str:
        return json.dumps(self.als_dict(), ensure_ascii=False, indent=1)

    @classmethod
    def aus_dict(cls, d: Any) -> "Projekt":
        if not isinstance(d, dict):
            raise ModellFehler("Die Projektdatei hat nicht den erwarteten Aufbau.")
        if d.get("format", FORMAT) != FORMAT:
            raise ModellFehler("Die Projektdatei stammt aus einer anderen Programmversion.")
        gewinn = d.get("gewinnermittlung") or {}
        if not isinstance(gewinn, dict):
            raise ModellFehler("gewinnermittlung: Objekt erwartet.")
        return cls(
            _objekt(Unternehmen, d.get("unternehmen"), "unternehmen"),
            _objekt(Abschluss, d.get("abschluss"), "abschluss"),
            _liste(Konto, d.get("konten"), "konten"),
            _liste(Anlage, d.get("anlagen"), "anlagen"),
            _liste(Gesellschafter, d.get("gesellschafter"), "gesellschafter"),
            {str(k): _cent(v, f"gewinnermittlung.{k}") for k, v in gewinn.items()},
            _objekt(Kontrolle, d.get("kontrolle"), "kontrolle"),
            _liste(Notiz, d.get("notizen"), "notizen"),
            str(d.get("freigabe") or ""),
        )

    @classmethod
    def aus_json(cls, text: str) -> "Projekt":
        try:
            return cls.aus_dict(json.loads(text))
        except json.JSONDecodeError as fehler:
            raise ModellFehler(f"Keine gültige Projektdatei: {fehler}") from fehler


def _cent(wert: Any, wo: str) -> int:
    # bool ist in Python auch int; 12.0 aus JavaScript ist dagegen ein ganzer Betrag
    if isinstance(wert, float) and wert.is_integer():
        return int(wert)
    if isinstance(wert, bool) or not isinstance(wert, int):
        raise ModellFehler(f"{wo}: ganzer Cent-Betrag erwartet, nicht {wert!r}.")
    return wert


def _objekt(klasse: type, d: Any, wo: str) -> Any:
    if d is None:
        return klasse()
    if not isinstance(d, dict):
        raise ModellFehler(f"{wo}: Objekt erwartet.")
    werte = {}
    for f in fields(klasse):
        if f.name not in d:
            continue
        v = d[f.name]
        if f.type == "int":
            v = _cent(v, f"{wo}.{f.name}")
        elif f.type == "int | None":
            v = None if v is None else _cent(v, f"{wo}.{f.name}")
        elif f.type == "bool":
            if not isinstance(v, bool):
                raise ModellFehler(f"{wo}.{f.name}: ja/nein erwartet.")
        else:
            if v is not None and not isinstance(v, (str, int)):
                raise ModellFehler(f"{wo}.{f.name}: Text erwartet.")
            v = "" if v is None else str(v).strip()
        werte[f.name] = v
    return klasse(**werte)


def _liste(klasse: type, d: Any, wo: str) -> list:
    if d is None:
        return []
    if not isinstance(d, list):
        raise ModellFehler(f"{wo}: Liste erwartet.")
    return [_objekt(klasse, e, f"{wo}[{i + 1}]") for i, e in enumerate(d)]


# ------------------------------------------------------------------------- Hilfen


def datum(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except (ValueError, TypeError):
        return None


def vorjahr(beginn: date) -> tuple[date, date]:
    """Übliches Vorjahr: endet am Tag vor dem Beginn und dauert zwölf Monate."""
    ende = beginn - timedelta(days=1)
    try:
        return beginn.replace(year=beginn.year - 1), ende
    except ValueError:  # 29. Februar
        return beginn.replace(year=beginn.year - 1, day=28), ende


_BETRAG = re.compile(r"^[+-]?(\d{1,3}(\.\d{3})+|\d+)(,\d{1,2})?$")
_BETRAG_PUNKT = re.compile(r"^[+-]?(\d{1,3}(,\d{3})+|\d+)\.\d{2}$")


def betrag_lesen(text: str) -> int:
    """Deutschen Geldbetrag in Cent umrechnen: '1.234,56', '-5', '12,5', '99,00-', '10,00 S/H'.

    Die Schreibweise '1234.56' wird ebenfalls angenommen. '1.234' ist nach deutscher
    Lesart eintausendzweihundertvierunddreißig.
    """
    t = str(text).replace("\u00a0", "").replace("€", "").replace("EUR", "").replace("'", "")
    t = t.replace("\u2212", "-").strip()
    if not t:
        return 0
    faktor = 1
    if t[-1] in "SsHh":
        faktor = -1 if t[-1] in "Hh" else 1
        t = t[:-1].strip()
    if t.endswith("-") or t.endswith("+"):
        t = t[-1] + t[:-1].strip()
    t = t.replace(" ", "")
    if _BETRAG.match(t):
        t = t.replace(".", "").replace(",", ".")
    elif _BETRAG_PUNKT.match(t):
        t = t.replace(",", "")
    else:
        raise ModellFehler(f"Kein lesbarer Betrag: {text!r}")
    negativ = t.startswith("-")
    euro, _, cent = t.lstrip("+-").partition(".")
    wert = int(euro) * 100 + int((cent + "00")[:2])
    return faktor * (-wert if negativ else wert)


def betrag_text(cent: int) -> str:
    """Deutsche Schreibweise für Meldungen: 123456 -> '1.234,56'"""
    euro, rest = divmod(abs(cent), 100)
    return f"{'-' if cent < 0 else ''}{euro:,}".replace(",", ".") + f",{rest:02d}"
