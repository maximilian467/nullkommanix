"""ERiC-Anbindung gegen eine Nachbildung. Das echte ERiC braucht eine Hersteller-ID."""

import ctypes
import json
import zipfile
from pathlib import Path

import pytest

from ebilanz import ablage, eric, versand
from ebilanz.modell import ModellFehler
from tests.eric_nachbau import Nachbau
from tests.firmen import gmbh

SERVER = (
    "<Elster><TransferTicket>ab12cd</TransferTicket><RC><Rueckgabe><Code>{}</Code><Text>{}</Text></Rueckgabe></RC></Elster>"
)
REGEL = (
    "<EricBearbeiteVorgang><FehlerRegelpruefung><Feldidentifikator>bs.ass</Feldidentifikator>"
    "<FachlicheFehlerId>170195106</FachlicheFehlerId><Text>Der Kontennachweis fehlt.</Text></FehlerRegelpruefung>"
    "</EricBearbeiteVorgang>"
)


def _auftrag(tmp_path, art, **mehr):
    return {
        "art": art, "bibliothek": str(tmp_path / "ericapi.dll"), "protokoll": str(tmp_path / "log"),
        "datenart": "Bilanz_6.9", "xml": "<Elster>ä</Elster>", **mehr,
    }  # fmt: skip


def _senden(tmp_path, lib):
    mehr = {"zertifikat": str(tmp_path / "z.pfx"), "pin": "geheim", "pdf": str(tmp_path / "p.pdf")}
    return eric.bearbeiten(_auftrag(tmp_path, "senden", **mehr), lib)


def test_strukturgroessen():
    """Werte aus den veröffentlichten Kopfdateien für 64 Bit"""
    assert ctypes.sizeof(eric.DruckParameter) == 48
    assert ctypes.sizeof(eric.VerschluesselungsParameter) == 16


def test_pruefen_sendet_nicht(tmp_path):
    lib = Nachbau()
    assert eric.bearbeiten(_auftrag(tmp_path, "pruefen"), lib)["status"] == "ok"
    start, vorgang, ende = lib.aufrufe
    assert start[1].endswith(b"plugins") and ende == ("ende",)
    _, xml, datenart, flags, druck, schluessel = vorgang
    assert xml.decode("utf-8") == "<Elster>ä</Elster>" and datenart == b"Bilanz_6.9"
    assert flags & eric.VALIDIERE and not flags & eric.SENDE
    assert druck is None and schluessel is None
    assert not lib.puffer, "Alle Puffer müssen freigegeben sein"


def test_regelfehler(tmp_path):
    r = eric.bearbeiten(_auftrag(tmp_path, "pruefen"), Nachbau(eric.PRUEF_FEHLER, REGEL))
    assert r["status"] == "fehler"
    assert r["meldungen"] == [
        {"art": "fehler", "text": "Der Kontennachweis fehlt.", "feld": "bs.ass", "id": "170195106"}
    ]


def test_senden(tmp_path):
    lib = Nachbau(antwort=SERVER.format(0, ""))
    r = _senden(tmp_path, lib)
    assert (r["status"], r["ticket"]) == ("ok", "ab12cd")
    vorgang = next(a for a in lib.aufrufe if a[0] == "vorgang")
    assert vorgang[3] & eric.SENDE and vorgang[3] & eric.VALIDIERE
    assert vorgang[4][0] == 4 and vorgang[4][1].endswith(b"p.pdf")
    assert vorgang[5] == (3, 77, b"geheim")
    assert ("zertifikat zu", 77) in lib.aufrufe and not lib.puffer


@pytest.mark.parametrize(
    "code, antwort, status",
    [
        (610101292, SERVER.format("050", "Abgelehnt"), "abgelehnt"),
        (0, SERVER.format("050", "Abgelehnt"), "abgelehnt"),
        (610101200, "", "unklar"),
        (0, "", "unklar"),  # Erfolg ohne Antwort des Servers ist kein Nachweis
        (610001002, "", "fehler"),
        (610201106, "", "fehler"),  # falsche PIN: verschlüsselt wird vor dem Senden
        (610501004, SERVER.format(0, ""), "ok"),  # Quittung zählt, auch wenn danach das Drucken scheitert
        (610001003, SERVER.format(0, ""), "ok"),
    ],
)
def test_ausgang_einer_uebermittlung(tmp_path, code, antwort, status):
    assert _senden(tmp_path, Nachbau(code, REGEL if code == 610001002 else "", antwort))["status"] == status


def test_falsche_zertifikatsdatei_sendet_nicht(tmp_path):
    lib = Nachbau(zertifikat=610201016)
    assert _senden(tmp_path, lib)["status"] == "fehler"
    assert not [a for a in lib.aufrufe if a[0] == "vorgang"]


def test_zu_alte_version(tmp_path):
    with pytest.raises(eric.EricFehler, match="zu alt"):
        eric.bearbeiten(_auftrag(tmp_path, "pruefen"), Nachbau(version="43, 1, 2, 0"))


def test_kindprozess_ohne_bibliothek(tmp_path):
    r = eric.ausfuehren(_auftrag(tmp_path, "pruefen"))
    assert r["status"] == "fehler" and "nicht laden" in r["text"]


def test_kindprozess_liefert_das_ergebnis(tmp_path, monkeypatch):
    """Echter Kindprozess und echte Standardausgabe, nur die Bibliothek ist nachgebildet."""
    starter = tmp_path / "starter.py"
    starter.write_text(
        "import runpy, ctypes, tests.eric_nachbau as n\n"
        "nachbau = n.Nachbau(antwort='<E><TransferTicket>äb1</TransferTicket><Rueckgabe><Code>0</Code></Rueckgabe></E>')\n"
        "ctypes.CDLL = lambda pfad: nachbau\n"
        "print('Ausgabe der Bibliothek')\n"
        "runpy.run_module('ebilanz.eric', run_name='__main__')\n",
        "utf-8",
    )
    echt = eric.subprocess.Popen

    def starten(befehl, **mehr):
        assert befehl[1:] == ["-m", "ebilanz.eric"]
        mehr["env"]["PYTHONPATH"] = str(mehr["cwd"])
        return echt([befehl[0], str(starter)], **mehr)

    monkeypatch.setattr(eric.subprocess, "Popen", starten)
    mehr = {"zertifikat": str(tmp_path / "z.pfx"), "pin": "gehäim", "pdf": str(tmp_path / "p.pdf")}
    r = eric.ausfuehren(_auftrag(tmp_path, "senden", **mehr))
    assert (r["status"], r["ticket"]) == ("ok", "äb1"), r


def _paket(pfad: Path, *mehr: str) -> Path:
    name = eric._BIBLIOTHEK[eric.platform.system()]
    dateien = [f"E/W/dll/{name}", "E/W/dll/plugins/checkBilanz_6_9.dll", "E/W/dll/plugins/checkESt_2025.dll",
               "E/W/lizenz.pdf", "E/W/beispiel/x.c", *mehr]  # fmt: skip
    with zipfile.ZipFile(pfad, "w") as z:
        for d in dateien:
            z.writestr(d, d)
    return pfad


def test_entpacken_nur_das_noetige(tmp_path):
    ziel = eric.entpacken(_paket(tmp_path / "eric.jar"), tmp_path / "eric")
    assert sorted(p.name for p in ziel.rglob("*") if p.is_file()) == sorted(
        ["checkBilanz_6_9.dll", eric._BIBLIOTHEK[eric.platform.system()], "lizenz.pdf"]
    )
    assert eric.bibliothek(ziel)


@pytest.mark.parametrize("boese", ["E/W/dll/../../../x.dll", "/x.dll", "C:/x.dll", "E/W/dll/..\\x.dll"])
def test_entpacken_bleibt_im_ordner(tmp_path, boese):
    with pytest.raises(eric.EricFehler):
        eric.entpacken(_paket(tmp_path / "eric.jar", boese), tmp_path / "eric")
    assert not list(tmp_path.rglob("x.dll"))


# --------------------------------------------------- Ablauf mit Protokoll


def freigegeben(**mehr):
    p = gmbh()
    for k, v in mehr.items():
        setattr(p.abschluss, k, v)
    p.freigeben()
    return p


@pytest.fixture
def eingerichtet(tmp_path, monkeypatch):
    """Fertig eingerichtet; statt eines Kindprozesses antwortet die Nachbildung."""
    ziel = eric.entpacken(_paket(tmp_path / "eric.jar"), tmp_path / "eric")
    versand.einrichten(str(ziel), "12345")
    ablage.einstellungen_aendern(eric_lizenz="2026-01-01")
    (tmp_path / "z.pfx").write_bytes(b"x")
    zustand = {"lib": Nachbau(antwort=SERVER.format(0, "")), "pfx": str(tmp_path / "z.pfx")}
    monkeypatch.setattr(eric, "ausfuehren", lambda auftrag: eric.bearbeiten(auftrag, zustand["lib"]))
    return zustand


def test_eric_nie_aus_den_unterlagen(tmp_path, monkeypatch):
    """ERiC ist ein Programm und bekommt die PIN; ein untergeschobenes Paket darf nicht geladen werden."""
    monkeypatch.setattr(ablage, "EINGANG", tmp_path / "eingang")
    (tmp_path / "eingang" / "post").mkdir(parents=True)
    paket = _paket(tmp_path / "eingang" / "post" / "ERiC.jar")
    for pfad in (paket, tmp_path / "eingang", tmp_path / "x" / ".." / "eingang" / "post" / "ERiC.jar"):
        with pytest.raises(ModellFehler, match="keine Unterlage"):
            versand.einrichten(str(pfad))
    assert not versand.voraussetzungen()["eric"]


def test_ohne_einrichtung_geht_nichts():
    with pytest.raises(ModellFehler, match="ERiC"):
        versand.pruefen(gmbh())


def test_test_und_echtfall_sind_getrennt(eingerichtet):
    versand.pruefen(gmbh())
    versand.senden(gmbh(), eingerichtet["pfx"], "geheim", echt=False)
    versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)
    xml = [a[1] for a in eingerichtet["lib"].aufrufe if a[0] == "vorgang"]
    assert [b"<Testmerker>700000004</Testmerker>" in x for x in xml] == [True, True, False]


def test_ohne_freigabe_kein_echter_versand(eingerichtet):
    p = freigegeben()
    p.konten[0].notiz = "nachträglich geändert"
    for projekt in (gmbh(), p):
        with pytest.raises(ModellFehler, match="freigeben"):
            versand.senden(projekt, eingerichtet["pfx"], "geheim", echt=True)
    assert not eingerichtet["lib"].aufrufe


def test_pin_steht_in_keiner_datei(eingerichtet, datenordner):
    versand.senden(gmbh(), eingerichtet["pfx"], "PIN-4711-geheim", echt=False)
    dateien = [p for p in datenordner.rglob("*") if p.is_file()]
    assert dateien and not [p for p in dateien if b"PIN-4711-geheim" in p.read_bytes()]


def test_kein_doppelter_versand(eingerichtet):
    versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)
    with pytest.raises(ModellFehler, match="schon übermittelt"):
        versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)
    assert versand.senden(freigegeben(stand="B"), eingerichtet["pfx"], "geheim", echt=True)["status"] == "ok"
    with pytest.raises(ModellFehler, match="Genau diese Fassung"):
        versand.senden(freigegeben(stand="B"), eingerichtet["pfx"], "geheim", echt=True)
    neu = freigegeben(stand="B")
    neu.unternehmen.telefon = "0221 1"
    neu.freigeben()
    assert versand.senden(neu, eingerichtet["pfx"], "geheim", echt=True)["status"] == "ok"


def test_falsche_pin_sperrt_nicht(eingerichtet):
    eingerichtet["lib"] = Nachbau(610201106)
    assert versand.senden(freigegeben(), eingerichtet["pfx"], "falsch", echt=True)["status"] == "fehler"
    eingerichtet["lib"] = Nachbau(antwort=SERVER.format(0, ""))
    assert versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)["status"] == "ok"


def test_unklarer_ausgang_sperrt_bis_zur_klaerung(eingerichtet):
    eingerichtet["lib"] = Nachbau(610101200)
    r = versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)
    assert r["status"] == "unklar"
    eingerichtet["lib"] = Nachbau(antwort=SERVER.format(0, ""))
    with pytest.raises(ModellFehler, match="unklar"):
        versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)
    versand.klaeren(r["ordner"], angekommen=False)
    assert versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)["status"] == "ok"


def test_absturz_beim_senden_gilt_als_unklar(eingerichtet, monkeypatch):
    def absturz(auftrag):
        raise RuntimeError("Strom weg")

    monkeypatch.setattr(eric, "ausfuehren", absturz)
    with pytest.raises(RuntimeError):
        versand.senden(freigegeben(), eingerichtet["pfx"], "geheim", echt=True)
    assert json.loads((Path(ablage.protokolle()[0]["ordner"]) / "protokoll.json").read_text("utf-8"))["status"] == "gestartet"
    assert versand.schon_gesendet(gmbh())


def test_unfertiger_abschluss_wird_nicht_gesendet(eingerichtet):
    p = gmbh()
    p.konten[0].saldo += 1
    with pytest.raises(ModellFehler):
        versand.senden(p, eingerichtet["pfx"], "geheim", echt=False)
    assert not eingerichtet["lib"].aufrufe


def test_pfade_gelten_auch_in_einem_anderen_ordner(tmp_path, monkeypatch):
    """ERiC läuft in einem eigenen Prozess mit eigenem Arbeitsordner."""
    monkeypatch.chdir(tmp_path)
    Path("z.pfx").write_bytes(b"x")
    versand.einrichten(zertifikat='"z.pfx"')
    assert ablage.einstellungen()["zertifikat"] == str((tmp_path / "z.pfx").resolve())
    versand.einrichten(zertifikat="")
    assert ablage.einstellungen()["zertifikat"] == ""
    with pytest.raises(ModellFehler, match="Pfad zum ERiC-Paket"):
        versand.einrichten(eric_pfad=" ")


def test_genannter_eric_pfad_laesst_sich_wieder_angeben(eingerichtet):
    pfad = versand.voraussetzungen()["eric"]
    assert Path(pfad).is_file()
    versand.einrichten(eric_pfad=pfad)
    assert versand.voraussetzungen()["eric"] == pfad
