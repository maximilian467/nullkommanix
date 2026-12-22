"""Befehle für KI-Agenten, und ob die Anleitung zu ihnen passt."""

import io
import json
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from ebilanz import __main__ as start
from ebilanz import ablage, agent, ansicht, kontenrahmen, server
from ebilanz.einlesen import saldenliste, text_aus
from ebilanz.modell import Gesellschafter, Konto, ModellFehler, Notiz, Projekt
from tests.firmen import ALLE, gmbh

WURZEL = Path(__file__).parent.parent


@pytest.fixture
def ruf(monkeypatch, capsys):
    """Befehl ausführen wie in der Kommandozeile: (Rückgabewert, Antwort)."""

    def aufruf(*worte, eingabe=None):
        monkeypatch.setattr(sys, "argv", ["ebilanz", *map(str, worte)])
        if eingabe is not None:
            monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(eingabe).encode())))
        monkeypatch.setattr(sys.stdout, "reconfigure", lambda **_: None, raising=False)
        monkeypatch.setattr(sys.stderr, "reconfigure", lambda **_: None, raising=False)
        code = start.main()
        return code, json.loads(capsys.readouterr().out)

    return aufruf


@pytest.fixture
def angelegt(ruf, tmp_path):
    """Neues GmbH-Projekt mit eingelesener Saldenliste des Beispiels."""
    ruf("neu", "Test 2025", "--rechtsform", "GMBH", "--beginn", "2025-01-01", "--ende", "31.12.2025")
    zeilen = ["Konto;Bezeichnung;Saldo"]
    zeilen += [f"{k.nummer};{k.name};{k.saldo / 100:.2f}".replace(".", ",") for k in gmbh().konten if k.saldo]
    (tmp_path / "susa.csv").write_text("\n".join(zeilen), "utf-8")
    code, antwort = ruf("einlesen", tmp_path / "susa.csv", "--rahmen", "SKR03")
    assert code == 0 and antwort["unterschied"] == "0,00"
    return antwort


def _angaben():
    p = gmbh()
    euro = lambda cent: f"{cent / 100:.2f}"  # noqa: E731
    return {
        "unternehmen": {
            "name": p.unternehmen.name, "strasse": "Musterweg", "hausnummer": "1a", "plz": "50667", "ort": "Köln",
            "steuernummer": "215/0123/4567", "bundesland": "Nordrhein-Westfalen",
        },
        "abschluss": {"betriebsvermoegen_vorjahr": "38.000,00", "ausschuettungen": 10000},
        "anlagen": {
            a.position: {k: euro(v) for k, v in vars(a).items() if k != "position" and v} for a in p.anlagen
        },
        "kontrolle": {"bilanzsumme": "78.000,00", "jahresergebnis": 28000.0, "quelle": "Bilanz.pdf"},
    }  # fmt: skip


def test_vom_eingang_zur_fertigen_bilanz(ruf, angelegt):
    assert angelegt["offene_konten"] == []
    code, antwort = ruf("eintragen", "-", eingabe=_angaben())
    p = antwort["pruefung"]
    assert code == 0, p["fehler"]
    assert (p["bilanzsumme"], p["jahresergebnis"]) == ("78.000,00", "28.000,00")
    assert not p["freigegeben"] and "uebersicht" in p["naechster_schritt"]
    assert not [w for w in p["warnung"] if "laut Bilanz.pdf" in w]


def test_abweichung_von_der_buchhaltung_faellt_auf(ruf, angelegt):
    angaben = _angaben()
    angaben["kontrolle"]["bilanzsumme"] = "78.000,01"
    warnungen = ruf("eintragen", "-", eingabe=angaben)[1]["pruefung"]["warnung"]
    assert any("laut Bilanz.pdf aber 78.000,01" in w for w in warnungen)


def test_fehler_kommen_gesammelt_und_nichts_wird_geaendert(ruf, angelegt):
    vorher = ablage.projekt_stand("Test 2025")
    falsch = {
        "unternehmen": {"nahme": "x", "ort": "Bonn"},
        "konten": {
            "1200": "bs.ass.currAss.cashEquiv.bnak", "7777": {"saldo": 1}, "8400": {"vorschlag": False, "automatisch": True},
            "4210": {"saldo": ""},
        },
        "gewinnermittlung": {"fpl.x": 1},
        "kontn": {},
    }  # fmt: skip
    code, antwort = ruf("eintragen", "-", eingabe=falsch)
    text = " ".join(antwort["fehler"])
    assert code == 2 and len(antwort["fehler"]) == 8, antwort
    for teil in ("Gemeint: name", "Gemeint: konten", "cashEquiv.bank", "7777", "nur der Mensch", "Der Betrag ist leer"):
        assert teil in text, teil
    assert ablage.projekt_stand("Test 2025") == vorher


def test_eingriffe_in_salden_werden_vermerkt(ruf, angelegt):
    ruf("eintragen", "-", eingabe={"konten": {"1200": {"saldo": "1,00"}, "1000": None, "1010": {"name": "Neu", "saldo": 5}}})
    p = ablage.projekt_lesen("Test 2025")
    texte = " ".join(n.text for n in p.notizen if not n.geklaert)
    assert "1200 Bank wurde von 41.499,50 € auf 1,00 €" in texte
    assert "1000 Kasse (250,00 €) wurde entfernt" in texte and "1010 Neu (5,00 €) wurde ergänzt" in texte


def test_zuordnung_durch_ki_bleibt_vorschlag(ruf, angelegt):
    p = ablage.projekt_lesen("Test 2025")
    p.freigeben()
    ablage.projekt_schreiben("Test 2025", p)
    ziel = "is.netIncome.regular.operatingTC.otherCost.misc"
    angabe = {"konten": {"4210": {"position": ziel, "notiz": "Test"}}}
    code, antwort = ruf("eintragen", "-", eingabe=angabe)
    if code == 2:  # Name der Auffangposition aus der Suche holen, falls die Taxonomie ihn ändert
        pytest.fail(str(antwort))
    p = ablage.projekt_lesen("Test 2025")
    konto = next(k for k in p.konten if k.nummer == "4210")
    assert konto.vorschlag and konto.notiz == "Test" and not p.freigegeben


def test_kapitalkonten_der_personengesellschaft(ruf):
    ablage.projekt_schreiben("KG", ALLE["gmbh-co-kg"](), neu=True)
    falsch = {"konten": {"1900": {"position": "kapitalkonto", "gesellschafter": "9", "bewegung": "raus"}}}
    code, antwort = ruf("eintragen", "-", eingabe=falsch)
    assert code == 2 and "Nummer eines Gesellschafters" in antwort["fehler"][0]
    richtig = {"konten": {"1900": {"position": "kapitalkonto", "gesellschafter": "2", "kapitalart": "VK", "bewegung": "entnahme"}}}
    assert ruf("eintragen", "-", eingabe=richtig)[0] == 0


def test_suche_nennt_namenstreffer_zuerst(ruf, angelegt):
    r = ruf("positionen", "Miete", "--bereich", "GuV")[1]
    assert "Miet" in r["positionen"][0]["kurz"]
    assert "Allgemeiner" in ruf("positionen", "gibtesnicht")[1]["hinweis"]


@pytest.mark.parametrize("version", ["6.9", "6.10"])
@pytest.mark.parametrize("form, ohne", [("KSt", set()), ("EU", {"2970", "3510"}), ("PG", {"2970"})])
def test_stichworte_fuehren_immer_zu_einer_position(version, form, ohne):
    tax = ablage.taxonomie(version)
    for zeile in kontenrahmen._STICHWORTE.strip().splitlines():
        nummer = zeile.split()[0]
        ziele = kontenrahmen._ziel("SKR04", nummer, 4).split("|")
        assert any(kontenrahmen.aufloesen(tax, form, "GKV", z) for z in ziele) != (nummer in ohne), zeile


@pytest.mark.parametrize("version", ["6.9", "6.10"])
def test_korrekturworte_gehoeren_zu_echten_korrekturen(version):
    namen = {k["name"] for k in ansicht.korrekturfelder(ablage.taxonomie(version), "EU")}
    assert not ansicht._KORREKTURWORTE.keys() - namen


def test_korrekturen_unter_ueblichem_namen(ruf):
    ruf("neu", "E", "--rechtsform", "EU", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    for wort, ende in (("Gewerbesteuer", "tradeTaxEStG4_5b"), ("Bewirtung", "EStG4_7"), ("Investitionsabzugsbetrag", "")):
        treffer = ruf("positionen", wort, "--bereich", "Korrektur")[1]["positionen"]
        assert treffer and treffer[0]["korrektur"].endswith(ende), wort


def test_suche_versteht_uebliche_woerter(ruf, angelegt):
    def erster(wort):
        return ruf("positionen", wort)[1]["positionen"][0]

    assert "Geschäftsausstattung" in erster("Ladeneinrichtung")["kurz"]
    assert "Kommunikation" in erster("Porto")["kurz"]
    skonto = [p["kurz"] for p in ruf("positionen", "Skonto", "--bereich", "GuV")[1]["positionen"][:2]]
    assert any("Wareneinkauf" in k for k in skonto) and any("Betriebsstoffe" in k for k in skonto)  # nicht „Verrechnungskonto“
    assert set(erster("Porto")) <= {"position", "kurz", "pfad", "bereich", "doku"}


def _susa(tmp_path, konten):
    datei = tmp_path / "liste.csv"
    zeilen = ["Konto;Bezeichnung;Saldo", *(f"{n};{t};{b}" for n, t, b in konten)]
    datei.write_text("\n".join(zeilen), "utf-8")
    return datei


SKR04 = [("1800", "Bank", 700), ("4400", "Erlöse 19 %", -1000), ("6310", "Miete", 250), ("6815", "Bürobedarf", 50)]


def test_falscher_kontenrahmen_bleibt_nicht_haengen(ruf, angelegt, tmp_path):
    datei = _susa(tmp_path, SKR04)
    r = ruf("einlesen", datei, "--rahmen", "SKR03")[1]
    assert "SKR04" in r["hinweise"][0] and "Achtung" in r["hinweise"][0]
    ziel = "is.netIncome.regular.operatingTC.otherCost.misc"
    ruf("eintragen", "-", eingabe={"konten": {"6815": {"position": ziel, "notiz": "Bewusst so."}}})
    r = ruf("einlesen", datei)[1]
    assert r["rahmen"] == "SKR04" and r["zuordnungen_behalten"] == 1 and r["offene_konten"] == []
    k = {k["nummer"]: k for k in ruf("konten")[1]["konten"]}
    assert "Kassenbestand" in k["1800"]["bedeutet"] and "Umsatzerlöse" in k["4400"]["bedeutet"]
    assert k["6815"]["position"] == ziel and k["6815"]["notiz"] == "Bewusst so."


def test_unbekannter_kontenrahmen_wird_nicht_geraten(ruf, angelegt, tmp_path):
    datei = _susa(tmp_path, [("2800", "Bank", 100), ("5000", "Umsatzerlöse", -100)])  # Industriekontenrahmen
    r = ruf("einlesen", datei)[1]
    assert r["rahmen"] == "keiner" and len(r["offene_konten"]) == 2 and "nicht erkannt" in r["hinweise"][0]


@pytest.mark.parametrize("name", ALLE)
def test_kontenrahmen_der_beispiele(name):
    assert kontenrahmen.erkennen(ALLE[name]().konten) == "SKR03"


def test_ug_wird_an_die_ruecklage_erinnert(ruf, angelegt):
    ruf("eintragen", "-", eingabe=_angaben())
    assert not any("§ 5a" in h for h in ruf("pruefen")[1]["hinweis"])
    ruf("eintragen", "-", eingabe={"unternehmen": {"rechtsform": "UG"}, "konten": {"0800": {"saldo": -1000}}})
    assert any("7.000,00 €" in h and "§ 5a" in h for h in ruf("pruefen")[1]["hinweis"])


def test_erneutes_einlesen_vermerkt_neue_salden(ruf, angelegt, tmp_path):
    ruf("eintragen", "-", eingabe={"konten": {"1200": {"notiz": "Kontoauszug liegt bei"}}})
    p = ablage.projekt_lesen("Test 2025")
    p.freigeben()
    ablage.projekt_schreiben("Test 2025", p)
    datei = tmp_path / "susa.csv"
    assert ruf("einlesen", datei)[1]["salden_geaendert"] == []
    assert ablage.projekt_lesen("Test 2025").freigegeben  # dieselbe Liste noch einmal ändert nichts
    bank = next(k for k in p.konten if k.nummer == "1200")
    alt = f"{bank.saldo / 100:.2f}".replace(".", ",")
    datei.write_text(datei.read_text("utf-8").replace(f"{alt}", "1,00").replace("4830;", "4831;"), "utf-8")
    antwort = ruf("einlesen", datei)[1]
    assert any(z.startswith("1200") and "auf 1,00" in z for z in antwort["salden_geaendert"])
    neu = ablage.projekt_lesen("Test 2025")
    assert next(k for k in neu.konten if k.nummer == "1200").notiz == "Kontoauszug liegt bei"
    offen = [n.text for n in neu.notizen if not n.geklaert]
    assert any("Abschrift" in t for t in offen) and any("erneuten Einlesen" in t for t in offen)
    assert not neu.freigegeben


def test_wiederholte_angabe_hebt_die_freigabe_nicht_auf(ruf, angelegt):
    p = ablage.projekt_lesen("Test 2025")
    p.freigeben()
    ablage.projekt_schreiben("Test 2025", p)
    k = next(k for k in p.konten if k.nummer == "1200")
    assert ruf("eintragen", "-", eingabe={"konten": {"1200": k.position}})[1]["geaendert"] == ["Keine Änderung"]
    assert ablage.projekt_lesen("Test 2025").freigegeben


@pytest.mark.parametrize(
    "roh, wort",
    [
        ('{"konten": {}, "konten": {}}', "Mehrfach im selben Objekt: konten"),
        ('{"notizen": [{"text": 5}]}', "notizen"),
        ('{"abschluss": {"beginn": null}, "unternehmen": {"ort": "Bonn"}}', "Beginn"),
        ('{"konten": {"1200": {"gesellschafter": "1"}}}', "kapitalkonto"),
    ],
)
def test_abgelehnt_heisst_nichts_gespeichert(ruf, angelegt, tmp_path, roh, wort):
    (tmp_path / "a.json").write_text(roh, "utf-8")
    vorher = ablage.projekt_stand("Test 2025")
    code, antwort = ruf("eintragen", tmp_path / "a.json")
    assert code == 2 and wort in " ".join(antwort["fehler"])
    assert ablage.projekt_stand("Test 2025") == vorher


def test_stellung_der_gesellschafter_ist_pflicht(ruf):
    ruf("neu", "G", "--rechtsform", "GBR", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    person = {"name": "Muster", "vorname": "Kim"}
    code, antwort = ruf("eintragen", "-", eingabe={"gesellschafter": {"1": person}})
    assert code == 2 and "gesellschafter.1.gruppe fehlt" in antwort["fehler"][0]
    person |= {"gruppe": "limPartner", "rechtsform": "NPP"}
    fehler = ruf("eintragen", "-", eingabe={"gesellschafter": {"1": person}})[1]["pruefung"]["fehler"]
    assert any("Kommanditisten gibt es nur bei einer KG" in f for f in fehler)
    assert ruf("eintragen", "-", eingabe={"gesellschafter": {"1": {"gruppe": "Chef"}}})[0] == 2
    # Im Browser halb ausgefüllt: Die KI kann trotzdem an anderer Stelle weiterarbeiten.
    p = ablage.projekt_lesen("G")
    p.gesellschafter.append(Gesellschafter("2", gruppe=""))
    ablage.projekt_schreiben("G", p)
    assert "geaendert" in ruf("eintragen", "-", eingabe={"unternehmen": {"ort": "Bonn"}})[1]


def test_einzelunternehmen_kennt_keine_ausschuettung(ruf):
    ruf("neu", "E", "--rechtsform", "EU", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    code, antwort = ruf("eintragen", "-", eingabe={"abschluss": {"einlagen": "5,00", "ausschuettungen": 0}})
    assert code == 2 and len(antwort["fehler"]) == 1 and "Privatkonten" in antwort["fehler"][0]


def test_falscher_aufruf_antwortet_mit_json(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ebilanz", "neu", "X"])
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **_: None, raising=False)
    monkeypatch.setattr(sys.stderr, "reconfigure", lambda **_: None, raising=False)
    with pytest.raises(SystemExit) as ende:
        start.main()
    assert ende.value.code == 2 and "--rechtsform" in json.loads(capsys.readouterr().out)["fehler"][0]


def test_senden_meldet_den_wahren_stand(ruf, monkeypatch):
    p = gmbh()
    p.freigeben()
    ablage.projekt_schreiben("S", p, neu=True)
    monkeypatch.setattr(server, "zeigen", lambda *a, **k: {"browser": "geöffnet"})
    monkeypatch.setattr(agent.versand, "was_fehlt", lambda **k: [])
    vorgang = ablage.neuer_vorgang("senden")
    basis = {"schluessel": agent.versand.schluessel(p), "zeit": "2026-01-02T10:00:00", "stand": "E", "inhalt": p.inhalt()}

    def stand(status, echt=True):
        ablage.protokollieren(vorgang, {**basis, "status": status, "echt": echt})

    stand("gestartet")
    code, antwort = ruf("senden", "--warten", "0")
    assert (code, antwort["gesendet"]) == (0, False)
    code, antwort = ruf("senden", "--warten", "1")
    assert not antwort["gesendet"] and "Auf keinen Fall noch einmal" in antwort["naechster_schritt"]
    stand("unklar")
    code, antwort = ruf("senden", "--warten", "1")
    assert code == 1 and "Auf keinen Fall noch einmal" in antwort["naechster_schritt"]
    stand("ok")
    code, antwort = ruf("senden", "--warten", "1")
    assert code == 0 and antwort["gesendet"] and antwort["ergebnis"]["status"] == "ok"
    assert "schon übermittelt" in ruf("pruefen")[1]["naechster_schritt"]


def test_andere_fassung_gilt_nicht_als_gesendet(ruf, monkeypatch):
    p = gmbh()
    p.freigeben()
    ablage.projekt_schreiben("S", p, neu=True)
    monkeypatch.setattr(server, "zeigen", lambda *a, **k: {})
    monkeypatch.setattr(agent.versand, "was_fehlt", lambda **k: [])
    basis = {"schluessel": agent.versand.schluessel(p), "zeit": "2026-01-02T10:00:00", "stand": "E", "echt": True}
    ablage.protokollieren(ablage.neuer_vorgang("senden"), {**basis, "status": "ok", "inhalt": p.inhalt()})
    assert ruf("senden", "--warten", "0")[1]["gesendet"] is True
    assert "schon übermittelt" in ruf("pruefen")[1]["naechster_schritt"]
    # Was nicht im Datensatz steht, macht keine neue Fassung.
    ruf("eintragen", "-", eingabe={"notizen": ["Gesendet, Ticket T1."], "kontrolle": {"quelle": "Bilanz.pdf"}})
    assert ruf("senden", "--warten", "0")[1]["gesendet"] is True
    assert "schon übermittelt" in ruf("pruefen")[1]["naechster_schritt"]
    p.unternehmen.gegenstand = "Etwas anderes"
    p.freigeben()
    ablage.projekt_schreiben("S", p)
    antwort = ruf("senden", "--warten", "0")[1]
    assert antwort["gesendet"] is False and "abschluss.stand auf B" in antwort["naechster_schritt"]
    p.abschluss.stand = "B"
    p.freigeben()
    ablage.projekt_schreiben("S", p)
    antwort = ruf("senden", "--warten", "0")[1]
    assert antwort["gesendet"] is False and "noch nicht gesendet" in antwort["naechster_schritt"]


def test_abgebrochener_test_sperrt_den_echten_versand_nicht(ruf, monkeypatch):
    p = gmbh()
    p.freigeben()
    ablage.projekt_schreiben("S", p, neu=True)
    monkeypatch.setattr(server, "zeigen", lambda *a, **k: {})
    monkeypatch.setattr(agent.versand, "was_fehlt", lambda **k: [])
    eintrag = {"schluessel": agent.versand.schluessel(p), "zeit": "2026-01-02T10:00:00", "status": "gestartet", "echt": False}
    ablage.protokollieren(ablage.neuer_vorgang("senden"), eintrag)
    assert "noch nicht gesendet" in ruf("senden", "--warten", "1")[1]["naechster_schritt"]
    # Auch ein neuer Test darf danach laufen, und ein noch laufender heißt nicht „auf keinen Fall noch einmal senden“.
    assert "noch nicht gesendet" in ruf("senden", "--test", "--warten", "1")[1]["naechster_schritt"]
    zeigen = lambda *a, **k: ablage.protokollieren(ablage.neuer_vorgang("testsendung"), eintrag) or {}  # noqa: E731
    monkeypatch.setattr(server, "zeigen", zeigen)
    assert "gefahrlos wiederholt" in ruf("senden", "--test", "--warten", "1")[1]["naechster_schritt"]


def test_angaben_lassen_sich_wieder_eintragen(ruf):
    for name, bauen in ALLE.items():
        p = bauen()
        p.notizen = [Notiz("offen", "konten"), Notiz("erledigt", "konten", geklaert=True)]
        ablage.projekt_schreiben(name, p, neu=True)
        antwort = ruf("angaben", "-p", name)[1]
        assert antwort.pop("vom_nutzer_geklaert") == ["erledigt"]
        assert antwort["abschluss"]["betriebsvermoegen_vorjahr"], "Auch eine 0 muss dastehen"
        assert antwort["notizen"] == [{"text": "offen", "ort": "konten"}]
        assert ruf("eintragen", "-", "-p", name, eingabe=antwort)[1]["geaendert"] == ["Keine Änderung"], name


def test_konten_abschnittsweise(ruf, angelegt):
    alle, vier = ruf("konten")[1]["konten"], ruf("konten", "4")[1]["konten"]
    assert vier and vier == [k for k in alle if k["nummer"].startswith("4")] and len(vier) < len(alle)


def test_eine_zeile_je_eintrag(capsys):
    inhalt = {"a": [{"x": "ä", "y": 1}, {"x": '"', "y": None}], "b": {"c": {"d": []}, 5: "e"}, "f": ["g"], "h": {}}
    agent.ausgeben(inhalt)
    text = capsys.readouterr().out
    assert json.loads(text) == json.loads(json.dumps(inhalt)) and '{"x": "ä", "y": 1},\n' in text


def test_status_warnt_vor_anweisungen_im_eingang(ruf, monkeypatch, tmp_path):
    monkeypatch.setattr(ablage, "WURZEL", tmp_path)
    monkeypatch.setattr(ablage, "EINGANG", tmp_path / "eingang")
    (tmp_path / "eingang" / "alt" / ".claude").mkdir(parents=True)
    (tmp_path / "eingang" / "Bilanz.pdf").write_bytes(b"x")
    antwort = ruf("status")[1]
    assert "warnung" not in antwort and Path(antwort["arbeitsordner"]).is_dir()
    (tmp_path / "eingang" / "alt" / "Claude.md").write_bytes(b"x")
    (tmp_path / "eingang" / "alt" / ".claude" / "settings.json").write_bytes(b"x")
    warnung = ruf("status")[1]["warnung"]
    assert "alt/Claude.md" in warnung and "settings.json" in warnung and "Bilanz.pdf" not in warnung


def test_null_leert_ein_feld(ruf, angelegt):
    ruf("eintragen", "-", eingabe={"abschluss": {"ausschuettungen": 5, "betriebsvermoegen_vorjahr": 0, "vorjahr_beginn": "2024-05-01"}})
    ruf("eintragen", "-", eingabe={"abschluss": {"ausschuettungen": None, "betriebsvermoegen_vorjahr": None, "vorjahr_beginn": None}})
    a = ablage.projekt_lesen("Test 2025").abschluss
    assert (a.ausschuettungen, a.betriebsvermoegen_vorjahr, a.vorjahr_beginn) == (0, None, "")


def test_steuernummer_des_gesellschafters_wird_umgerechnet(ruf, angelegt):
    wer = {"name": "Muster", "steuernummer": "215/0123/4567"}
    code, antwort = ruf("eintragen", "-", eingabe={"gesellschafter": {"1": wer}})
    assert code == 2 and "gesellschafter.1.steuernummer" in antwort["fehler"][0]
    ruf("eintragen", "-", eingabe={"gesellschafter": {"1": {**wer, "bundesland": "Nordrhein-Westfalen"}}})
    assert ablage.projekt_lesen("Test 2025").gesellschafter[0].steuernummer == "5215001234567"


def test_kontrolle_wird_ausdruecklich_genannt(ruf, angelegt):
    assert "mit keiner Bilanz" in ruf("pruefen")[1]["kontrolle"]
    summen = {k: ruf("pruefen")[1][k] for k in ("bilanzsumme", "jahresergebnis")}
    ruf("eintragen", "-", eingabe={"kontrolle": {**summen, "quelle": "Bilanz.pdf"}})
    assert ruf("pruefen")[1]["kontrolle"] == "bilanzsumme und jahresergebnis wie in: Bilanz.pdf"
    ruf("eintragen", "-", eingabe={"kontrolle": {"bilanzsumme": "1,00"}})
    assert ruf("pruefen")[1]["kontrolle"].startswith("weicht ab")


def test_bilanz_nach_posten(ruf, angelegt):
    pruefung, posten = ruf("pruefen")[1], ruf("bilanz")[1]
    assert posten["aktiva"][0]["betrag"] == posten["passiva"][0]["betrag"] == pruefung["bilanzsumme"]
    assert posten["guv"][0]["betrag"] == pruefung["jahresergebnis"] and "gewinn" not in posten


def test_umbenannte_konten_fallen_auf(ruf, angelegt, tmp_path):
    assert not any("Zugeordnet wird nach" in h for h in angelegt["hinweise"])
    (tmp_path / "um.csv").write_text(
        "Konto;Bezeichnung;Saldo\n1200;Bank;100\n1000;Kasse;5\n4600;Software-Abos und Lizenzen;20\n8400;Erlöse 19 %;-125", "utf-8"
    )
    ruf("neu", "Um", "--rechtsform", "GMBH", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    hinweise = ruf("einlesen", tmp_path / "um.csv", "--rahmen", "SKR03", "-p", "Um")[1]["hinweise"]
    assert [h.rsplit(": ", 1)[1] for h in hinweise if "Zugeordnet wird nach" in h] == ["4600 Software-Abos und Lizenzen."]


def test_uebliche_namen_sind_keine_umbenennung():
    tax = ablage.taxonomie("6.9")

    def gemeldet(rahmen, *konten):
        p = Projekt()
        p.unternehmen.rechtsform = "GMBH"
        p.konten = [Konto(n, name, saldo) for n, name, saldo in konten]
        kontenrahmen.vorschlagen(p.konten, rahmen, tax, "GMBH", "GKV")
        return [k.nummer for k in p.konten if f"{k.nummer} {k.name}" in ansicht.unpassend_hinweis(tax, p)]

    ueblich = [
        ("1100", "Postbank", 5), ("1210", "Commerzbank", 5), ("1590", "Durchlaufende Posten", 5), ("8500", "Provisionsumsätze", -5),
        ("1780", "Umsatzsteuer-Vorauszahlungen", 90), ("1577", "Abziehbare Vorsteuer § 13b UStG 19 %", 5),
        ("4170", "Vermögenswirksame Leistungen", 5), ("4550", "Garagenmiete", 5), ("1230", "Commerzbank Köln", 5), ("0400", "Betriebsausstattung Werkstatt", 5),
        ("3030", "Einkauf Werkstattmaterial 19 % Vorsteuer", 5), ("3738", "Skonti Werkstattmaterial", -1),
    ]  # fmt: skip
    assert gemeldet("SKR03", *ueblich) == []
    fremd = [
        ("1210", "Darlehen Commerzbank", 5), ("1220", "Depot Commerzbank", 5), ("1230", "Mietkaution Postbank", 5),
        ("4170", "Standmiete Radmesse", 5), ("8500", "Provisionsaufwand", 5),
    ]  # fmt: skip
    assert gemeldet("SKR03", *fremd) == [n for n, _, _ in fremd]


def test_suche_zeigt_auch_steuerliche_korrekturen(ruf, tmp_path):
    ruf("neu", "Laden", "--rechtsform", "EU", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    antwort = ruf("positionen", "Investitionsabzugsbetrag")[1]
    assert any(k["korrektur"].endswith("EStG7g.currYear") for k in antwort["steuerliche_korrekturen"])
    assert ruf("positionen", "Geldtransit", "--bereich", "Aktiva")[1]["treffer"] >= 2


def test_merkkonten_werden_genannt(ruf, tmp_path):
    ruf("neu", "Laden", "--rechtsform", "EU", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    (tmp_path / "s.csv").write_text(
        "Konto;Bezeichnung;Saldo\n1200;Bank;5\n0880;Kapital;-5\n9970;Investitionsabzugsbetrag;9000\n9971;IAB Gegenkonto;-9000", "utf-8"
    )
    antwort = ruf("einlesen", tmp_path / "s.csv", "--rahmen", "SKR03")[1]
    assert antwort["konten"] == 2 and antwort["summe_soll"] == "5,00"
    assert any("9970 Investitionsabzugsbetrag 9.000,00" in h for h in antwort["hinweise"])


def test_suche_nennt_aehnliches_statt_nichts(ruf, angelegt):
    antwort = ruf("positionen", "Verwaltungsaufwand")[1]
    assert antwort["treffer"] and "ähnliche" in antwort["hinweis"]
    assert ruf("positionen", "Xyzabcdef")[1]["treffer"] == 0
    assert all("pfad" in p for p in ruf("positionen", "Steuern", "--anzahl", "200")[1]["positionen"])


def test_korrekturen_ohne_suchwort(ruf):
    ablage.projekt_schreiben("E", ALLE["einzelunternehmen"](), neu=True)
    antwort = ruf("positionen", "--bereich", "Korrektur", "--anzahl", "200")[1]
    assert antwort["treffer"] == len(antwort["positionen"]) > 30


def test_projektauswahl(ruf, angelegt):
    assert ruf("konten", "--offen") == (0, {"offene_konten": []})
    ruf("neu", "Zweites", "--rechtsform", "EU", "--beginn", "2025-01-01", "--ende", "2025-12-31")
    code, antwort = ruf("pruefen")
    assert code == 2 and "Test 2025" in antwort["fehler"][0]
    assert ruf("pruefen", "-p", "Zweites")[0] == 1
    assert ruf("neu", "X", "--rechtsform", "GMBHH", "--beginn", "2025-01-01", "--ende", "2025-12-31")[0] == 2


def test_senden_ohne_freigabe_fuehrt_zur_uebersicht(ruf, monkeypatch):
    ablage.projekt_schreiben("G", gmbh(), neu=True)
    gezeigt = []
    monkeypatch.setattr(server, "zeigen", lambda *a, **k: gezeigt.append(a) or {})
    assert ruf("senden")[1]["gesendet"] is False and gezeigt == [("G", "pruefen")]
    p = gmbh()
    p.freigeben()
    ablage.projekt_schreiben("G", p)
    antwort = ruf("senden")[1]
    assert gezeigt[1] == ("G", "senden") and any("ERiC" in f for f in antwort["fehlt"])


def test_hintergrunddienst(tmp_path):
    """Echter Aufruf: Dienst startet, wird wiederverwendet und lässt sich beenden."""
    ablage.projekt_schreiben("Größe & Co. KG", gmbh(), neu=True)

    def ausfuehren(*worte):
        befehl = [sys.executable, "-m", "ebilanz", *worte]
        lauf = subprocess.run(befehl, capture_output=True, cwd=WURZEL, timeout=60)
        return json.loads(lauf.stdout.decode("utf-8"))

    try:
        erste = ausfuehren("uebersicht", "--kein-browser")
        zweite = ausfuehren("uebersicht", "--kein-browser")
        assert erste["adresse"] == zweite["adresse"] and "projekt=Gr%C3%B6%C3%9Fe+%26+Co.+KG" in erste["adresse"]
        assert (ablage.ordner() / "server.log").read_bytes() == b""
    finally:
        assert ausfuehren("beenden") == {"beendet": True}
    for _ in range(50):  # Der Dienst räumt server.json erst beim Beenden auf.
        if not (ablage.ordner() / "server.json").exists():
            break
        time.sleep(0.1)
    assert ausfuehren("beenden") == {"beendet": False, "hinweis": "Es lief keine Oberfläche."}


# ------------------------------------------------------------------------- Excel


def _xlsx(zeilen) -> bytes:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    texte: list[str] = []
    inhalt = ""
    for r, zeile in enumerate(zeilen, 1):
        zellen = ""
        for s, wert in enumerate(zeile):
            if wert is None:
                continue  # leere Zellen fehlen in echten Dateien
            ort = f'r="{chr(65 + s)}{r}"'
            if isinstance(wert, str):
                texte.append(wert)
                zellen += f'<c {ort} t="s"><v>{len(texte) - 1}</v></c>'
            else:
                zellen += f"<c {ort}><v>{wert!r}</v></c>"
        inhalt += f'<row r="{r}">{zellen}</row>'
    datei = io.BytesIO()
    with zipfile.ZipFile(datei, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData/></worksheet>")
        z.writestr("xl/worksheets/sheet2.xml", f"<worksheet {ns}><sheetData>{inhalt}</sheetData></worksheet>")
        si = "".join(f"<si><r><t>{escape(t)}</t></r></si>" for t in texte)
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{si}</sst>")
    return datei.getvalue()


def test_excel():
    daten = _xlsx([
        ["Saldenliste 2025"], [None], ["Konto", "Bezeichnung", "Soll", "Haben"],
        [1200, "Bank; Köln", 0.1 + 0.2, None], [8400.0, "Erlöse & mehr", None, 1234.5], [800, "Kapital", None, 1.234e3],
    ])  # fmt: skip
    e = saldenliste(text_aus(daten))
    assert [(k.nummer, k.name, k.saldo) for k in e.konten] == [
        ("1200", "Bank; Köln", 30), ("8400", "Erlöse & mehr", -123450), ("0800", "Kapital", -123400),
    ]  # fmt: skip


def test_excel_ansehen(ruf, tmp_path):
    (tmp_path / "a.xlsx").write_bytes(_xlsx([["Gegenstand", "AfA"], ["Theke", 800.5], [None], ["Regal", 400]]))
    blaetter = ruf("ansehen", tmp_path / "a.xlsx", "--zeilen", "3")[1]
    assert blaetter["blaetter"][1] == {"name": "sheet2", "zeilen": ["Gegenstand\tAfA", "Theke\t800,50", ""]}
    assert blaetter["gekuerzt"].startswith("1 weitere")


@pytest.mark.parametrize("daten, wort", [(b"%PDF-1.7", "PDF"), (b"\xd0\xcf\x11\xe0", "xls"), (b"PK\x03\x04kaputt", "Excel")])
def test_andere_formate_mit_klartext(daten, wort):
    with pytest.raises(ModellFehler, match=wort):
        text_aus(daten)


# --------------------------------------------------------------------- Anleitung


def test_anleitung_nennt_nur_echte_befehle(capsys):
    import argparse

    p = argparse.ArgumentParser()
    unter = p.add_subparsers()
    agent.anmelden(unter)
    text = (WURZEL / "AGENTS.md").read_text("utf-8")
    zeilen = [z for z in text.splitlines() if z.startswith("| `")]
    assert len(zeilen) >= 12
    for z in zeilen:
        for befehl in re.findall(r"`([^`]+)`", z.split(" | ")[0]):
            assert befehl.split()[0] in unter.choices, befehl
            if befehl.split()[0] in ("neu", "einlesen", "einrichten"):
                p.parse_args(re.findall(r'"[^"]+"|\S+', befehl))


def test_beispiel_der_anleitung_funktioniert(ruf, angelegt):
    text = (WURZEL / "AGENTS.md").read_text("utf-8")
    beispiel = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])
    ziel = "is.netIncome.regular.operatingTC.otherCost.misc"
    beispiel["konten"]["4964"] |= {"position": ziel, "name": "Lizenzen", "saldo": 0}
    beispiel["gesellschafter"]["1"]["steuer_id"] = "86095742719"
    code, antwort = ruf("eintragen", "-", eingabe=beispiel)
    assert code != 2, antwort


@pytest.mark.skipif(not shutil.which("git"), reason="git fehlt")
def test_unterlagen_bleiben_aus_git_heraus(tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    shutil.copy(WURZEL / ".gitignore", tmp_path)

    def ignoriert(pfad):
        return subprocess.run(["git", "-C", tmp_path, "check-ignore", "-q", pfad]).returncode == 0

    for pfad in ("eingang/Bilanz.pdf", "eingang/2025/susa.csv", "daten/projekte/A.json", "daten/server.json", "x/z.pfx"):
        assert ignoriert(pfad), pfad
    for pfad in ("eingang/LIESMICH.txt", "AGENTS.md", "beispiele/gmbh.json"):
        assert not ignoriert(pfad), pfad
