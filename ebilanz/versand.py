"""Prüfen und Senden: verbindet Berechnung, XBRL, ERiC und Ablage."""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import ablage, eric
from .berechnung import Ergebnis, rechnen
from .modell import ModellFehler, Projekt, datum
from .taxonomie import Taxonomie, version_fuer
from .xbrl import instanz, umschlag

# Wer das Programm veröffentlicht, kann hier die eigene Hersteller-ID eintragen. Dann brauchen
# die Nutzer keine. Vorher mit ELSTER klären, ob die ID öffentlich stehen darf.
HERSTELLER_ID = ""


def taxonomie_fuer(projekt: Projekt) -> Taxonomie:
    beginn = datum(projekt.abschluss.beginn)
    if not beginn:
        raise ModellFehler("Der Beginn des Wirtschaftsjahres fehlt.")
    return ablage.taxonomie(version_fuer(beginn))


def vorbereiten(projekt: Projekt) -> tuple[Ergebnis, Taxonomie, str]:
    """Rechnen und XBRL schreiben. Bei Fehlern in den Daten wird gar nicht erst gesendet."""
    tax = taxonomie_fuer(projekt)
    e = rechnen(projekt, tax)
    if e.fehler:
        raise ModellFehler(f"Es gibt noch {len(e.fehler)} Fehler. Der erste: {e.fehler[0].text}")
    return e, tax, instanz(projekt, e, tax)


def voraussetzungen() -> dict[str, Any]:
    """Was für ERiC schon eingerichtet ist."""
    e = ablage.einstellungen()
    return {
        "eric": str(eric.bibliothek(e["eric"]) or ""),
        "eric_lizenz": e["eric_lizenz"],
        "hersteller_id": e["hersteller_id"] or HERSTELLER_ID,
        "zertifikat": e["zertifikat"],
    }


def was_fehlt(zum_senden: bool = False) -> list[str]:
    v = voraussetzungen()
    texte = {
        "eric": "ERiC ist noch nicht eingerichtet.",
        "eric_lizenz": "Der Lizenzvertrag von ERiC ist noch nicht gelesen und bestätigt.",
        "hersteller_id": "Die Hersteller-ID fehlt. ERiC braucht sie auch zum Prüfen.",
    }
    if zum_senden:
        texte["zertifikat"] = "Die ELSTER-Zertifikatsdatei (.pfx) fehlt."
    return [text for k, text in texte.items() if not v[k]]


def _bereit() -> tuple[str, str]:
    if fehlt := was_fehlt():
        raise ModellFehler(" ".join(fehlt))
    v = voraussetzungen()
    return v["eric"], v["hersteller_id"]


def _pfad(text: str) -> str:
    """Vollständiger Pfad, denn ERiC läuft später in einem anderen Ordner. „Als Pfad kopieren“ setzt Anführungszeichen."""
    text = text.strip().strip('"')
    return str(Path(text).expanduser().resolve()) if text else ""


def einrichten(eric_pfad: str | None = None, hersteller_id: str | None = None, zertifikat: str | None = None) -> None:
    """Angegebenes übernehmen, None lässt den alten Wert stehen."""
    neu: dict[str, str] = {}
    if hersteller_id is not None:
        neu["hersteller_id"] = hersteller_id.strip()
        if neu["hersteller_id"] and not re.fullmatch(r"[0-9]{5}", neu["hersteller_id"]):
            raise ModellFehler("Die Hersteller-ID hat fünf Ziffern.")
    if zertifikat is not None:
        neu["zertifikat"] = _pfad(zertifikat)
        if neu["zertifikat"] and not Path(neu["zertifikat"]).is_file():
            raise ModellFehler("Die Zertifikatsdatei wurde nicht gefunden.")
    if eric_pfad is not None:
        if not _pfad(eric_pfad):
            raise ModellFehler("Bitte den Pfad zum ERiC-Paket angeben.")
        quelle = herkunft = Path(_pfad(eric_pfad))
        if ablage.EINGANG.resolve() in quelle.parents or quelle == ablage.EINGANG.resolve():
            # ERiC wird als Programm ausgeführt und bekommt die PIN. Unterlagen können von irgendwem stammen.
            raise ModellFehler(
                "Aus dem Ordner „eingang“ wird kein ERiC übernommen, denn es ist ein Programm und keine Unterlage. Bitte das "
                "Paket selbst von elster.de laden und an einem anderen Ort speichern."
            )
        if quelle.is_file() and (quelle.parent / "plugins").is_dir():
            quelle = quelle.parent  # die Bibliothek selbst, so wie „einrichten“ sie auch nennt
        if quelle.is_file():
            quelle = eric.entpacken(quelle, ablage.ordner() / "eric")
        elif not eric.bibliothek(quelle):
            raise ModellFehler("An diesem Ort liegt weder ein ERiC-Paket noch ein entpacktes ERiC.")
        # Zu einer anderen Fassung gehört ein eigener Lizenzvertrag.
        neu |= {"eric": str(quelle), "eric_quelle": str(herkunft), "eric_lizenz": ""}
    if neu:
        ablage.einstellungen_aendern(**neu)


def pruefen(projekt: Projekt) -> dict[str, Any]:
    """Amtliche Prüfung ohne Versand. Als Testfall, damit sicher nichts als echt gilt."""
    bibliothek, hersteller = _bereit()
    _, tax, xbrl = vorbereiten(projekt)
    vorgang = ablage.neuer_vorgang("pruefung")
    xml = umschlag(projekt, xbrl, hersteller, test=True)
    (vorgang / "ebilanz.xml").write_text(xml, "utf-8", newline="\n")
    return eric.ausfuehren(
        {
            "art": "pruefen",
            "bibliothek": bibliothek,
            "protokoll": str(vorgang),
            "datenart": f"Bilanz_{tax.version}",
            "xml": xml,
        }
    )


def schluessel(projekt: Projekt) -> str:
    return f"{projekt.unternehmen.steuernummer}/{projekt.abschluss.ende}"


def schon_gesendet(projekt: Projekt) -> dict[str, Any] | None:
    """Letzte echte Übermittlung für denselben Abschluss, auch mit unklarem Ausgang."""
    for p in ablage.protokolle():
        if p.get("echt") and p.get("schluessel") == schluessel(projekt):
            if p.get("status") in ("ok", "unklar", "gestartet"):
                return p
    return None


def klaeren(ordner: str, angekommen: bool) -> None:
    """Antwort des Finanzamts zu einer unklaren Übermittlung festhalten."""
    for p in ablage.protokolle():
        if p["ordner"] == ordner and p.get("status") in ("unklar", "gestartet"):
            eintrag = {k: v for k, v in p.items() if k != "ordner"}
            eintrag["status"] = "ok" if angekommen else "nicht_angekommen"
            eintrag["geklaert"] = datetime.now().isoformat(timespec="seconds")
            ablage.protokollieren(Path(ordner), eintrag)
            return
    raise ModellFehler("Diese Übermittlung ist nicht offen.")


def senden(projekt: Projekt, zertifikat: str, pin: str, echt: bool) -> dict[str, Any]:
    bibliothek, hersteller = _bereit()
    if not Path(zertifikat).is_file():
        raise ModellFehler("Die Zertifikatsdatei (.pfx) wurde nicht gefunden.")
    if not pin:
        raise ModellFehler("Bitte die PIN des Zertifikats eingeben.")
    ergebnis, tax, xbrl = vorbereiten(projekt)
    ende = datum(projekt.abschluss.ende)
    if echt:
        if not projekt.freigegeben:
            raise ModellFehler("Bitte zuerst in der Übersicht alles prüfen und freigeben.")
        if ende and ende >= date.today():
            raise ModellFehler("Das Wirtschaftsjahr ist noch nicht zu Ende.")
        frueher = schon_gesendet(projekt)
        if frueher and frueher["status"] != "ok":
            raise ModellFehler(
                f"Bei der Übermittlung vom {frueher['zeit'][:10]} ist unklar, ob sie angekommen ist. Bitte zuerst beim "
                f"Finanzamt nachfragen und das Ergebnis unter „Bisherige Übermittlungen“ eintragen."
            )
        if frueher and frueher.get("inhalt") == projekt.inhalt() and projekt.abschluss.stand != "E":
            raise ModellFehler(f"Genau diese Fassung wurde am {frueher['zeit'][:10]} schon übermittelt.")
        if frueher and projekt.abschluss.stand == "E":
            raise ModellFehler(
                f"Dieser Abschluss wurde am {frueher['zeit'][:10]} schon übermittelt. Eine zweite Fassung muss als "
                "berichtigt oder geändert gekennzeichnet sein (Schritt Unternehmen, Feld Stand)."
            )
    vorgang = ablage.neuer_vorgang("senden" if echt else "testsendung")
    xml = umschlag(projekt, xbrl, hersteller, test=not echt)
    (vorgang / "ebilanz.xml").write_text(xml, "utf-8", newline="\n")
    protokoll = {
        "schluessel": schluessel(projekt),
        "firma": projekt.unternehmen.name,
        "ende": projekt.abschluss.ende,
        "stand": projekt.abschluss.stand,
        "echt": echt,
        "inhalt": projekt.inhalt(),
        "zeit": datetime.now().isoformat(timespec="seconds"),
        "bilanzsumme": ergebnis.werte["bs.ass"],
        "status": "gestartet",
    }
    # Vor dem Senden schreiben: Auch nach einem Stromausfall ist der Versuch dokumentiert.
    ablage.protokollieren(vorgang, protokoll)
    antwort = eric.ausfuehren(
        {
            "art": "senden",
            "bibliothek": bibliothek,
            "protokoll": str(vorgang),
            "datenart": f"Bilanz_{tax.version}",
            "xml": xml,
            "zertifikat": zertifikat,
            "pin": pin,
            "pdf": str(vorgang / "uebertragungsprotokoll.pdf"),
        }
    )
    for name in ("rueckgabe", "serverantwort"):
        if antwort.get(name):
            (vorgang / f"{name}.xml").write_text(antwort[name], "utf-8", newline="\n")
    ablage.protokollieren(
        vorgang,
        {**protokoll, **{k: antwort.get(k, "") for k in ("status", "code", "text", "ticket")}},
    )
    return {**antwort, "ordner": str(vorgang)}
