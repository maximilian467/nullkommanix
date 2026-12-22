"""Aufbereitung für Menschen und KI: Positionslisten, Suche und Bilanz als Baum."""

from __future__ import annotations

import re
from typing import Any

from .berechnung import Ergebnis, form_von, korrekturen, kurzname, zuordenbar
from .kontenrahmen import suchworte
from .modell import Projekt
from .taxonomie import Taxonomie

KAPITALKONTO_TEXT = "Kapitalkonto eines Gesellschafters"

# Übliche Wörter für Korrekturen, deren amtlicher Name nur einen Paragrafen nennt
_KORREKTURWORTE = {
    "fpl.additions.tradeTaxEStG4_5b": "gewerbesteuer",
    "fpl.additions.nonDeductableExpEStG4_5EStG4_7": "bewirtung geschenke bußgeld verpflegung arbeitszimmer nicht abziehbar",
    "fpl.additions.EStG4_4a": "schuldzinsen überentnahmen",
    "fpl.additions.otherPersonalTax": "einkommensteuer solidaritätszuschlag kirchensteuer",
    "fpl.deductions.InvestmentDeductionEStG7g.currYear": "iab investitionsabzugsbetrag",
}


# Übliche Wörter für Positionen, zu denen kein Standardkonto führt
_WEITERE_WORTE = {
    "bs.ass.currAss.cashEquiv.other": "geldtransit kartenzahlungen unterwegs",
    "bs.eqLiab.equity.subscribed.privateAccountSP.incomeUseWithdrawals": "privatentnahmen wertabgaben privatsteuern sonderausgaben",
}


def positionen(tax: Taxonomie, form: str, verfahren: str) -> list[dict[str, Any]]:
    worte = suchworte(tax, form, verfahren)
    return [
        {
            "name": n, "kurz": kurzname(tax, n), "pfad": _pfad(tax, n), "bereich": _bereich(n),
            "worte": worte.get(n, _WEITERE_WORTE.get(n, "")), "doku": tax.gaap[n].doku[:400],
        }
        for n in zuordenbar(tax, form, verfahren)
    ]  # fmt: skip


def korrekturfelder(tax: Taxonomie, form: str) -> list[dict[str, Any]]:
    """Felder der steuerlichen Gewinnermittlung; `abzug` heißt: verringert den Gewinn."""
    return [
        {
            "name": n, "kurz": kurzname(tax, n), "pfad": _pfad(tax, n), "abzug": _ist_abzug(tax, n),
            "worte": _KORREKTURWORTE.get(n, ""),
        }
        for n in korrekturen(tax, form)
    ]  # fmt: skip


def suchen(eintraege: list[dict[str, Any]], worte: list[str]) -> list[dict[str, Any]]:
    """Alle Worte müssen vorkommen. Reihenfolge der Treffer: Name, übliche Wörter, Pfad, Erläuterung."""
    worte = " ".join(worte).lower().split()
    treffer = []
    for e in eintraege:
        # Übliche Wörter zählen nur vom Wortanfang an, sonst fände „Skonto“ auch „Verrechnungskonto“.
        ueblich = {w for w in worte if f" {w}" in f" {e.get('worte', '')}"}
        name = e["kurz"].lower()
        pfad = f"{name} {e.get('bereich', '')} {e['pfad']} {e['name']}".lower()
        stufen = [(name, set()), (name, ueblich), (pfad, ueblich), (f"{pfad} {e.get('doku', '').lower()}", ueblich)]
        rang = next((i for i, (t, auch) in enumerate(stufen) if all(w in t or w in auch for w in worte)), None)
        if rang is not None:
            treffer.append(((rang, not ueblich), e))
    return [e for _, e in sorted(treffer, key=lambda t: t[0])]


def aehnliche(eintraege: list[dict[str, Any]], worte: list[str]) -> list[dict[str, Any]]:
    """Ersatz, wenn „suchen“ nichts findet: Wortanfänge genügen, zur Not der eines einzigen Wortes."""
    kurz = [w[:6] for w in " ".join(worte).lower().split() if len(w) > 4]
    if treffer := suchen(eintraege, kurz) if kurz else []:
        return treffer
    einzeln = [t for w in kurz if (t := suchen(eintraege, [w]))]
    return min(einzeln, key=len) if einzeln else []


# Wörter in Kontonamen, die über die Art des Kontos nichts sagen
_FUELLWORTE = re.compile(
    r"(erhalten|gewährt|sonstig|verschieden|allgemein|laufend|einkauf|inland|betrieb|konto|gesetzlich|steuerfrei|aufwand"
    r"|aufwendung|kosten|vorsteuer|umsatzsteuer|mehrwertsteuer|abziehbar|skont|boni|rabatt|nachl[aä]ss|übrige|davon)\w*"
    r"|für|aus|von|und|oder|der|die|das|des|dem|den|mit|auf|zur|zum|bis|ust|vst|eur|gmbh"
)


# Unveränderte Standardnamen, deren Position ganz anders heißt. Nur der volle Name zählt, damit Umbenennungen auffallen.
_STANDARDNAMEN = """
1100 postbank, 1700 postbank, 1590 durchlaufende posten, 1370 durchlaufende posten, 4170 vermögenswirksame leistungen,
6080 vermögenswirksame leistungen, 4280 sonstige raumkosten, 6345 sonstige raumkosten, 4390 sonstige abgaben,
6430 sonstige abgaben, 4550 garagenmiete, 6550 garagenmiete, 4640 repräsentationskosten, 6630 repräsentationskosten,
8500 provisionsumsätze, 4560 provisionsumsätze
""".replace("\n", " ").strip().split(", ")


# „Commerzbank Köln“ ist ein übliches Bankkonto, „Depot Commerzbank“ nicht.
_KEIN_GUTHABEN = re.compile(
    r"darlehen|kredit|depot|aktie|fonds|wertpapier|anleihe|beteiligung|anteil|kaution|bürgschaft|zins|gebühr|tilgung|leasing"
)


def _ueblich(position: str, konto: str) -> bool:
    if position.endswith((".receiv.other.vat", ".theroffTax")) and re.search(r"vorsteuer|umsatzsteuer", konto):
        return True
    if position.endswith(".cashEquiv.bank") and not _KEIN_GUTHABEN.search(konto):
        return bool(re.fullmatch(r"\d+ (\w+ )?\w*bank( \w+)?", konto))
    return konto in _STANDARDNAMEN


def _stichworte(text: str) -> set[str]:
    """Die ersten fünf Buchstaben jedes Wortes, das etwas über die Art des Kontos sagt."""
    return {w[:5] for w in re.findall(r"[a-zäöüß]{3,}", text.lower()) if not _FUELLWORTE.fullmatch(w)}


def unpassend_hinweis(tax: Taxonomie, projekt: Projekt) -> str:
    """Zugeordnet wird nach der Nummer. Umbenannte Konten fallen nur auf, wenn man auch die Bezeichnung ansieht."""
    form = form_von(tax, projekt.unternehmen.rechtsform)
    # Beim Umsatzkostenverfahren heißen die Posten nach Bereichen wie „Vertrieb“, da ist kein Vergleich möglich.
    nach = {
        p["name"]: p for p in positionen(tax, form, projekt.abschluss.verfahren) if ".operatingCOGS." not in p["name"]
    } if form else {}  # fmt: skip
    fremd = []
    for k in projekt.konten:
        p, worte = nach.get(k.position), _stichworte(k.name)
        if not (k.automatisch and p and worte) or _ueblich(k.position, f"{k.nummer} {k.name}".lower()):
            continue
        text = f"{p['kurz']} {p['pfad']} {p['worte']} {p['doku']}".lower()
        name = k.name.lower()  # auch umgekehrt: „Leasing“ steckt in „Mietleasing“
        if p["kurz"].lower() in name:
            continue
        if not any(w in text for w in worte) and not any(w in name for w in _stichworte(f"{p['kurz']} {p['worte']}")):
            fremd.append(f"{k.nummer} {k.name}")
    if not fremd:
        return ""
    rest = f" und {len(fremd) - 15} weitere" if len(fremd) > 15 else ""
    return (
        "Zugeordnet wird nach der Kontonummer. Bei diesen Konten ist nicht zu erkennen, ob die Bezeichnung zur Position passt, "
        f"bitte ansehen: {'; '.join(fremd[:15])}{rest}."
    )


def _rolle(tax: Taxonomie, name: str) -> str:
    return next(r for r in tax.rechnung if name in tax.rechnung[r])


def _pfad(tax: Taxonomie, name: str) -> str:
    """Übergeordnete Positionen als lesbarer Pfad, ohne die oberste Ebene."""
    regeln = tax.rechnung[_rolle(tax, name)]
    teile = []
    while name in regeln:
        name = regeln[name][0]
        teile.append(kurzname(tax, name))
    return " › ".join(reversed(teile[:-1]))


def _ist_abzug(tax: Taxonomie, name: str) -> bool:
    faktor = 1.0
    regeln = tax.rechnung[_rolle(tax, name)]
    while name in regeln:
        name, gewicht = regeln[name]
        faktor *= gewicht
    return faktor < 0


def _bereich(name: str) -> str:
    return "Aktiva" if name.startswith("bs.ass") else "Passiva" if name.startswith("bs.") else "GuV"


def baeume(tax: Taxonomie, e: Ergebnis) -> dict[str, list[dict[str, Any]]]:
    return {
        "aktiva": _baum(tax, e, "balanceSheet", "bs.ass"),
        "passiva": _baum(tax, e, "balanceSheet", "bs.eqLiab"),
        "guv": _baum(tax, e, "incomeStatement", "is.netIncome"),
        "bvv": _baum(tax, e, "transfersTaxAssets", "BVV.profitLoss"),
        "gewinn": _baum(tax, e, "determinationOfTaxableIncome", "fpl") if e.form in ("EU", "PG") else [],
        "feststellung": (
            _baum(tax, e, "determinationOfTaxableIncomeBusinessPartnership", "fplgm.netmethod") if e.form == "PG" else []
        ),
    }


def _baum(tax: Taxonomie, e: Ergebnis, rolle: str, wurzel: str) -> list[dict[str, Any]]:
    """Zeilen mit Wert in Reihenfolge der Gliederung; Beträge wirken so, wie sie in die Summe eingehen."""
    regeln = tax.rechnung[rolle]
    belege: dict[str, list] = {}
    for b in e.belege:
        if b.nummer:
            belege.setdefault(b.position, []).append(b)
    zeilen: dict[str, dict[str, Any]] = {}
    for name, _, _ in tax.gliederung[rolle]:
        if name not in e.werte or name in zeilen:
            continue
        tiefe, faktor, oben = 0, 1, name
        while oben in regeln:
            oben, gewicht = regeln[oben]
            faktor *= int(gewicht)
            tiefe += 1
        if oben == wurzel:
            zeilen[name] = {
                "name": name,
                "kurz": kurzname(tax, name),
                "tiefe": tiefe,
                "betrag": faktor * e.werte[name],
                "konten": [
                    {"nummer": b.nummer, "name": b.name, "betrag": faktor * b.betrag} for b in belege.get(name, [])
                ],
            }
    return list(zeilen.values())
