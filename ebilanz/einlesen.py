"""Summen- und Saldenliste aus CSV, Excel oder aus der Zwischenablage lesen."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import PurePosixPath as Path

from .modell import Konto, ModellFehler, betrag_lesen, betrag_text

_SPALTEN = {
    "nummer": ("kontonummer", "kontonr", "ktonr", "konto", "kto", "nr", "nummer", "sachkonto", "account"),
    "name": (
        "bezeichnung", "kontobezeichnung", "kontenbezeichnung", "beschriftung", "kontobeschriftung",
        "kontoname", "name", "text", "description",
    ),
    "saldo": (
        "saldo", "endsaldo", "schlusssaldo", "saldoeur", "saldoineur", "endsaldoeur", "betrag",
        "schlussbestand", "endbestand", "balance",
    ),
    "soll": ("saldosoll", "sollsaldo", "endsaldosoll", "schlusssaldosoll", "saldosolleur", "saldos"),
    "haben": ("saldohaben", "habensaldo", "endsaldohaben", "schlusssaldohaben", "saldohabeneur", "saldoh"),
    "kennzeichen": ("sh", "sollhaben", "sollhabenkennzeichen", "shkz", "kennzeichen", "sollhabenkz"),
}  # fmt: skip


@dataclass
class Einlesung:
    konten: list[Konto] = field(default_factory=list)
    hinweise: list[str] = field(default_factory=list)


def dekodieren(daten: bytes) -> str:
    """Programme schreiben CSV meist als UTF-8 oder in der Windows-Zeichentabelle."""
    if daten[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return daten.decode("utf-16")
    try:
        return daten.decode("utf-8-sig")
    except UnicodeDecodeError:
        return daten.decode("cp1252", errors="replace")


def text_aus(daten: bytes, blatt: str = "") -> str:
    """Dateiinhalt als Tabellentext. Erkannt wird am Inhalt, nicht an der Dateiendung."""
    if daten.startswith(b"PK"):
        return _excel(daten, blatt)
    if daten.startswith(b"%PDF"):
        raise ModellFehler(
            "PDF kann das Programm nicht selbst lesen. Bitte als CSV oder Excel exportieren. Eine KI kann die "
            "Tabelle abschreiben: CSV mit den Spalten Konto;Bezeichnung;Saldo."
        )
    if daten.startswith(b"\xd0\xcf\x11\xe0"):
        raise ModellFehler("Das alte Excel-Format .xls wird nicht gelesen. Bitte als .xlsx oder CSV speichern.")
    return dekodieren(daten)


# „12 Summe 12“: Gruppensummen tragen manchmal eine Nummer, sind aber kein Konto.
_SUMMENZEILE = re.compile(r"(\w*summen?|konten(klasse|gruppe))\b", re.IGNORECASE)
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _excel(daten: bytes, gewuenscht: str = "") -> str:
    """Das Tabellenblatt mit der Saldenliste als Text mit Tabulatoren."""
    blaetter = tabellen(daten)
    if gewuenscht:
        passend = [b for b in blaetter if b[0] == gewuenscht]
        if not passend:
            raise ModellFehler(f"Das Blatt „{gewuenscht}“ gibt es nicht. Vorhanden: {', '.join(n for n, _ in blaetter)}")
    else:
        passend = [b for b in blaetter if _hat_kopf(b[1])]
        if len(passend) > 1:
            raise ModellFehler(
                f"Mehrere Blätter enthalten eine Saldenliste: {', '.join(n for n, _ in passend)}. Bitte nur das richtige "
                "nehmen: im Browser seinen Inhalt kopieren und einfügen, im Befehl „einlesen“ --blatt angeben."
            )
    zeilen = (passend or blaetter)[0][1]
    aus = io.StringIO()
    csv.writer(aus, delimiter="\t", lineterminator="\n").writerows(zeilen)
    return aus.getvalue()


def tabellen(daten: bytes) -> list[tuple[str, list[list[str]]]]:
    """Alle Blätter einer Excel-Datei: Name und Zeilen."""
    try:
        with zipfile.ZipFile(io.BytesIO(daten)) as z:
            if sum(i.file_size for i in z.infolist()) > 200_000_000:
                raise ModellFehler("Die Excel-Datei ist zu groß.")
            namen = z.namelist()
            texte = []
            if "xl/sharedStrings.xml" in namen:
                texte = [_xl_text(e) for e in _xml(z, "xl/sharedStrings.xml").iter(f"{_X}si")]
            blaetter = _xl_blaetter(z, namen)
            if not blaetter:
                raise ModellFehler("Das ist keine Excel-Tabelle.")
            return [(name, [_xl_zeile(r, texte) for r in _xml(z, teil).iter(f"{_X}row")]) for name, teil in blaetter]
    except ModellFehler:
        raise
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, ValueError, ArithmeticError) as fehler:
        raise ModellFehler("Die Excel-Datei ist beschädigt oder keine .xlsx-Datei.") from fehler


def _xl_blaetter(z: zipfile.ZipFile, namen: list[str]) -> list[tuple[str, str]]:
    """Name und Ort der Blätter in der Reihenfolge der Mappe."""
    gefunden = []
    if {"xl/workbook.xml", "xl/_rels/workbook.xml.rels"} <= set(namen):
        orte = {e.get("Id"): e.get("Target", "") for e in _xml(z, "xl/_rels/workbook.xml.rels")}
        for blatt in _xml(z, "xl/workbook.xml").iter(f"{_X}sheet"):
            verweis = next((w for k, w in blatt.items() if k.endswith("}id")), "")
            ort = orte.get(verweis, "")
            ort = ort.lstrip("/") if ort.startswith("/") else f"xl/{ort}"
            if ort in namen and "worksheets/" in ort:
                gefunden.append((blatt.get("name", ""), ort))
    if gefunden:
        return gefunden
    teile = sorted((n for n in namen if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)), key=lambda n: (len(n), n))
    return [(Path(n).stem, n) for n in teile]


def _xml(z: zipfile.ZipFile, name: str) -> ET.Element:
    inhalt = z.read(name)
    if b"<!DOCTYPE" in inhalt.replace(b"\0", b""):  # ohne Nullbytes, damit auch UTF-16 auffällt
        raise ModellFehler("Die Excel-Datei enthält unzulässige Angaben.")
    return ET.fromstring(inhalt)


def _xl_text(e: ET.Element) -> str:
    return "".join(t.text or "" for t in e.iter(f"{_X}t"))


def _xl_zeile(zeile: ET.Element, texte: list[str]) -> list[str]:
    felder: list[str] = []
    for zelle in zeile.iter(f"{_X}c"):
        spalte = 0
        for b in re.sub(r"[^A-Z]", "", zelle.get("r", "")):
            spalte = spalte * 26 + ord(b) - 64
            if spalte > 16384:  # XFD ist die letzte Spalte, die Excel kennt
                raise ModellFehler("Die Excel-Datei enthält unzulässige Angaben.")
        # Leere Zellen fehlen in der Datei und müssen aufgefüllt werden.
        felder += [""] * ((spalte or len(felder) + 1) - 1 - len(felder))
        art, wert = zelle.get("t", "n"), zelle.findtext(f"{_X}v") or ""
        if art == "s":
            text = texte[int(wert)]
        elif art == "inlineStr":
            text = _xl_text(zelle)
        elif not wert and art != "str" and zelle.find(f"{_X}f") is not None:
            text = "Formel ohne Ergebnis, Datei bitte in Excel öffnen und speichern"
        elif art == "n" and wert:
            zahl = Decimal(wert)
            if not zahl.is_finite() or zahl.adjusted() > 30:
                raise ModellFehler(f"Die Excel-Datei enthält eine unmögliche Zahl: {wert[:20]}")
            # Rundungsreste der Gleitkommazahlen (0,30000000000000004) verschwinden dabei.
            text = str(int(zahl)) if zahl == int(zahl) else f"{zahl:.2f}".replace(".", ",")
        else:
            text = wert
        felder.append(" ".join(text.split()))
    return felder


def saldenliste(text: str, laenge: int = 4, beginn: date | None = None, ende: date | None = None) -> Einlesung:
    """Konten lesen. `laenge` ist die Sachkontenlänge; längere Nummern sind Personenkonten.

    Mit `beginn` und `ende` des Wirtschaftsjahres fällt auf, wenn eine Spalte zu einem anderen Stichtag gehört.

    Personenkonten (einzelne Kunden und Lieferanten) werden übergangen, weil ihre Summe
    schon auf den Sammelkonten steht. Ein Haben-Saldo wird negativ gespeichert.
    """
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    trenner = max("\t;,", key=lambda t: sum(z.count(t) for z in text.splitlines()[:30]))
    zeilen = [[f.strip() for f in z] for z in csv.reader(io.StringIO(text), delimiter=trenner)]
    kopf, spalten = _kopfzeile(zeilen, ende)
    e = Einlesung()
    # Unter einer verbundenen Zelle „Saldo“ hat die zweite Spalte keine eigene Überschrift.
    benutzt = [next(iter(zeilen[kopf][spalten[s] :]), "") or s for s in ("saldo", "soll", "haben") if s in spalten]
    e.hinweise.append(f"Als Endsaldo gelesen: {', '.join(f'„{b}“' for b in benutzt)}.")
    gesehen: dict[str, Konto] = {}
    personenkonten = uebergangen = 0
    for nr, zeile in enumerate(zeilen[kopf + 1 :], kopf + 2):

        def feld(name: str) -> str:
            i = spalten.get(name)
            return zeile[i] if i is not None and i < len(zeile) else ""

        if not any(zeile):
            continue
        if trenner == "," and any(zeile[len(zeilen[kopf]) :]):
            raise ModellFehler(
                f"Zeile {nr} hat mehr Spalten als die Kopfzeile. Beträge mit Komma brauchen Anführungszeichen, oder die "
                "Spalten sind mit Semikolon zu trennen."
            )
        nummer = feld("nummer").replace(" ", "")
        if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+", nummer):
            nummer = nummer.replace(".", "")  # 1.200 mit Tausenderpunkt
        nummer = re.sub(r"\.0+$", "", nummer)
        summenzeile = len(nummer) < laenge and _SUMMENZEILE.match(feld("name"))
        if not re.fullmatch(r"[0-9]{1,9}", nummer) or summenzeile:
            uebergangen += 1  # Überschriften, Klassensummen, Fußzeilen
            continue
        if len(nummer) > laenge:
            personenkonten += 1
            continue
        nummer = nummer.zfill(laenge)  # Tabellenprogramme schneiden führende Nullen ab
        try:
            saldo = _saldo(feld, spalten)
        except ModellFehler as fehler:
            raise ModellFehler(f"Zeile {nr}, Konto {nummer}: {fehler}") from fehler
        if nummer in gesehen:
            raise ModellFehler(f"Zeile {nr}: Das Konto {nummer} kommt mehrfach vor.")
        konto = Konto(nummer, feld("name") or f"Konto {nummer}", saldo)
        gesehen[nummer] = konto
        if saldo:
            e.konten.append(konto)
    if not gesehen:
        raise ModellFehler("In der Datei wurden keine Sachkonten gefunden.")
    e.hinweise += _spalten_pruefen(zeilen[kopf], zeilen[kopf + 1 :], spalten, laenge, beginn, ende)
    if ohne := [n for n, k in gesehen.items() if not k.saldo]:
        rest = " und weitere" if len(ohne) > 20 else ""
        anzahl = "1 Konto ohne Saldo wurde" if len(ohne) == 1 else f"{len(ohne)} Konten ohne Saldo wurden"
        e.hinweise.append(
            f"{anzahl} weggelassen: {', '.join(ohne[:20])}{rest}. Anlagen, die in diesem Jahr abgingen oder voll "
            "abgeschrieben sind, gehören trotzdem in den Anlagenspiegel."
        )
    vortrag = [k for k in e.konten if re.match(r"90\d\d", k.nummer) and re.search(r"(salden|summen)vortr", k.name.lower())]
    if vortrag and not sum(k.saldo for k in vortrag):
        e.konten = [k for k in e.konten if k not in vortrag]
        soll = betrag_text(sum(k.saldo for k in vortrag if k.saldo > 0))
        e.hinweise.append(
            f"Vortragskonten ({', '.join(k.nummer for k in vortrag)}) sind nur Hilfskonten der Buchhaltung, ergeben zusammen "
            f"0,00 € und wurden weggelassen. Die Summen der Unterlage sind deshalb je {soll} € höher."
        )
    elif vortrag:
        e.hinweise.append(
            f"Die Vortragskonten ({', '.join(k.nummer for k in vortrag)}) ergeben zusammen nicht 0,00 €. Dann fehlen in der "
            "Buchhaltung Eröffnungswerte. Bitte dort klären, nicht zuordnen."
        )
    if not e.konten:
        raise ModellFehler("Kein Konto in der Datei hat einen Saldo.")
    if personenkonten:
        e.hinweise.append(
            f"{personenkonten} Personenkonten (mehr als {laenge} Stellen) wurden übergangen. Ihre Salden "
            "müssen auf den Sammelkonten für Forderungen und Verbindlichkeiten stehen."
        )
    if uebergangen:
        e.hinweise.append(f"{uebergangen} Zeilen ohne Kontonummer oder mit einer Zwischensumme wurden übergangen.")
    summe = sum(k.saldo for k in e.konten)
    if summe and all(k.saldo >= 0 for k in e.konten):
        e.hinweise.append(
            "Alle Salden sind positiv. Haben-Salden brauchen ein Minuszeichen, ein H oder eine eigene Spalte."
        )
    return e


class MehrdeutigeSpalten(ModellFehler):
    pass


def _hat_kopf(zeilen: list[list[str]]) -> bool:
    """Auch eine Liste mit unklaren Saldospalten zählt, sonst käme still ein anderes Blatt zum Zug."""
    try:
        _kopfzeile(zeilen)
    except MehrdeutigeSpalten:
        return True
    except ModellFehler:
        return False
    return True


# Weitere Überschriften für einen Saldo; allein sind sie zu ungenau, erst „_spalten_pruefen“ entscheidet.
_MIT_DATUM = ("saldoper", "saldozum", "saldoam", "saldokumuliert", "saldoaktuell")

# Wozu eine Spalte mit Beträgen sonst noch gut sein kann
_VORJAHR = re.compile(r"vorjahr|\bvj\b|vormonat|vorperiode")
_ANFANG = re.compile(r"vortrag|eröffnung|\banf|beginn|\balt\b|\b[ae]b\b|\b[ae]b-?(wert|bilanz)|\b0?1\.0?1\.")
_VERGLEICH = re.compile(r"abweich|differenz|\bdiff\b|veränder|\bplan\b|budget|%|prozent")
_BEWEGUNG = re.compile(
    r"\bsoll|\bhaben|\b[sh]\b|umsatz|umsätze|bewegung|verkehr|\bjvz\b|monat|quartal|zugang|zugänge|abgang|abgänge"
    r"|\b(jan|feb|mär|mrz|apr|mai|jun|jul|aug|sep|okt|nov|dez)"
)
_STAND = re.compile(r"sald|stand|best(and|\.|\b)|betrag|wert|balance")
_KEIN_BETRAG = re.compile(
    r"\b(datum|anzahl|buchung(en)?|(ust|mwst|vst|steuer)([- ]?(satz|schlüssel))?|steuersatz|schlüssel|kostenstelle|kst|kostenträger"
    r"|abteilung|jahr|periode|mandant|zeile|position|gegenkonto|sammelkonto|konto(art|typ|klasse|gruppe)?|klasse|gruppe"
    r"|kategorie|nummer|nr|id|menge|stück|kurs|bwa|skr ?\d*)\b"
)


def _stichtag(titel: str) -> tuple[date | None, int]:
    """Datum und Jahr aus einer Überschrift. Excel liefert ein Datum als Tageszahl: 46022 ist der 31.12.2025."""
    if m := re.search(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?!\d)", titel):
        teile = int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[2]), int(m[1])
    elif m := re.search(r"(?<!\d)(20\d\d)-(\d\d)-(\d\d)(?!\d)", titel):
        teile = int(m[1]), int(m[2]), int(m[3])
    elif m := re.search(r"(?<![\d.])4\d{4}(?![\d.])", titel):
        tag = date(1899, 12, 30) + timedelta(int(m[0]))
        return tag, tag.year
    else:
        m = re.search(r"(?<!\d)20\d\d(?!\d)", titel)
        return None, int(m[0]) if m else 0
    try:
        return date(*teile), teile[0]
    except ValueError:
        return None, 0


def _spalten_pruefen(
    kopf: list[str], zeilen: list[list[str]], spalten: dict[str, int], laenge: int, beginn: date | None, ende: date | None
) -> list[str]:
    """Sicherstellen, dass wirklich der Endsaldo gelesen wird, sonst MehrdeutigeSpalten.

    Jede übrige Spalte mit Beträgen muss erkennbar etwas anderes sein oder denselben Saldo zeigen. Eine Rückfrage zu viel
    kostet eine Minute; Anfangswerte oder Umsätze still als Endsaldo ergäben eine stimmige, aber falsche Bilanz.
    """
    rest = "Bitte nur Konto, Bezeichnung und den Endsaldo des Jahres stehen lassen."
    # Unter einer verbundenen Zelle haben die weiteren Spalten keine eigene Überschrift, am rechten Rand fehlt sie ganz.
    kopf = kopf + [""] * (max(map(len, zeilen), default=0) - len(kopf))
    titel, letzter = [], ""
    for f in kopf:
        letzter = f.lower() or letzter
        titel.append(letzter)
    zeigen = lambda j: f"„{kopf[j]}“" if kopf[j] else f"Spalte {j + 1}"  # noqa: E731
    gewaehlt = [spalten[s] for s in ("saldo", "soll", "haben") if s in spalten]
    schlicht = "soll" in spalten and not _STAND.search(titel[spalten["soll"]])

    # 1. Passt der Stichtag in der Überschrift zum Wirtschaftsjahr?
    bezug = ende
    for j in gewaehlt:
        tag, jahr = _stichtag(titel[j])
        jahre = {ende.year, (beginn or ende).year} if ende else {jahr}
        falsch = tag != ende if tag and ende else jahr and jahr not in jahre
        if falsch or _ANFANG.search(titel[j]) or _VORJAHR.search(titel[j]):
            zum = f" zum {ende:%d.%m.%Y}" if ende else ""
            raise MehrdeutigeSpalten(
                f"{zeigen(j)} ist nach der Überschrift nicht der Endsaldo{zum}. Ist es doch die richtige Spalte, die "
                f"Überschrift bitte in „Saldo“ ändern. {rest}"
            )
        bezug = bezug or tag or (date(jahr, 12, 31) if jahr else None)

    def betrag(zeile: list[str], j: int) -> int:
        try:
            return betrag_lesen(zeile[j]) if j < len(zeile) else 0
        except ModellFehler:
            return 0

    def konto(zeile: list[str]) -> bool:
        nummer = re.sub(r"[ .]", "", "".join(zeile[spalten["nummer"] : spalten["nummer"] + 1]))
        name = "".join(zeile[spalten["name"] : spalten["name"] + 1]) if "name" in spalten else ""
        return nummer.isdigit() and len(nummer) <= laenge and not (len(nummer) < laenge and _SUMMENZEILE.match(name))

    konten = [z for z in zeilen if konto(z)]
    uebrig = [
        j
        for j in range(len(titel))
        if j not in spalten.values() and any(betrag(z, j) for z in konten)
        and not (_KEIN_BETRAG.search(titel[j]) and not _STAND.search(titel[j]))
    ]  # fmt: skip

    # 2. Schlichte „Soll“ und „Haben“ sind Umsätze, wenn ein Konto beides hat.
    beides = schlicht and any(betrag(z, spalten["soll"]) and betrag(z, spalten["haben"]) for z in konten)
    if beides and uebrig:
        raise MehrdeutigeSpalten(
            "„Soll“ und „Haben“ sehen nach Umsätzen des Jahres aus, daneben stehen weitere Beträge "
            f"({', '.join(map(zeigen, uebrig))}). Mehrere Spalten könnten der Endsaldo sein. {rest}"
        )

    # 3. Ist jede übrige Spalte mit Beträgen erkennbar etwas anderes?
    def anderes(j: int) -> bool:
        if _VORJAHR.search(titel[j]) or _VERGLEICH.search(titel[j]):
            return True
        if schlicht:
            return False  # Anfangswerte daneben hießen: Soll und Haben sind Umsätze
        if "kum" in titel[j] and j > max(gewaehlt) and not any("kum" in titel[g] for g in gewaehlt):
            return False  # „Soll;Haben;Saldo;Soll kum.;Haben kum.“: Der Saldo links kann der eines Monats sein.
        tag, jahr = _stichtag(titel[j])
        if _ANFANG.search(titel[j]) or (bezug and (tag < bezug if tag else 0 < jahr < bezug.year)):
            return True
        return bool(_BEWEGUNG.search(titel[j])) and not _STAND.search(titel[j]) and not jahr

    def geld(j: int) -> bool:
        if _STAND.search(titel[j]) or any(_stichtag(titel[j])):
            return True
        return any(betrag(z, j) and (re.search(r"[,.]\d\d\b|-", z[j]) or betrag(z, j) >= 1000_00) for z in konten)

    def gleich(j: int) -> bool:
        return all(abs(betrag(z, j)) == abs(_saldo(lambda s, z=z: "".join(z[spalten[s] : spalten[s] + 1]) if s in spalten else "", spalten)) for z in konten)

    if unklar := [j for j in uebrig if geld(j) and not anderes(j) and not gleich(j)]:
        namen = ", ".join(map(zeigen, sorted({*gewaehlt, *unklar})))
        raise MehrdeutigeSpalten(f"Mehrere Spalten könnten der Endsaldo sein: {namen}. {rest}")
    if beides:
        return [
            "Manche Konten haben Soll und Haben zugleich, das sind also Umsätze. Gelesen wurde der Unterschied. Er ist nur "
            "dann der Endsaldo, wenn die Werte vom Jahresanfang schon in den Umsätzen stecken. Bitte prüfen."
        ]
    return []


def _kopfzeile(zeilen: list[list[str]], ende: date | None = None) -> tuple[int, dict[str, int]]:
    for i, zeile in enumerate(zeilen[:30]):
        namen = [re.sub(r"[^a-zäöüß]", "", f.lower()) for f in zeile]
        spalten = {}
        for ziel, moeglich in _SPALTEN.items():
            for m in moeglich:
                if m in namen:
                    spalten[ziel] = namen.index(m)
                    break
        if "nummer" not in spalten:
            continue
        if "name" not in spalten and "konto" in namen and namen.index("konto") != spalten["nummer"]:
            spalten["name"] = namen.index("konto")  # „Kontonummer;Konto;Saldo“
        salden = [j for j, n in enumerate(namen) if n in (*_SPALTEN["saldo"], *_MIT_DATUM) or (not n and any(_stichtag(zeile[j])))]
        # „Saldo 31.12.2025“ neben „Saldo 31.12.2024“: Der Abschlussstichtag entscheidet.
        am_ende = {j for j, f in enumerate(zeile) if ende and _stichtag(f)[0] == ende}
        paar = [[j for j in sorted(am_ende) if namen[j] in _SPALTEN[s]] for s in ("soll", "haben")]
        if len(einzeln := [j for j in salden if j in am_ende]) == 1:
            spalten["saldo"] = einzeln[0]
            spalten.pop("soll", None), spalten.pop("haben", None)
        elif [len(p) for p in paar] == [1, 1]:
            spalten.update(soll=paar[0][0], haben=paar[1][0])
        elif not {"saldo", "soll", "haben"} & spalten.keys():
            if {"soll", "haben"} <= set(namen):
                spalten.update(soll=namen.index("soll"), haben=namen.index("haben"))
            elif mit_datum := [j for j in salden if namen[j] in _MIT_DATUM]:
                spalten["saldo"] = mit_datum[0]
        if {"soll", "haben"} <= spalten.keys():
            spalten.pop("saldo", None)
        elif "saldo" not in spalten:
            continue
        # Zweite Kopfzeile unter einer verbundenen Zelle „Saldo“: Rechts daneben steht keine Überschrift, darunter schon.
        s, unten = spalten.get("saldo", 0), zeilen[i + 1] if i + 1 < len(zeilen) else []
        paar = unten[s : s + 2]
        verbunden = "saldo" in spalten and not "".join(zeile[s + 1 : s + 2]) and len(paar) == 2 and all(paar)
        if verbunden and not unten[spalten["nummer"]]:
            if [re.sub(r"[^a-z]", "", f.lower()) for f in paar] != ["soll", "haben"]:
                raise MehrdeutigeSpalten(
                    f"Unter „{zeile[s]}“ stehen mehrere Spalten: {', '.join(paar)}. Bitte nur Konto, Bezeichnung und den "
                    "Endsaldo des Jahres stehen lassen."
                )
            del spalten["saldo"]
            spalten.update(soll=s, haben=s + 1)
        if "saldo" in spalten and "kennzeichen" in spalten:
            del spalten["kennzeichen"]
            if (kz := _kennzeichen(zeile, namen, spalten)) is not None:
                spalten["kennzeichen"] = kz
        return i, spalten
    raise ModellFehler(
        "Die Kopfzeile wurde nicht erkannt. Gebraucht werden die Spalten Konto, Bezeichnung und Saldo "
        "(oder Saldo Soll und Saldo Haben)."
    )


def _kennzeichen(kopf: list[str], namen: list[str], spalten: dict[str, int]) -> int | None:
    """Das S/H zum gewählten Saldo. Es gehört zum Betrag links daneben, etwa in „EB-Wert;S/H;Saldo“ nicht zum Saldo."""
    kein_betrag = lambda j: not namen[j] and not any(_stichtag(kopf[j])) or namen[j] in ("währung", "eur", "euro", "whg")  # noqa: E731
    for j in (j for j, n in enumerate(namen) if n in _SPALTEN["kennzeichen"]):
        links = next((i for i in range(j - 1, -1, -1) if not kein_betrag(i)), None)
        if links == spalten["saldo"] or links in (spalten["nummer"], spalten.get("name")):
            return j
    return None


def _saldo(feld, spalten: dict[str, int]) -> int:
    if "soll" in spalten:
        # Manche Listen schreiben auch in die Habenspalte ein Minus; gemeint ist trotzdem Haben.
        return betrag_lesen(feld("soll")) - abs(betrag_lesen(feld("haben")))
    betrag = betrag_lesen(feld("saldo"))
    kennzeichen = feld("kennzeichen").strip().upper()[:1]
    if kennzeichen in ("S", "H"):
        return abs(betrag) if kennzeichen == "S" else -abs(betrag)
    return betrag


def unterschiede(alt: list[Konto], neu: list[Konto]) -> list[str]:
    """Salden, die sich beim erneuten Einlesen ändern, auch ergänzte und entfallene Konten."""
    a, b = ({k.nummer: k for k in liste if k.saldo} for liste in (alt, neu))
    return [
        f"{n} {(b.get(n) or a[n]).name} von {betrag_text(a[n].saldo if n in a else 0)} € "
        f"auf {betrag_text(b[n].saldo if n in b else 0)} €"
        for n in sorted(a.keys() | b.keys())
        if n not in a or n not in b or a[n].saldo != b[n].saldo
    ]


def verfallen(neu: list[Konto], alt: list[Konto]) -> list[str]:
    """Hinweis auf bewusste Zuordnungen, die „uebernehmen“ wegen des Vorzeichens nicht behalten konnte."""
    bewusst = {k.nummer for k in alt if k.position and not k.automatisch}
    nummern = [k.nummer for k in neu if not k.position and k.nummer in bewusst]
    hinweise = [f"Das Vorzeichen hat gewechselt, bitte neu zuordnen: {', '.join(nummern)}."] if nummern else []
    if fehlen := sorted(bewusst - {k.nummer for k in neu}):
        hinweise.append(
            "Diese Konten mit eigener Zuordnung fehlen in der neuen Liste oder haben dort keinen Saldo, die Zuordnung ist "
            f"entfallen: {', '.join(fehlen)}."
        )
    return hinweise


def uebernehmen(neu: list[Konto], alt: list[Konto]) -> int:
    """Bewusst vergebene Zuordnungen beim erneuten Einlesen behalten. Liefert ihre Anzahl.

    Unbestätigte Vorschläge aus der Tabelle verfallen: Sie entstehen gleich neu, und nach einem
    falsch gewählten Kontenrahmen wären sie falsch.
    """
    nach_nummer = {k.nummer: k for k in alt if k.position and not (k.vorschlag and k.automatisch)}
    notizen = {k.nummer: k.notiz for k in alt if not k.position or (k.vorschlag and k.automatisch)}
    anzahl = 0
    for k in neu:
        k.notiz = notizen.get(k.nummer, "")
        a = nach_nummer.get(k.nummer)
        # Bei gewechseltem Vorzeichen (Bank im Minus) passt die alte Position nicht mehr sicher.
        if a and (a.saldo > 0) == (k.saldo > 0):
            k.position, k.gesellschafter = a.position, a.gesellschafter
            k.kapitalart, k.bewegung, k.vorschlag, k.notiz = a.kapitalart, a.bewegung, a.vorschlag, a.notiz
            k.automatisch = a.automatisch
            anzahl += 1
    return anzahl
