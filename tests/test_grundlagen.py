"""Beträge, Steuernummern, Einlesen, Kontenrahmen, Projektdatei."""

import pytest

from ebilanz import kontenrahmen, taxonomie
from ebilanz.berechnung import zuordenbar
from ebilanz.einlesen import dekodieren, saldenliste, uebernehmen
from ebilanz.modell import Konto, ModellFehler, Projekt, betrag_lesen, betrag_text
from ebilanz.steuernummer import ist_gueltig, ist_steuer_id, umrechnen
from tests.firmen import ALLE


@pytest.mark.parametrize(
    "text, cent",
    [
        ("1.234,56", 123456), ("1234,5", 123450), ("-0,07", -7), ("1.234,56-", -123456), ("12,00 H", -1200),
        ("12,00 S", 1200), ("0", 0), ("1234.56", 123456), ("1.000", 100000), ("99.999.999.999,99", 9999999999999),
    ],
)  # fmt: skip
def test_betraege(text, cent):
    assert betrag_lesen(text) == cent


@pytest.mark.parametrize("text", ["abc", "1,2,3", "1,234", "1.23.4", "--5"])
def test_unklare_betraege_werden_abgelehnt(text):
    with pytest.raises(ValueError):
        betrag_lesen(text)


def test_betrag_hin_und_zurueck():
    for cent in (0, 1, -1, 99, -100, 123456789, -987654321):
        assert betrag_lesen(betrag_text(cent)) == cent


# Beispiele aus der amtlichen Übersicht der Steuernummernformate
@pytest.mark.parametrize(
    "land, nummer, elster",
    [
        ("Baden-Württemberg", "93815/08152", "2893081508152"), ("Bayern", "181/815/08155", "9181081508155"),
        ("Berlin", "21/815/08150", "1121081508150"), ("Hessen", "013 815 08153", "2613081508153"),
        ("Nordrhein-Westfalen", "133/8150/8159", "5133081508159"), ("Sachsen", "201/123/12340", "3201012312340"),
    ],
)  # fmt: skip
def test_steuernummer(land, nummer, elster):
    assert umrechnen(nummer, land) == elster
    assert ist_gueltig(elster)


def test_steuernummer_falsches_land():
    with pytest.raises(ValueError):
        umrechnen("181/815/0815", "Bayern")


def test_steuer_id():
    assert ist_steuer_id("86095742719")
    assert not ist_steuer_id("86095742718")


def test_saldenliste_mit_soll_und_haben():
    e = saldenliste("Konto;Bezeichnung;Soll;Haben\n1200;Bank;1.500,00;\n8400;Erlöse;;1.500,00\n;Summe;1.500,00;1.500,00\n")
    assert [(k.nummer, k.saldo) for k in e.konten] == [("1200", 150000), ("8400", -150000)]


def test_umsatzspalten_sind_keine_salden():
    with pytest.raises(ModellFehler, match="Umsätzen"):
        saldenliste("Konto;Bezeichnung;EB-Wert;Soll;Haben\n1200;Bank;100,00;50,00;20,00\n")


def test_dekodieren_windows_und_utf8():
    for kodierung in ("cp1252", "utf-8", "utf-8-sig", "utf-16"):
        assert dekodieren("Löhne;1,00".encode(kodierung)).endswith("Löhne;1,00")


def test_neue_liste_behaelt_zuordnung():
    neu = [Konto("1200", "Bank", 5)]
    assert uebernehmen(neu, [Konto("1200", "Bank", 1, "bs.ass.currAss.cashEquiv.bank")]) == 1
    assert neu[0].position == "bs.ass.currAss.cashEquiv.bank" and neu[0].saldo == 5


@pytest.mark.parametrize("version", ["6.9", "6.10"])
@pytest.mark.parametrize("rahmen", ["SKR03", "SKR04"])
def test_kontenrahmen_ziele_gibt_es(tax, version, rahmen):
    """Jedes Ziel muss wenigstens in einer Rechtsform auf eine echte Position führen."""
    beginne, ziele = kontenrahmen._tabelle(rahmen)
    assert beginne == sorted(beginne)
    for (bis, _), naechster in zip(ziele, beginne[1:]):
        assert bis < naechster, f"{rahmen}: Bereich bis {bis} überlappt mit {naechster}"
    for von, (_, ziel) in zip(beginne, ziele):
        for teil in ziel.split("|"):
            if not teil.strip().startswith("@"):
                gefunden = [f for f in ("KSt", "EU", "PG") if kontenrahmen.aufloesen(tax[version], f, "GKV", teil)]
                assert gefunden, f"{rahmen} {von}: {teil}"


@pytest.mark.parametrize("name", ALLE)
def test_vorschlaege_treffen_die_beispiele(tax, name):
    """Die Beispiele sind nach SKR03 nummeriert: Vorschlag und Handzuordnung müssen zusammenpassen."""
    p = ALLE[name]()
    p.konten = [k for k in p.konten if k.saldo]  # ohne Saldo ist keine Zuordnung nötig
    soll = {k.nummer: k.position for k in p.konten}
    leer = [Konto(k.nummer, k.name, k.saldo) for k in p.konten]
    kontenrahmen.vorschlagen(leer, "SKR03", tax["6.9"], p.unternehmen.rechtsform, "GKV")
    offen = [k.nummer for k in leer if not k.position]
    falsch = {k.nummer: (k.position, soll[k.nummer]) for k in leer if k.position and k.position != soll[k.nummer]}
    assert not falsch
    # Kapitalkonten der Gesellschafter sind Sache des Nutzers
    assert all(soll[n] == "kapitalkonto" for n in offen), offen


def test_zuordenbar_nur_ein_guv_verfahren(tax):
    gkv, ukv = (zuordenbar(tax["6.9"], "KSt", v) for v in ("GKV", "UKV"))
    assert not any("operatingCOGS" in n for n in gkv)
    assert not any("operatingTC" in n for n in ukv)


@pytest.mark.parametrize("name", ALLE)
def test_projektdatei_hin_und_zurueck(name):
    p = ALLE[name]()
    assert Projekt.aus_json(p.als_json()) == p


@pytest.mark.parametrize("inhalt", ["[]", "{", '{"konten": 5}', '{"konten": [{"saldo": 1.5}]}', '{"konten": [{"saldo": true}]}'])
def test_kaputte_projektdatei(inhalt):
    with pytest.raises(ModellFehler):
        Projekt.aus_json(inhalt)


def test_abgebrochener_download_wird_wiederholt(tmp_path, monkeypatch):
    import hashlib
    import io
    from types import SimpleNamespace

    class Antwort(io.BytesIO):
        headers = {"Content-Length": "10"}

    versuche = []

    def abbruch(*_, **__):
        versuche.append(1)
        return Antwort(b"0123" if len(versuche) == 1 else b"0123456789")

    monkeypatch.setattr(taxonomie.urllib.request, "urlopen", abbruch)
    paket = SimpleNamespace(url="https://beispiel.invalid", sha256=hashlib.sha256(b"0123456789").hexdigest())
    taxonomie._holen(paket, tmp_path / "x.zip")
    assert (tmp_path / "x.zip").read_bytes() == b"0123456789" and len(versuche) == 2


def test_download_nennt_den_ausweg(tmp_path, monkeypatch):
    import http.client

    def kaputt(*_, **__):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(taxonomie.urllib.request, "urlopen", kaputt)
    with pytest.raises(taxonomie.TaxonomieFehler, match="Von Hand geht es auch: https://"):
        taxonomie.laden("6.9", tmp_path, herunterladen=True)
