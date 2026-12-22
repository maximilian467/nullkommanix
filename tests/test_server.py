"""Schnittstelle der Oberfläche und ihr Zugriffsschutz."""

import http.client
import json
import threading

import pytest

from ebilanz import server as server_mod
from ebilanz.modell import ModellFehler
from ebilanz.server import Server
from tests.firmen import ALLE, gmbh


@pytest.fixture
def server():
    s = Server(0)
    threading.Thread(target=s.serve_forever, args=(0.01,), daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def ruf(server, name, daten=None, methode="POST", **kopf):
    v = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=60)
    k = {"X-Token": server.token, **{a.replace("_", "-"): b for a, b in kopf.items()}}
    v.request(methode, name if methode == "GET" else "/api/" + name, None if methode == "GET" else json.dumps(daten or {}), k)
    antwort = v.getresponse()
    roh = antwort.read()
    return antwort.status, json.loads(roh) if methode == "POST" else roh


@pytest.mark.parametrize(
    "kopf",
    [{"X_Token": "falsch"}, {"X_Token": ""}, {"X_Token": "ü"}, {"Host": "boese.example"}, {"Origin": "https://boese.example"}],
)
def test_fremde_kommen_nicht_hinein(server, kopf):
    assert ruf(server, "start", **kopf)[0] == 403


def test_nur_dateien_der_oberflaeche(server):
    assert ruf(server, "/", methode="GET")[0] == 200
    for pfad in ("/../server.py", "/..%5cserver.py", "/server.py", "/%2e%2e/server.py", "//etc/passwd"):
        assert ruf(server, pfad, methode="GET")[0] == 404
    assert ruf(server, "/", methode="GET", Host="boese.example")[0] == 403


def test_nur_lokal_erreichbar(server):
    assert server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("name", ALLE)
def test_vom_beispiel_zur_xbrl_datei(server, name):
    projekt = ruf(server, "beispiel", {"art": name})[1]["projekt"]
    assert ruf(server, "projekt/speichern", {"name": "A", "projekt": projekt, "neu": True})[0] == 200
    assert ruf(server, "projekt/speichern", {"name": "A", "projekt": projekt, "neu": True})[0] == 400
    assert ruf(server, "projekt/speichern", {"name": "A", "projekt": projekt, "stand": "alt"})[0] == 409
    projekt = ruf(server, "projekt/oeffnen", {"name": "A"})[1]["projekt"]
    r = ruf(server, "rechnung", {"projekt": projekt})[1]
    assert not [m for m in r["meldungen"] if m["art"] == "fehler"]
    assert r["aktiva"][0]["betrag"] == r["passiva"][0]["betrag"] == r["bilanzsumme"]
    assert "<xbrli:xbrl" in ruf(server, "xbrl", {"projekt": projekt})[1]["xml"]


def test_einlesen_und_vorschlagen(server):
    p = gmbh().als_dict()
    p["konten"] = []
    text = "Konto\tName\tSaldo\n1200\tBank\t100,00\n8400\tErlöse\t-100,00"
    r = ruf(server, "konten/einlesen", {"projekt": p, "text": text, "rahmen": "SKR03", "laenge": 4})[1]
    assert [bool(k["position"]) and k["vorschlag"] for k in r["konten"]] == [True, True]


def test_regeln_je_rechtsform(server):
    r = ruf(server, "regeln", {"rechtsform": "GMBH", "beginn": "2027-01-01", "verfahren": "GKV"})[1]
    assert (r["version"], r["form"]) == ("6.10", "KSt") and len(r["positionen"]) > 300
    assert ruf(server, "regeln", {"rechtsform": "", "beginn": "2025-01-01"})[1]["form"] == ""


def test_freigabe_gilt_nur_fuer_die_gepruefte_fassung(server):
    p = gmbh().als_dict()
    p["konten"][0]["vorschlag"] = True
    p["notizen"] = [{"text": "Annahme"}]
    stand = ruf(server, "projekt/speichern", {"name": "F", "projekt": p, "neu": True})[1]["stand"]
    r = ruf(server, "projekt/freigeben", {"name": "F", "projekt": p, "stand": stand})[1]
    assert r["freigegeben"] and not r["projekt"]["konten"][0]["vorschlag"] and r["projekt"]["notizen"][0]["geklaert"]
    p = r["projekt"]
    assert ruf(server, "rechnung", {"projekt": p})[1]["freigegeben"]
    p["konten"][0]["name"] += "x"
    assert not ruf(server, "rechnung", {"projekt": p})[1]["freigegeben"]


def test_fehler_verhindern_die_freigabe(server):
    p = gmbh().als_dict()
    p["konten"][0]["saldo"] += 1
    stand = ruf(server, "projekt/speichern", {"name": "F", "projekt": p, "neu": True})[1]["stand"]
    assert ruf(server, "projekt/freigeben", {"name": "F", "projekt": p, "stand": stand})[0] == 400


def test_gesendet_wird_nur_die_gespeicherte_fassung(server, monkeypatch):
    gesendet = []
    monkeypatch.setattr(server_mod.versand, "senden", lambda *a, **k: gesendet.append(a) or {"status": "ok"})
    p = gmbh()
    p.freigeben()
    stand = ruf(server, "projekt/speichern", {"name": "A", "projekt": p.als_dict(), "neu": True})[1]["stand"]
    auftrag = {"name": "A", "stand": stand, "projekt": p.als_dict(), "pin": "x", "echt": True, "bestaetigung": "SENDEN"}
    p.unternehmen.ort = "Bonn"
    ruf(server, "projekt/speichern", {"name": "A", "projekt": p.als_dict(), "stand": stand})
    assert ruf(server, "eric/senden", auftrag)[0] == 409 and not gesendet
    ruf(server, "eric/senden", {**auftrag, "echt": False})
    assert len(gesendet) == 1


def test_speichern_eines_feldes_laesst_das_andere(server):
    ruf(server, "einstellungen", {"hersteller_id": "12345"})
    e = ruf(server, "einstellungen", {"zertifikat": __file__})[1]["einrichtung"]
    assert (e["hersteller_id"], e["zertifikat"]) == ("12345", __file__)


def test_befehl_lenkt_das_offene_fenster(server):
    wunsch = {"projekt": "A", "schritt": "senden"}
    zugang = {"X-Token": server.befehlstoken}
    server_mod._fenster["gesehen"] = float("-inf")
    assert ruf(server, "fenster", wunsch, **zugang)[1]["adresse"].endswith("&projekt=A&schritt=senden")
    nr = ruf(server, "abgleich", {"name": ""})[1]["wunsch"]["nr"]
    assert "offene Fenster" in ruf(server, "fenster", wunsch, **zugang)[1]["browser"]
    assert ruf(server, "abgleich", {"name": ""})[1]["wunsch"] == {"nr": nr + 1, **wunsch}


def test_zugang_der_befehle_ist_eingeschraenkt(server, monkeypatch):
    """Die KI kann mit ihrem Zugang nicht freigeben und bekommt den vollen Zugang nicht beiläufig genannt."""
    zugang = {"X-Token": server.befehlstoken}
    for aufruf in server_mod.AUFRUFE:
        assert ruf(server, aufruf, {}, **zugang)[0] == 403, aufruf
    assert ruf(server, "fenster", {})[0] == 403
    geoeffnet = []
    monkeypatch.setattr(server_mod.webbrowser, "open", lambda a: geoeffnet.append(a) or True)
    server_mod._fenster["gesehen"] = float("-inf")
    antwort = ruf(server, "fenster", {"projekt": "A", "schritt": "pruefen", "browser": True}, **zugang)[1]
    assert antwort == {"browser": "geöffnet"} and server.token in geoeffnet[0]


@pytest.mark.parametrize(
    "aufruf, daten",
    [
        ("projekt/speichern", {"name": "../boese", "projekt": {}}),
        ("projekt/oeffnen", {"name": "gibt es nicht"}),
        ("rechnung", {"projekt": {"konten": "x"}}),
        ("konten/einlesen", {"projekt": {}, "datei": "§§"}),
        ("steuernummer", {"nummer": "1", "land": "Bayern"}),
        ("eric/pruefen", {"projekt": gmbh().als_dict()}),
        ("eric/senden", {"projekt": gmbh().als_dict(), "echt": True, "bestaetigung": ""}),
        ("eric/lizenz", {"bestaetigt": "ja"}),
        ("einstellungen", {"hersteller_id": "12a45"}),
    ],
)
def test_falsche_eingaben_mit_klartext(server, aufruf, daten):
    status, antwort = ruf(server, aufruf, daten)
    assert status == 400 and antwort["fehler"]


def test_beenden_wartet_auf_die_uebermittlung(server, datenordner):
    zugang = {"port": server.server_port, "token": server.befehlstoken}
    with server_mod._sendet:
        with pytest.raises(ModellFehler, match="läuft gerade eine Übermittlung"):
            server_mod._fragen(zugang, "beenden", {})
        assert ruf(server, "einrichtung")[1]["einrichtung"]["sendet"] is True
    assert server_mod._fragen({**zugang, "token": "falsch"}, "beenden", {}) is None
    assert server_mod._fragen(zugang, "beenden", {}) == {"beendet": True}


def test_start_wartet_nicht_auf_die_namensaufloesung(monkeypatch):
    """Auf dem Mac dauert die Suche nach dem Rechnernamen so lange, dass die Oberfläche als nicht gestartet galt."""
    monkeypatch.setattr("socket.getfqdn", lambda *_: pytest.fail("Rechnername gesucht"))
    s = Server(0)
    s.server_close()
    assert s.server_port and s.adresse.startswith("http://127.0.0.1:")
