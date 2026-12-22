"""Wo die Daten liegen: im Ordner `daten` des Projekts, nichts in der Cloud."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from .modell import ModellFehler, Projekt
from .taxonomie import PAKETE, Taxonomie, laden


WURZEL = Path(__file__).parent.parent
EINGANG = WURZEL / "eingang"
_T = TypeVar("_T")


class Konflikt(ModellFehler):
    """Jemand anders (Browser oder KI) hat das Projekt inzwischen geändert."""


def ordner() -> Path:
    if os.environ.get("EBILANZ_ORDNER"):
        return Path(os.environ["EBILANZ_ORDNER"])
    # Im Projektordner, weil KI-Agenten außerhalb oft nicht schreiben dürfen. Git ignoriert ihn.
    return WURZEL / "daten" if EINGANG.is_dir() else Path.home() / "E-Bilanz"


def _schreiben(ziel: Path, text: str) -> None:
    """Erst daneben schreiben, dann tauschen: Ein Absturz zerstört so nie die alte Fassung."""
    ziel.parent.mkdir(parents=True, exist_ok=True)
    neu = ziel.with_name(ziel.name + ".neu")
    neu.write_text(text, "utf-8", newline="\n")
    for versuch in range(20):
        try:
            return os.replace(neu, ziel)
        except PermissionError:  # Windows: Die Datei wird gerade gelesen
            if versuch == 19:
                raise
            time.sleep(0.02)


def _lesen(pfad: Path) -> bytes:
    for versuch in range(20):
        try:
            return pfad.read_bytes()
        except PermissionError:  # Windows: Die Datei wird gerade ersetzt
            if versuch == 19:
                raise
            time.sleep(0.02)
    raise AssertionError


def geheim_schreiben(ziel: Path, text: str) -> None:
    """Für das Zugangstoken der Oberfläche: nur für den eigenen Benutzer lesbar."""
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.unlink(missing_ok=True)
    with os.fdopen(os.open(ziel, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as datei:
        datei.write(text)


@contextmanager
def _sperre() -> Iterator[None]:
    """Browser und KI schreiben aus verschiedenen Prozessen, aber nie gleichzeitig."""
    pfad = ordner() / ".sperre"
    pfad.parent.mkdir(parents=True, exist_ok=True)
    ende = time.monotonic() + 10
    while True:
        try:
            os.close(os.open(pfad, os.O_CREAT | os.O_EXCL))
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - pfad.stat().st_mtime > 8:  # Rest eines abgestürzten Prozesses
                    pfad.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() > ende:
                raise ModellFehler("Die Projektdatei ist gesperrt. Bitte gleich noch einmal versuchen.") from None
            time.sleep(0.03)
    try:
        yield
    finally:
        pfad.unlink(missing_ok=True)


# ------------------------------------------------------------------------- Projekte


def _projektpfad(name: str) -> Path:
    if not re.fullmatch(r"[\w äöüÄÖÜß.,&()+-]{1,80}", name) or name.strip(". ") != name:
        raise ModellFehler("Der Projektname darf nur Buchstaben, Ziffern, Leerzeichen und . , & ( ) + - enthalten "
                            "und nicht mit einem Punkt enden.")
    return ordner() / "projekte" / f"{name}.json"


def projekte() -> list[dict[str, str]]:
    dateien = sorted((ordner() / "projekte").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [
        {"name": p.stem, "geaendert": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes")}
        for p in dateien
    ]


def projekt_lesen(name: str) -> Projekt:
    pfad = _projektpfad(name)
    if not pfad.exists():
        raise ModellFehler(f"Das Projekt „{name}“ gibt es nicht.")
    return Projekt.aus_json(_lesen(pfad).decode("utf-8"))


def projekt_stand(name: str) -> str:
    """Kennung des gespeicherten Inhalts, leer wenn es das Projekt nicht gibt."""
    try:
        return hashlib.sha256(_lesen(_projektpfad(name))).hexdigest()[:16]
    except FileNotFoundError:
        return ""


def projekt_schreiben(name: str, projekt: Projekt, neu: bool = False, stand: str | None = None) -> str:
    """Speichern und den neuen Stand liefern. `stand` ist die Fassung, auf der die Änderung beruht."""
    pfad = _projektpfad(name)
    with _sperre():
        if neu and pfad.exists():
            raise ModellFehler(f"Ein Projekt „{name}“ gibt es schon.")
        if stand is not None and stand != projekt_stand(name):
            raise Konflikt("Das Projekt wurde inzwischen an anderer Stelle geändert.")
        _schreiben(pfad, projekt.als_json())
        return projekt_stand(name)


def projekt_aendern(name: str, aenderung: Callable[[Projekt], _T]) -> tuple[Projekt, _T]:
    """Lesen, ändern, schreiben in einem Zug. Wirft `aenderung` einen Fehler, bleibt alles beim Alten."""
    with _sperre():
        projekt = projekt_lesen(name)
        ergebnis = aenderung(projekt)
        _schreiben(_projektpfad(name), projekt.als_json())
        return projekt, ergebnis


# --------------------------------------------------------------------- Einstellungen

_EINSTELLUNGEN = {"hersteller_id": "", "eric": "", "eric_quelle": "", "eric_lizenz": "", "zertifikat": ""}


def einstellungen() -> dict[str, str]:
    pfad = ordner() / "einstellungen.json"
    try:
        gelesen = json.loads(pfad.read_text("utf-8"))
    except (OSError, ValueError):
        gelesen = {}
    return {k: str(gelesen.get(k, v)) for k, v in _EINSTELLUNGEN.items()}


def einstellungen_aendern(**werte: str) -> dict[str, str]:
    neu = einstellungen()
    for k, v in werte.items():
        if k not in _EINSTELLUNGEN:
            raise KeyError(k)
        neu[k] = v
    _schreiben(ordner() / "einstellungen.json", json.dumps(neu, ensure_ascii=False, indent=1))
    return neu


# ----------------------------------------------------------------------- Taxonomie

_geladen: dict[str, Taxonomie] = {}


def taxonomie(version: str) -> Taxonomie:
    """Aus dem Datenordner, bei der ersten Benutzung einmalig von esteuer.de."""
    if version not in _geladen:
        mitgeliefert = WURZEL / "taxonomien"
        da = version in PAKETE and (mitgeliefert / PAKETE[version].dateiname).exists()
        _geladen[version] = laden(version, mitgeliefert if da else ordner() / "taxonomien", herunterladen=True)
    return _geladen[version]


# ------------------------------------------------------------------- Übermittlungen


def neuer_vorgang(art: str) -> Path:
    """Eigener Ordner je Prüfung oder Übermittlung, damit nichts überschrieben wird."""
    basis = ordner() / "uebermittlungen" / f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{art}"
    pfad, n = basis, 1
    while True:
        try:
            pfad.mkdir(parents=True)
            return pfad
        except FileExistsError:
            n += 1
            pfad = basis.with_name(f"{basis.name}_{n}")


def protokollieren(vorgang: Path, eintrag: dict[str, Any]) -> None:
    _schreiben(vorgang / "protokoll.json", json.dumps(eintrag, ensure_ascii=False, indent=1))


def protokolle() -> list[dict[str, Any]]:
    liste = []
    for pfad in sorted((ordner() / "uebermittlungen").glob("*/protokoll.json"), reverse=True):
        try:
            liste.append({"ordner": str(pfad.parent), **json.loads(pfad.read_text("utf-8"))})
        except (OSError, ValueError):
            continue
    return liste
