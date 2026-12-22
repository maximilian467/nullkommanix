"""Steuernummern umrechnen und prüfen.

Auf dem Steuerbescheid steht die Nummer im Format des Bundeslandes, übermittelt
wird sie 13-stellig: Land + Finanzamt (4 Ziffern), eine 0, dann Bezirk, Unterscheidungs-
nummer und Prüfziffer (8 Ziffern).
"""

from __future__ import annotations

import re

# Land -> (Vorsatz der 13-stelligen Nummer, Ziffern vor dem Finanzamt, Ziffern des Finanzamts)
# Beispiel Sachsen: 2FF/BBB/UUUUP -> 32FF0BBBUUUUP; die führende 2 entfällt.
LAENDER: dict[str, tuple[str, str, int]] = {
    "Baden-Württemberg": ("28", "", 2),
    "Bayern": ("9", "", 3),
    "Berlin": ("11", "", 2),
    "Brandenburg": ("30", "0", 2),
    "Bremen": ("24", "", 2),
    "Hamburg": ("22", "", 2),
    "Hessen": ("26", "0", 2),
    "Mecklenburg-Vorpommern": ("40", "0", 2),
    "Niedersachsen": ("23", "", 2),
    "Nordrhein-Westfalen": ("5", "", 3),
    "Rheinland-Pfalz": ("27", "", 2),
    "Saarland": ("10", "0", 2),
    "Sachsen": ("32", "2", 2),
    "Sachsen-Anhalt": ("31", "1", 2),
    "Schleswig-Holstein": ("21", "", 2),
    "Thüringen": ("41", "1", 2),
}


def umrechnen(nummer: str, land: str) -> str:
    """Nummer vom Steuerbescheid in das 13-stellige Format. ValueError mit Klartext, wenn unpassend."""
    ziffern = re.sub(r"[\s/.\-]", "", nummer)
    if not ziffern.isascii() or not ziffern.isdigit():
        raise ValueError("Die Steuernummer darf nur Ziffern, Schrägstriche und Leerzeichen enthalten.")
    if len(ziffern) == 13:
        if not ist_gueltig(ziffern):
            raise ValueError("Diese 13-stellige Steuernummer hat nicht das richtige Format.")
        return ziffern
    if land not in LAENDER:
        raise ValueError("Bitte das Bundesland des Finanzamts auswählen.")
    vorsatz, fest, stellen = LAENDER[land]
    soll = len(fest) + stellen + 8
    if len(ziffern) != soll or not ziffern.startswith(fest):
        beginn = f" und beginnt mit {fest}" if fest else ""
        raise ValueError(f"Eine Steuernummer aus {land} hat {soll} Ziffern{beginn}.")
    rest = ziffern[len(fest) :]
    return f"{vorsatz}{rest[:stellen]}0{rest[stellen:]}"


def ist_gueltig(nummer: str) -> bool:
    """Aufbau der 13-stelligen Nummer: bekanntes Land und die feste 0 an fünfter Stelle."""
    return (
        re.fullmatch(r"[0-9]{4}0[0-9]{8}", nummer) is not None
        and any(nummer.startswith(v) for v, _, _ in LAENDER.values())
    )


def ist_steuer_id(nummer: str) -> bool:
    """Steuerliche Identifikationsnummer: 11 Ziffern mit Prüfziffer nach ISO 7064 Mod 11,10."""
    if re.fullmatch(r"[1-9][0-9]{10}", nummer) is None:
        return False
    produkt = 10
    for z in nummer[:10]:
        summe = (int(z) + produkt) % 10 or 10
        produkt = summe * 2 % 11
    return (11 - produkt) % 10 == int(nummer[10])
