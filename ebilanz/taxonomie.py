"""Amtliche HGB-Taxonomie einlesen.

Quelle ist das unveränderte XBRL-Paket der Finanzverwaltung (www.esteuer.de). Aus
ihm kommen alle Positionen, Beschriftungen, Pflichtangaben je Rechtsform und die
Rechenregeln. Im Programm selbst steht davon nichts fest verdrahtet.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import threading
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

XS = "{http://www.w3.org/2001/XMLSchema}"
LB = "{http://www.xbrl.org/2003/linkbase}"
XL = "{http://www.w3.org/1999/xlink}"
XBRLI = "{http://www.xbrl.org/2003/instance}"
LABEL_ROLLE = "http://www.xbrl.org/2003/role/label"
DOKU_ROLLEN = (
    "http://www.xbrl.org/2003/role/definitionGuidance",
    "http://www.xbrl.org/2003/role/documentation",
)

# Bei jeder Änderung am Cache-Aufbau erhöhen, sonst liest das Programm alte Dateien.
CACHE_VERSION = 4


@dataclass(frozen=True)
class Paket:
    version: str
    datum: str
    url: str
    sha256: str

    @property
    def dateiname(self) -> str:
        return f"hgb-{self.version}.zip"


_ESTEUER = "https://www.esteuer.de/download"
PAKETE = {
    "6.9": Paket(
        "6.9",
        "2025-04-01",
        f"{_ESTEUER}/taxonomie_20250618/german-gaap-taxonomy-v6.9-2025-04-01-xbrl.zip",
        "accd62202d73c036910fee118b30730f0392934afc9730617788e30a0480df87",
    ),
    "6.10": Paket(
        "6.10",
        "2026-04-01",
        f"{_ESTEUER}/taxonomie_20260615/germany-gaap-taxonomy-v6.10-2026-04-01-xbrl.zip",
        "de00ceaad0e532d238dea24a48160ec335422a3a71c38dd03c7b2b34b32fff76",
    ),
}


class TaxonomieFehler(Exception):
    pass


def version_fuer(beginn: date) -> str:
    """Taxonomie nach dem Beginn des Wirtschaftsjahres.

    6.9 gilt für Wirtschaftsjahre ab 2026 und darf für 2025 verwendet werden
    (BMF 10.06.2025), 6.10 gilt für Wirtschaftsjahre, die nach dem 31.12.2026
    beginnen (BMF 08.06.2026).
    """
    if beginn < date(2025, 1, 1):
        raise TaxonomieFehler(
            "Wirtschaftsjahre, die vor dem 01.01.2025 beginnen, werden nicht unterstützt. "
            "Dafür gelten ältere Taxonomien (6.8 und früher)."
        )
    return "6.10" if beginn > date(2026, 12, 31) else "6.9"


@dataclass
class Position:
    name: str
    label: str = ""
    doku: str = ""
    typ: str = ""
    saldo: str = ""  # debit | credit | ""
    zeitraum: str = ""  # instant | duration
    abstrakt: bool = False
    pflicht: str = ""  # M Mussfeld, S Summenmussfeld, R rechnerisch notwendig
    formen: tuple[str, ...] = ()  # EU, KSt, PG
    verfahren: str = "neutral"  # neutral | GKV | UKV
    unzulaessig: tuple[str, ...] = ()
    nur_sonderbilanz: bool = False
    tupel: tuple[tuple[str, int], ...] = ()  # (Kindelement, minOccurs)
    auswahl: str = ""  # Kopf der Ersetzungsgruppe, wenn das Element eine Auswahl ist

    @property
    def monetaer(self) -> bool:
        return self.typ == "monetaryItemType"


@dataclass
class Taxonomie:
    version: str
    datum: str
    gaap: dict[str, Position]
    gcd: dict[str, Position]
    # Rolle -> Kind -> (Summe, Gewicht)
    rechnung: dict[str, dict[str, tuple[str, float]]]
    # Rolle -> geordnete Liste (Element, Elternteil oder "", Tiefe)
    gliederung: dict[str, list[tuple[str, str, int]]] = field(default_factory=dict)

    @property
    def ns_gaap(self) -> str:
        return f"http://www.xbrl.de/taxonomies/de-gaap-ci-{self.datum}"

    @property
    def ns_gcd(self) -> str:
        return f"http://www.xbrl.de/taxonomies/de-gcd-{self.datum}"

    @property
    def schema_gaap(self) -> str:
        return f"{self.ns_gaap}/de-gaap-ci-{self.datum}-shell-fiscal.xsd"

    @property
    def schema_gcd(self) -> str:
        return f"{self.ns_gcd}/de-gcd-{self.datum}-shell.xsd"


# --------------------------------------------------------------------------- Bezug


def laden(version: str, ordner: Path, herunterladen: bool = False) -> Taxonomie:
    """Taxonomie aus dem Ordner lesen, auf Wunsch vorher von esteuer.de holen."""
    paket = PAKETE.get(version)
    if paket is None:
        raise TaxonomieFehler(f"Unbekannte Taxonomie-Version: {version}")
    zip_pfad = ordner / paket.dateiname
    if not zip_pfad.exists():
        if not herunterladen:
            raise TaxonomieFehler(
                f"Die Taxonomie {version} fehlt ({zip_pfad}). Bitte zuerst laden."
            )
        _holen(paket, zip_pfad)
    cache = ordner / f"hgb-{version}.v{CACHE_VERSION}.json"
    if cache.exists():
        try:
            return _aus_json(json.loads(cache.read_text("utf-8")))
        except (ValueError, KeyError, TypeError):
            cache.unlink(missing_ok=True)
    if _sha256(zip_pfad) != paket.sha256:
        raise TaxonomieFehler(
            f"Die Prüfsumme von {zip_pfad.name} stimmt nicht. Die Datei ist beschädigt oder "
            "nicht die amtliche Fassung. Bitte löschen und neu laden."
        )
    tax = _parsen(zip_pfad, paket)
    _atomar_schreiben(cache, json.dumps(_als_json(tax), ensure_ascii=False).encode("utf-8"))
    return tax


def _holen(paket: Paket, ziel: Path) -> None:
    ziel.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            with urllib.request.urlopen(paket.url, timeout=60) as antwort:
                daten = antwort.read(50_000_000)
                # Mit Größenangabe liefert read() bei einem Abbruch still den Anfang der Datei.
                if len(daten) < int(antwort.headers.get("Content-Length") or 0):
                    raise http.client.IncompleteRead(daten)
            break
        except (OSError, http.client.HTTPException) as fehler:
            grund = fehler
    else:
        raise TaxonomieFehler(
            f"Die amtliche Taxonomie ließ sich nicht laden ({grund}). Bitte die Internetverbindung prüfen, bei einem "
            "KI-Agenten auch dessen Netzzugang. Bei einem Zertifikatsfehler auf dem Mac hilft „Install Certificates.command“ "
            f"im Python-Ordner. Von Hand geht es auch: {paket.url} laden und unverändert als {ziel} speichern."
        ) from grund
    if hashlib.sha256(daten).hexdigest() != paket.sha256:
        raise TaxonomieFehler(
            f"Die geladene Taxonomie hat nicht die erwartete Prüfsumme und wurde verworfen. Bitte noch einmal versuchen. Kommt "
            f"das wieder, hat sich die Datei unter {paket.url} geändert oder jemand verändert sie unterwegs."
        )
    _atomar_schreiben(ziel, daten)


def _sha256(pfad: Path) -> str:
    return hashlib.sha256(pfad.read_bytes()).hexdigest()  # hashlib.file_digest gibt es erst ab Python 3.11


def _atomar_schreiben(ziel: Path, daten: bytes) -> None:
    neu = ziel.with_name(ziel.name + f".{os.getpid()}-{threading.get_ident()}.neu")
    neu.write_bytes(daten)
    try:
        os.replace(neu, ziel)
    except PermissionError:  # Windows: Ein gleichzeitiger Aufruf war schneller, seine Datei wird gerade gelesen
        neu.unlink(missing_ok=True)
        if not ziel.exists():
            raise


# -------------------------------------------------------------------------- Parsen

_PFLICHT = {
    "Mussfeld": "M",
    "Summenmussfeld": "S",
    "Rechnerisch notwendig, soweit vorhanden": "R",
}


def _lokal(ref: str) -> str:
    """'de-gaap-ci_bs.ass' oder 'de-gaap-ci:bs.ass' -> 'bs.ass'"""
    for praefix in ("de-gaap-ci", "de-gcd"):
        if ref.startswith(praefix):
            return ref[len(praefix) + 1 :]
    return ref


def _parsen(zip_pfad: Path, paket: Paket) -> Taxonomie:
    with zipfile.ZipFile(zip_pfad) as z:
        namen = z.namelist()

        def lesen(pfad: str) -> ET.Element:
            return ET.fromstring(z.read(pfad))

        def modul(kuerzel: str, schemas: list[str], label: list[str]) -> dict[str, Position]:
            basis = f"{kuerzel}-{paket.datum}/{kuerzel}-{paket.datum}"
            pos: dict[str, Position] = {}
            for s in schemas:
                _elemente(lesen(f"{basis}{s}.xsd"), pos)
            for lb in label:
                _beschriftungen(lesen(f"{basis}{lb}.xml"), pos)
            for ref in ("-reference-fiscal", "-dimensions-reference-fiscal"):
                if f"{basis}{ref}.xml" in namen:
                    _steuerregeln(lesen(f"{basis}{ref}.xml"), pos)
            return pos

        gcd = modul("de-gcd", [""], ["-label-de", "-label-guidance-de"])
        gaap = modul(
            "de-gaap-ci",
            ["", "-dimensions"],
            ["-label-de", "-dimensions-label-de", "-label-guidance-de"],
        )
        basis = f"de-gaap-ci-{paket.datum}/de-gaap-ci-{paket.datum}"
        rechnung: dict[str, dict[str, tuple[str, float]]] = {}
        gliederung: dict[str, list[tuple[str, str, int]]] = {}
        for name in namen:
            if not name.startswith(basis) or not name.endswith(".xml") or "-group" in name:
                continue
            rest = name[len(basis) :]
            if "calculation-" in rest:
                for rolle, boegen in _boegen(lesen(name), "calculation").items():
                    ziel = rechnung.setdefault(rolle, {})
                    for eltern, kind, _, gewicht in boegen:
                        ziel[kind] = (eltern, gewicht)
            elif rest.startswith("-presentation-") and "-gen" not in rest:
                for rolle, boegen in _boegen(lesen(name), "presentation").items():
                    gliederung[rolle] = _baum(boegen)
        gcd_pres = f"de-gcd-{paket.datum}/de-gcd-{paket.datum}-presentation.xml"
        for rolle, boegen in _boegen(lesen(gcd_pres), "presentation").items():
            gliederung["gcd:" + rolle] = _baum(boegen)
    return Taxonomie(paket.version, paket.datum, gaap, gcd, rechnung, gliederung)


def _elemente(wurzel: ET.Element, pos: dict[str, Position]) -> None:
    for e in wurzel.findall(XS + "element"):
        name = e.get("name")
        if not name:
            continue
        gruppe = e.get("substitutionGroup", "")
        p = Position(name=name)
        p.typ = (e.get("type") or "").split(":")[-1]
        p.saldo = e.get(XBRLI + "balance", "")
        p.zeitraum = e.get(XBRLI + "periodType", "")
        p.abstrakt = e.get("abstract") == "true"
        if gruppe and not gruppe.startswith(("xbrli:", "xbrldt:")):
            p.auswahl = _lokal(gruppe)
        if gruppe == "xbrli:tuple":
            p.tupel = tuple(
                (_lokal(k.get("ref", "")), int(k.get("minOccurs", "1")))
                for k in e.iter(XS + "element")
                if k.get("ref")
            )
        pos[name] = p


def _loks(wurzel: ET.Element) -> dict[str, str]:
    return {
        l.get(XL + "label", ""): _lokal(l.get(XL + "href", "").split("#")[-1])
        for l in wurzel.iter(LB + "loc")
    }


def _beschriftungen(wurzel: ET.Element, pos: dict[str, Position]) -> None:
    for link in wurzel.iter(LB + "labelLink"):
        loks = _loks(link)
        texte: dict[str, list[ET.Element]] = {}
        for l in link.iter(LB + "label"):
            texte.setdefault(l.get(XL + "label", ""), []).append(l)
        for bogen in link.iter(LB + "labelArc"):
            p = pos.get(loks.get(bogen.get(XL + "from", ""), ""))
            if p is None:
                continue
            for l in texte.get(bogen.get(XL + "to", ""), []):
                rolle = l.get(XL + "role", "")
                text = " ".join("".join(l.itertext()).split())
                if rolle == LABEL_ROLLE:
                    p.label = text
                elif rolle in DOKU_ROLLEN and not p.doku:
                    p.doku = text


def _steuerregeln(wurzel: ET.Element, pos: dict[str, Position]) -> None:
    for link in wurzel.iter(LB + "referenceLink"):
        loks = _loks(link)
        refs = {r.get(XL + "label", ""): r for r in link.iter(LB + "reference")}
        for bogen in link.iter(LB + "referenceArc"):
            p = pos.get(loks.get(bogen.get(XL + "from", ""), ""))
            r = refs.get(bogen.get(XL + "to", ""))
            if p is None or r is None:
                continue
            formen = []
            unzulaessig = list(p.unzulaessig)
            for teil in r:
                tag = teil.tag.split("}")[-1]
                wert = (teil.text or "").strip()
                if tag.startswith("legalForm") and wert == "true":
                    formen.append(tag[len("legalForm") :])
                elif tag == "fiscalRequirement":
                    p.pflicht = _PFLICHT.get(wert, "")
                elif tag == "typeOperatingResult":
                    p.verfahren = wert
                elif tag == "notPermittedFor":
                    unzulaessig.append(wert)
                elif tag == "onlyPermittedForSoBil_ErgBil":
                    p.nur_sonderbilanz = wert == "true"
            p.formen = tuple(formen)
            p.unzulaessig = tuple(unzulaessig)


def _boegen(wurzel: ET.Element, art: str) -> dict[str, list[tuple[str, str, float, float]]]:
    """Rolle -> [(Eltern, Kind, Reihenfolge, Gewicht)]"""
    ergebnis: dict[str, list[tuple[str, str, float, float]]] = {}
    for link in wurzel.iter(f"{LB}{art}Link"):
        rolle = link.get(XL + "role", "").rsplit("/", 1)[-1]
        loks = _loks(link)
        for b in link.iter(f"{LB}{art}Arc"):
            if b.get("use") == "prohibited":
                continue
            ergebnis.setdefault(rolle, []).append(
                (
                    loks[b.get(XL + "from", "")],
                    loks[b.get(XL + "to", "")],
                    float(b.get("order", "1")),
                    float(b.get("weight", "1")),
                )
            )
    return ergebnis


def _baum(boegen: list[tuple[str, str, float, float]]) -> list[tuple[str, str, int]]:
    kinder: dict[str, list[tuple[float, str]]] = {}
    alle_kinder = set()
    for eltern, kind, ordnung, _ in boegen:
        kinder.setdefault(eltern, []).append((ordnung, kind))
        alle_kinder.add(kind)
    liste: list[tuple[str, str, int]] = []
    pfad: set[str] = set()

    def gehen(knoten: str, eltern: str, tiefe: int) -> None:
        if knoten in pfad:
            return
        pfad.add(knoten)
        liste.append((knoten, eltern, tiefe))
        for _, kind in sorted(kinder.get(knoten, []), key=lambda k: k[0]):
            gehen(kind, knoten, tiefe + 1)
        pfad.discard(knoten)

    for wurzel in dict.fromkeys(e for e, *_ in boegen if e not in alle_kinder):
        gehen(wurzel, "", 0)
    return liste


# --------------------------------------------------------------------------- Cache


def _als_json(t: Taxonomie) -> dict:
    def pos(p: Position) -> dict:
        # Nur gesetzte Felder: hält den Cache klein
        return {k: v for k, v in p.__dict__.items() if v not in ("", (), False) and k != "name"}

    return {
        "version": t.version,
        "datum": t.datum,
        "gaap": {n: pos(p) for n, p in t.gaap.items()},
        "gcd": {n: pos(p) for n, p in t.gcd.items()},
        "rechnung": t.rechnung,
        "gliederung": t.gliederung,
    }


def _aus_json(d: dict) -> Taxonomie:
    def pos(n: str, f: dict) -> Position:
        f = dict(f)
        for k in ("formen", "unzulaessig"):
            if k in f:
                f[k] = tuple(f[k])
        if "tupel" in f:
            f["tupel"] = tuple((a, b) for a, b in f["tupel"])
        return Position(name=n, **f)

    return Taxonomie(
        d["version"],
        d["datum"],
        {n: pos(n, f) for n, f in d["gaap"].items()},
        {n: pos(n, f) for n, f in d["gcd"].items()},
        {r: {k: (v[0], v[1]) for k, v in b.items()} for r, b in d["rechnung"].items()},
        {r: [(a, b, c) for a, b, c in l] for r, l in d["gliederung"].items()},
    )
