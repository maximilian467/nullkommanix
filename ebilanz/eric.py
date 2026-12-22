"""Anbindung an ERiC, die Übermittlungsbibliothek der Finanzverwaltung.

ERiC (ELSTER Rich Client) prüft den Datensatz mit den amtlichen Regeln, verschlüsselt ihn und
sendet ihn. Die Bibliothek ist kostenlos, darf aber nicht mit diesem Programm verteilt werden;
jeder lädt sie selbst und stimmt dem Lizenzvertrag selbst zu.

`ausfuehren` startet dieses Modul als Kindprozess. Dort wird die Bibliothek geladen.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from ctypes import POINTER, Structure, byref, c_char_p, c_int, c_uint32, c_void_p
from pathlib import Path, PurePosixPath
from typing import Any

VALIDIERE = 2
SENDE = 4
DRUCKE = 32
PRUEFE_HINWEISE = 128

OK = 0
PRUEF_FEHLER = 610001002
HINWEISE = 610001003

# Ab Version 44 hat EricBearbeiteVorgang sieben statt acht Argumente.
MINDESTVERSION = 44

_BIBLIOTHEK = {"Windows": "ericapi.dll", "Linux": "libericapi.so", "Darwin": "libericapi.dylib"}
_MARKE = b"===EBILANZ-ERGEBNIS==="


class EricFehler(Exception):
    pass


# ---------------------------------------------------------------------- Einrichtung


def bibliothek(ordner: str | Path) -> Path | None:
    """ericapi in einem Ordner oder darunter finden."""
    if not ordner or not Path(ordner).is_dir():
        return None
    name = _BIBLIOTHEK.get(platform.system(), "")
    treffer = [p for p in sorted(Path(ordner).rglob(name)) if (p.parent / "plugins").is_dir()] if name else []
    return treffer[0] if treffer else None


def entpacken(paket: Path, ziel: Path) -> Path:
    """Vom Nutzer geladenes ERiC-Paket (JAR oder ZIP) entpacken, nur soweit die E-Bilanz es braucht."""
    name = _BIBLIOTHEK.get(platform.system())
    if not name:
        raise EricFehler(f"Für {platform.system()} gibt es kein ERiC.")
    try:
        with zipfile.ZipFile(paket) as z:
            eintraege = [i for i in z.infolist() if not i.is_dir()]
            haupt = next((i.filename for i in eintraege if PurePosixPath(i.filename).name == name), None)
            if not haupt:
                raise EricFehler(f"In diesem Paket fehlt {name}. Ist es das ERiC-Paket für {platform.system()}?")
            basis = PurePosixPath(haupt).parent
            wurzel = PurePosixPath(haupt).parts[0]
            neu = ziel.with_name(ziel.name + ".neu")
            shutil.rmtree(neu, ignore_errors=True)
            for i in eintraege:
                pfad = PurePosixPath(i.filename)
                if pfad.is_absolute() or ".." in pfad.parts or "\\" in i.filename or ":" in i.filename:
                    raise EricFehler("Das Paket enthält unzulässige Dateipfade.")
                in_bibliothek = pfad.is_relative_to(basis)
                # Prüfmodule der übrigen Steuerarten machen fast die ganze Größe aus.
                fremd = pfad.parent.name == "plugins" and re.match(r"(lib)?check(?!Bilanz)", pfad.name)
                dokument = pfad.name.lower().startswith(("lizenz", "liesmich"))
                if (in_bibliothek and not fremd) or (dokument and pfad.parts[0] == wurzel):
                    datei = neu / (Path(*pfad.relative_to(basis).parts) if in_bibliothek else pfad.name)
                    datei.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(i) as quelle, datei.open("wb") as senke:
                        shutil.copyfileobj(quelle, senke)
    except zipfile.BadZipFile as fehler:
        raise EricFehler("Die Datei ist kein ERiC-Paket oder unvollständig geladen.") from fehler
    if not any(neu.glob("plugins/*heckBilanz*")):
        shutil.rmtree(neu, ignore_errors=True)
        raise EricFehler("Das Paket enthält keine Prüfmodule für die E-Bilanz.")
    shutil.rmtree(ziel, ignore_errors=True)
    os.replace(neu, ziel)
    return ziel


# ------------------------------------------------------------- Aufruf im Kindprozess


def ausfuehren(auftrag: dict[str, Any], zeitlimit: int = 300) -> dict[str, Any]:
    """Auftrag im Kindprozess erledigen.

    auftrag: art (version | pruefen | senden), bibliothek, protokoll (Ordner), datenart, xml,
    zertifikat, pin, pdf. Die PIN geht nur über die Standardeingabe.
    """
    # Eigener Prozess: Stürzt die Bibliothek ab, bleibt das Programm mit allen Eingaben am Leben.
    prozess = subprocess.Popen(
        [sys.executable, "-m", "ebilanz.eric"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=Path(__file__).parent.parent,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        aus, fehler = prozess.communicate(json.dumps(auftrag).encode("utf-8"), timeout=zeitlimit)
    except subprocess.TimeoutExpired:
        prozess.kill()
        prozess.communicate()
        return _abbruch(auftrag, f"ERiC hat nach {zeitlimit} Sekunden nicht geantwortet.")
    teile = aus.split(_MARKE)
    if len(teile) != 3:
        letzte = fehler.decode("utf-8", "replace").strip().splitlines()[-1:]
        return _abbruch(auftrag, "ERiC ist abgestürzt. " + " ".join(letzte))
    return json.loads(teile[1])


def _abbruch(auftrag: dict[str, Any], text: str) -> dict[str, Any]:
    if auftrag["art"] == "senden":
        return {"status": "unklar", "code": -1, "text": text, "meldungen": []}
    return {"status": "fehler", "code": -1, "text": text, "meldungen": []}


# -------------------------------------------------------------------- C-Schnittstelle


class DruckParameter(Structure):
    _fields_ = [
        ("version", c_uint32),
        ("vorschau", c_uint32),
        ("duplexDruck", c_uint32),
        ("pdfName", c_char_p),
        ("fussText", c_char_p),
        ("pdfCallback", c_void_p),
        ("pdfCallbackBenutzerdaten", c_void_p),
    ]


class VerschluesselungsParameter(Structure):
    _fields_ = [("version", c_uint32), ("zertifikatHandle", c_uint32), ("pin", c_char_p)]


_SIGNATUREN: dict[str, tuple[Any, list[Any]]] = {
    "EricInitialisiere": (c_int, [c_char_p, c_char_p]),
    "EricBeende": (c_int, []),
    "EricVersion": (c_int, [c_void_p]),
    "EricRueckgabepufferErzeugen": (c_void_p, []),
    "EricRueckgabepufferInhalt": (c_char_p, [c_void_p]),
    "EricRueckgabepufferFreigeben": (c_int, [c_void_p]),
    "EricHoleFehlerText": (c_int, [c_int, c_void_p]),
    "EricGetHandleToCertificate": (c_int, [POINTER(c_uint32), POINTER(c_uint32), c_char_p]),
    "EricCloseHandleToCertificate": (c_int, [c_uint32]),
    "EricBearbeiteVorgang": (
        c_int,
        [c_char_p, c_char_p, c_uint32, POINTER(DruckParameter), POINTER(VerschluesselungsParameter), c_void_p, c_void_p],
    ),
}


def signaturen_setzen(lib: Any) -> Any:
    for name, (ergebnis, argumente) in _SIGNATUREN.items():
        funktion = getattr(lib, name)
        funktion.restype, funktion.argtypes = ergebnis, argumente
    return lib


def _pfad(pfad: str | Path) -> bytes:
    """ERiC erwartet Pfade unter Windows in der Zeichentabelle des Systems, sonst in UTF-8."""
    try:
        return str(pfad).encode("mbcs" if sys.platform == "win32" else "utf-8", "strict")
    except UnicodeEncodeError as fehler:
        raise EricFehler(f"Der Pfad {pfad} enthält Zeichen, mit denen ERiC nicht umgehen kann.") from fehler


class Eric:
    """Eine ERiC-Sitzung. `lib` ist die geladene Bibliothek (im Test eine Nachbildung)."""

    def __init__(self, lib: Any, plugins: str | Path, protokoll: str | Path) -> None:
        self.lib = lib
        code = lib.EricInitialisiere(_pfad(plugins), _pfad(protokoll))
        if code != OK:
            raise EricFehler(f"ERiC ließ sich nicht starten (Fehler {code}).")

    def __enter__(self) -> "Eric":
        return self

    def __exit__(self, *_: object) -> None:
        self.lib.EricBeende()

    def _mit_puffer(self, funktion: Any, *argumente: Any) -> tuple[int, str]:
        puffer = self.lib.EricRueckgabepufferErzeugen()
        try:
            code = funktion(*argumente, puffer)
            return code, (self.lib.EricRueckgabepufferInhalt(puffer) or b"").decode("utf-8", "replace")
        finally:
            self.lib.EricRueckgabepufferFreigeben(puffer)

    def fehlertext(self, code: int) -> str:
        ergebnis, text = self._mit_puffer(self.lib.EricHoleFehlerText, code)
        return text if ergebnis == OK and text else f"ERiC-Fehler {code}"

    def version(self) -> str:
        _, xml = self._mit_puffer(self.lib.EricVersion)
        for e in _elemente(xml):
            if _lokal(e.tag) == "Bibliothek":
                felder = {_lokal(k.tag): (k.text or "") for k in e}
                if "ericapi" in felder.get("Name", "").lower():
                    # Schreibweise der Bibliothek: "45, 2, 6, 0"
                    return ".".join(re.findall(r"\d+", felder.get("Produktversion", "")))
        return ""

    def pruefen(self, xml: str, datenart: str) -> dict[str, Any]:
        return self._bearbeiten(xml, datenart, VALIDIERE | PRUEFE_HINWEISE)

    def senden(self, xml: str, datenart: str, zertifikat: str, pin: str, pdf: str) -> dict[str, Any]:
        handle = c_uint32()
        code = self.lib.EricGetHandleToCertificate(byref(handle), None, _pfad(zertifikat))
        if code != OK:
            return self._ergebnis("fehler", code, self.fehlertext(code))
        try:
            schluessel = VerschluesselungsParameter(3, handle.value, pin.encode("utf-8"))
            druck = DruckParameter(version=4, vorschau=0, duplexDruck=0, pdfName=_pfad(pdf))
            return self._bearbeiten(xml, datenart, VALIDIERE | SENDE | DRUCKE, druck, schluessel)
        finally:
            self.lib.EricCloseHandleToCertificate(handle.value)

    def _bearbeiten(
        self,
        xml: str,
        datenart: str,
        flags: int,
        druck: DruckParameter | None = None,
        schluessel: VerschluesselungsParameter | None = None,
    ) -> dict[str, Any]:
        lib = self.lib
        rueckgabe, antwort = lib.EricRueckgabepufferErzeugen(), lib.EricRueckgabepufferErzeugen()
        try:
            code = lib.EricBearbeiteVorgang(
                xml.encode("utf-8"),
                datenart.encode("ascii"),
                flags,
                byref(druck) if druck else None,
                byref(schluessel) if schluessel else None,
                rueckgabe,
                antwort,
            )
            rueck_xml = (lib.EricRueckgabepufferInhalt(rueckgabe) or b"").decode("utf-8", "replace")
            server_xml = (lib.EricRueckgabepufferInhalt(antwort) or b"").decode("utf-8", "replace")
        finally:
            lib.EricRueckgabepufferFreigeben(rueckgabe)
            lib.EricRueckgabepufferFreigeben(antwort)
        text = "" if code == OK else self.fehlertext(code)
        return auswerten(code, text, rueck_xml, server_xml, gesendet=bool(flags & SENDE))

    @staticmethod
    def _ergebnis(status: str, code: int, text: str) -> dict[str, Any]:
        return {"status": status, "code": code, "text": text, "meldungen": []}


def auswerten(code: int, text: str, rueckgabe: str, antwort: str, gesendet: bool) -> dict[str, Any]:
    """Ergebnis einordnen: ok | hinweise | fehler | abgelehnt | unklar."""
    meldungen = _regelmeldungen(rueckgabe)
    ergebnis: dict[str, Any] = {
        "code": code, "text": text, "meldungen": meldungen, "rueckgabe": rueckgabe, "serverantwort": antwort,
        "ticket": "",
    }  # fmt: skip
    for quelle in (antwort, rueckgabe):
        for e in _elemente(quelle):
            if _lokal(e.tag).lower() == "transferticket" and (e.text or "").strip():
                ergebnis["ticket"] = ergebnis["ticket"] or e.text.strip()
    if code == HINWEISE and not gesendet:
        ergebnis["status"] = "hinweise"
    elif code == PRUEF_FEHLER or (code != OK and not gesendet):
        ergebnis["status"] = "fehler"
    elif not gesendet:
        ergebnis["status"] = "ok"
    else:
        server = _serverantworten(antwort)
        abgelehnt = [t for c, t in server if c not in ("", "0")]
        if abgelehnt:
            ergebnis["status"] = "abgelehnt"
            ergebnis["text"] = "; ".join(dict.fromkeys(abgelehnt)) or text
        elif server and (code == OK or any(c == "0" for c, _ in server)):
            # Die Quittung des Servers zählt, auch wenn ERiC danach etwa beim Drucken scheitert.
            ergebnis["status"] = "ok"
        elif code // 1000 in (610001, 610201, 610301):
            # Fehler beim Prüfen, Verschlüsseln (falsche PIN) oder Lesen, ohne Antwort des Servers: Es ist nichts gesendet worden.
            ergebnis["status"] = "fehler"
        else:
            ergebnis["status"] = "unklar"
    return ergebnis


def _elemente(xml: str) -> list[ET.Element]:
    if not xml.strip() or "<!DOCTYPE" in xml:
        return []
    try:
        return list(ET.fromstring(xml.encode("utf-8")).iter())
    except ET.ParseError:
        return []


def _lokal(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _regelmeldungen(xml: str) -> list[dict[str, str]]:
    liste = []
    for e in _elemente(xml):
        art = _lokal(e.tag)
        if art in ("FehlerRegelpruefung", "Hinweis"):
            felder = {_lokal(k.tag): " ".join((k.text or "").split()) for k in e}
            liste.append(
                {
                    "art": "hinweis" if art == "Hinweis" else "fehler",
                    "text": felder.get("Text", "") or " ".join(v for v in felder.values() if v),
                    "feld": felder.get("Feldidentifikator", ""),
                    "id": felder.get("FachlicheFehlerId", "") or felder.get("FachlicheHinweisId", ""),
                }
            )
    return liste


def _serverantworten(xml: str) -> list[tuple[str, str]]:
    """(Code, Text) aus allen Rückgabeblöcken der Serverantwort."""
    ergebnis = []
    for e in _elemente(xml):
        if _lokal(e.tag) == "Rueckgabe":
            felder = {_lokal(k.tag): (k.text or "").strip() for k in e}
            ergebnis.append((felder.get("Code", ""), felder.get("Text", "")))
    return ergebnis


# ----------------------------------------------------------------------- Kindprozess


def _laden(pfad: Path) -> Any:
    os.environ["PATH"] = f"{pfad.parent}{os.pathsep}{os.environ.get('PATH', '')}"
    try:
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(pfad.parent))
        return signaturen_setzen(ctypes.CDLL(str(pfad)))
    except (OSError, AttributeError) as fehler:
        raise EricFehler(f"Die ERiC-Bibliothek ließ sich nicht laden: {fehler}") from fehler


def bearbeiten(auftrag: dict[str, Any], lib: Any = None) -> dict[str, Any]:
    pfad = Path(auftrag["bibliothek"])
    protokoll = Path(auftrag["protokoll"])
    protokoll.mkdir(parents=True, exist_ok=True)
    with Eric(lib or _laden(pfad), pfad.parent / "plugins", protokoll) as eric:
        version = eric.version()
        if version and int(version.split(".")[0]) < MINDESTVERSION:
            raise EricFehler(f"ERiC {version} ist zu alt. Gebraucht wird mindestens Version {MINDESTVERSION}.")
        if auftrag["art"] == "version":
            return {"status": "ok", "code": 0, "text": version, "meldungen": []}
        if auftrag["art"] == "pruefen":
            return eric.pruefen(auftrag["xml"], auftrag["datenart"])
        if auftrag["art"] == "senden":
            return eric.senden(
                auftrag["xml"], auftrag["datenart"], auftrag["zertifikat"], auftrag["pin"], auftrag["pdf"]
            )
    raise EricFehler(f"Unbekannter Auftrag: {auftrag['art']}")


if __name__ == "__main__":
    try:
        antwort_ = bearbeiten(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    except EricFehler as fehler_:
        antwort_ = {"status": "fehler", "code": -1, "text": str(fehler_), "meldungen": []}
    # Die Bibliothek darf selbst etwas ausgeben, auch noch beim Beenden. Gültig ist nur der Teil
    # zwischen den Marken. Als Bytes, damit Windows keine Zeilenenden umschreibt.
    sys.stdout.buffer.write(_MARKE + json.dumps(antwort_).encode("ascii") + _MARKE)
    sys.stdout.buffer.flush()
