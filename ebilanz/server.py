"""Lokale Oberfläche: kleiner Webserver, der nur auf diesem Rechner erreichbar ist."""

from __future__ import annotations

import base64
import binascii
import functools
import json
import secrets
import socketserver
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from dataclasses import asdict
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from . import ablage, ansicht, einlesen, eric, kontenrahmen, versand
from .berechnung import EINKUNFTSARTEN, form_von, rechnen, rechtsformen
from .modell import BEWEGUNGEN, GRUPPEN, KAPITALARTEN, ModellFehler, Projekt, datum, vorjahr
from .steuernummer import LAENDER, umrechnen
from .taxonomie import TaxonomieFehler, version_fuer
from .xbrl import XbrlFehler

WEB = Path(__file__).parent / "web"
TYPEN = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
MAX_ANFRAGE = 20_000_000

_EINGABEFEHLER = (ModellFehler, TaxonomieFehler, XbrlFehler, eric.EricFehler, ValueError)


# ------------------------------------------------------------------------ Aufrufe


def _projekt(d: dict[str, Any]) -> Projekt:
    return Projekt.aus_dict(d.get("projekt"))


def start(_: dict[str, Any]) -> dict[str, Any]:
    tax = ablage.taxonomie("6.9")
    return {
        "projekte": ablage.projekte(),
        "rechtsformen": rechtsformen(tax),
        "laender": list(LAENDER),
        "gruppen": [
            {"wert": g, "name": tax.gcd[f"genInfo.company.id.shareholder.group.{g}"].label.split(",")[-1].strip(), "haftung": h}
            for g, h in GRUPPEN.items()
        ],
        "kapitalarten": KAPITALARTEN,
        "einkunftsarten": EINKUNFTSARTEN,
        "bewegungen": {k: v[2] for k, v in BEWEGUNGEN.items() if k != "ergebnis"},
        "ordner": str(ablage.ordner()),
        "heute": str(date.today()),
        **einrichtung({}),
    }


def einrichtung(_: dict[str, Any]) -> dict[str, Any]:
    return {
        "einrichtung": {
            **versand.voraussetzungen(),
            "eric_quelle": ablage.einstellungen()["eric_quelle"],
            "sendet": _sendet.locked(),
        },
        "protokolle": ablage.protokolle()[:20],
    }


def regeln(d: dict[str, Any]) -> dict[str, Any]:
    """Positionen und Felder, die zu Rechtsform, Jahr und GuV-Verfahren gehören."""
    beginn = datum(str(d.get("beginn", "")))
    version = version_fuer(beginn) if beginn else "6.9"
    tax = ablage.taxonomie(version)
    form = form_von(tax, str(d.get("rechtsform", "")))
    if not form:
        return {"version": version, "form": "", "positionen": [], "korrekturen": []}
    verfahren = "UKV" if d.get("verfahren") == "UKV" else "GKV"
    antwort = {
        "version": version,
        "form": form,
        "positionen": ansicht.positionen(tax, form, verfahren),
        "korrekturen": ansicht.korrekturfelder(tax, form),
    }
    if beginn:
        antwort["vorjahr"] = [str(x) for x in vorjahr(beginn)]
    return antwort


def projekt_oeffnen(d: dict[str, Any]) -> dict[str, Any]:
    name = str(d.get("name", ""))
    stand = ablage.projekt_stand(name)  # vor dem Lesen: schlimmstenfalls wird einmal zu oft neu geladen
    projekt = ablage.projekt_lesen(name)
    return {"projekt": projekt.als_dict(), "stand": stand, "freigegeben": projekt.freigegeben}


def projekt_speichern(d: dict[str, Any]) -> dict[str, Any]:
    stand = d.get("stand")
    neu = ablage.projekt_schreiben(
        str(d.get("name", "")), _projekt(d), neu=d.get("neu") is True, stand=None if stand is None else str(stand)
    )
    return {"stand": neu}


def projekt_freigeben(d: dict[str, Any]) -> dict[str, Any]:
    """Der Mensch hat alles geprüft. Diesen Aufruf gibt es mit Absicht nur in der Oberfläche."""
    projekt = _projekt(d)
    if rechnen(projekt, versand.taxonomie_fuer(projekt)).fehler:
        raise ModellFehler("Solange Fehler offen sind, ist keine Freigabe möglich.")
    projekt.freigeben()
    ablage.projekt_schreiben(str(d.get("name", "")), projekt, stand=str(d.get("stand", "")))
    return projekt_oeffnen(d)


# Verständigung zwischen den Befehlen der KI und dem offenen Browserfenster
_fenster: dict[str, Any] = {"gesehen": float("-inf"), "wunsch": {"nr": 1}}


def abgleich(d: dict[str, Any]) -> dict[str, Any]:
    """Fragt das Fenster alle paar Sekunden: Hat sich etwas geändert, soll ich etwas zeigen?"""
    _fenster["gesehen"] = time.monotonic()
    name = str(d.get("name", ""))
    return {"stand": ablage.projekt_stand(name) if name else "", "wunsch": _fenster["wunsch"]}


def fenster_lenken(server: Server, d: dict[str, Any]) -> dict[str, Any]:
    """Offenes Fenster auf eine Seite lenken, sonst eins öffnen.

    Den Browser öffnet der Server selbst. So bekommt die KI die Adresse mit dem vollen Zugang nur,
    wenn sie sie dem Menschen geben muss, weil sich kein Browser öffnen ließ.
    """
    wunsch = {"projekt": str(d.get("projekt", "")), "schritt": str(d.get("schritt", ""))}
    if time.monotonic() - _fenster["gesehen"] < 6:
        _fenster["wunsch"] = {"nr": _fenster["wunsch"]["nr"] + 1, **wunsch}
        return {"browser": "Das offene Fenster zeigt jetzt diese Seite."}
    adresse = f"{server.adresse}&{urlencode(wunsch)}"
    if d.get("browser") is True and webbrowser.open(adresse):
        return {"browser": "geöffnet"}
    return {"browser": "nicht geöffnet, bitte dem Nutzer die Adresse geben", "adresse": adresse}


def server_beenden(server: Server, _: dict[str, Any]) -> dict[str, Any]:
    if _sendet.locked():
        raise ModellFehler("Es läuft gerade eine Übermittlung. Bitte erst das Ergebnis abwarten.")
    threading.Thread(target=server.shutdown, daemon=True).start()
    return {"beendet": True}


def beispiel(d: dict[str, Any]) -> dict[str, Any]:
    datei = Path(__file__).parent.parent / "beispiele" / f"{d.get('art')}.json"
    if d.get("art") not in ("gmbh", "einzelunternehmen", "gmbh-co-kg") or not datei.exists():
        raise ModellFehler("Dieses Beispiel gibt es nicht.")
    return {"projekt": Projekt.aus_json(datei.read_text("utf-8")).als_dict()}


def konten_einlesen(d: dict[str, Any]) -> dict[str, Any]:
    projekt = _projekt(d)
    laenge = int(d.get("laenge") or 4)
    if "datei" in d:
        try:
            text = einlesen.text_aus(base64.b64decode(str(d["datei"]), validate=True))
        except binascii.Error as fehler:
            raise ModellFehler("Die Datei kam beschädigt an.") from fehler
    else:
        text = str(d.get("text", ""))
    e = einlesen.saldenliste(text, laenge, datum(projekt.abschluss.beginn), datum(projekt.abschluss.ende))
    rahmen, _ = kontenrahmen.bestimmen(str(d.get("rahmen", "")), e.konten, laenge)
    e.konten, merkkonten = kontenrahmen.ohne_merkkonten(e.konten, rahmen)
    e.hinweise += merkkonten
    behalten = einlesen.uebernehmen(e.konten, projekt.konten)
    e.hinweise += einlesen.verfallen(e.konten, projekt.konten)
    vorschlaege, hinweis = _vorschlagen(d, projekt, e.konten, laenge)
    meldung = f"{len(e.konten)} Konten gelesen, {vorschlaege} automatisch zugeordnet"
    meldung += f", {behalten} Zuordnungen behalten." if behalten else "."
    projekt.konten = e.konten
    if unpassend := ansicht.unpassend_hinweis(versand.taxonomie_fuer(projekt), projekt):
        e.hinweise.append(unpassend)
    return {"konten": [asdict(k) for k in e.konten], "hinweise": [meldung, *hinweis, *e.hinweise]}


def konten_vorschlagen(d: dict[str, Any]) -> dict[str, Any]:
    projekt = _projekt(d)
    anzahl, hinweis = _vorschlagen(d, projekt, projekt.konten, int(d.get("laenge") or 4))
    return {
        "konten": [asdict(k) for k in projekt.konten],
        "hinweise": [f"{anzahl} Konten automatisch zugeordnet.", *hinweis],
    }


def _vorschlagen(d: dict[str, Any], projekt: Projekt, konten: list, laenge: int) -> tuple[int, list[str]]:
    rahmen, hinweis = kontenrahmen.bestimmen(str(d.get("rahmen", "")), konten, laenge)
    anzahl = kontenrahmen.vorschlagen(
        konten, rahmen, versand.taxonomie_fuer(projekt), projekt.unternehmen.rechtsform,
        projekt.abschluss.verfahren, laenge,
    )  # fmt: skip
    return anzahl, [hinweis] if hinweis else []


def rechnung(d: dict[str, Any]) -> dict[str, Any]:
    projekt = _projekt(d)
    tax = versand.taxonomie_fuer(projekt)
    e = rechnen(projekt, tax)
    return {
        "version": tax.version,
        "meldungen": [asdict(m) for m in e.meldungen],
        "jahresergebnis": e.werte.get("is.netIncome", 0),
        "bilanzsumme": e.werte.get("bs.ass", 0),
        **ansicht.baeume(tax, e),
        "freigegeben": projekt.freigegeben,
        "schon_gesendet": versand.schon_gesendet(projekt),
    }


def xbrl_datei(d: dict[str, Any]) -> dict[str, Any]:
    projekt = _projekt(d)
    _, _, xml = versand.vorbereiten(projekt)
    return {"xml": '<?xml version="1.0" encoding="UTF-8"?>\n' + xml, "name": f"ebilanz-{projekt.abschluss.ende}.xbrl"}


def steuernummer(d: dict[str, Any]) -> dict[str, Any]:
    return {"steuernummer": umrechnen(str(d.get("nummer", "")), str(d.get("land", "")))}


def datei_waehlen(d: dict[str, Any]) -> dict[str, Any]:
    """Dateidialog des Betriebssystems. Der Browser selbst verrät nämlich keinen Pfad."""
    arten = {"zertifikat": "ELSTER-Zertifikat|*.pfx *.p12", "eric": "ERiC-Paket|*.jar *.zip"}
    art = arten.get(str(d.get("art")))
    if not art:
        raise ModellFehler("Unbekannte Dateiart.")
    skript = (
        "import sys, tkinter, tkinter.filedialog as f\n"
        "w = tkinter.Tk(); w.withdraw(); w.attributes('-topmost', True)\n"
        "n, m = sys.argv[1].split('|')\n"
        "sys.stdout.buffer.write((f.askopenfilename(parent=w, filetypes=[(n, m)]) or '').encode('utf-8'))\n"
    )
    lauf = subprocess.run([sys.executable, "-c", skript, art], capture_output=True, timeout=600)
    if lauf.returncode:
        raise ModellFehler("Der Dateidialog ließ sich nicht öffnen. Bitte den Pfad eintippen.")
    return {"pfad": lauf.stdout.decode("utf-8")}


def eric_einrichten(d: dict[str, Any]) -> dict[str, Any]:
    versand.einrichten(eric_pfad=str(d.get("pfad", "")))
    return einrichtung({})


def eric_lizenz(d: dict[str, Any]) -> dict[str, Any]:
    if d.get("bestaetigt") is not True:
        raise ModellFehler("Ohne Bestätigung des Lizenzvertrags darf ERiC nicht benutzt werden.")
    ablage.einstellungen_aendern(eric_lizenz=str(date.today()))
    return einrichtung({})


def einstellungen_speichern(d: dict[str, Any]) -> dict[str, Any]:
    werte = {k: str(d[k]) for k in ("hersteller_id", "zertifikat") if d.get(k) is not None}
    versand.einrichten(**werte)
    return einrichtung({})


def eric_pruefen(d: dict[str, Any]) -> dict[str, Any]:
    return _kurz(versand.pruefen(_projekt(d)))


_sendet = threading.Lock()


def eric_senden(d: dict[str, Any]) -> dict[str, Any]:
    echt = d.get("echt") is True
    if echt and d.get("bestaetigung") != "SENDEN":
        raise ModellFehler("Bitte zur Bestätigung SENDEN eingeben.")
    if echt and str(d.get("stand", "")) != ablage.projekt_stand(str(d.get("name", ""))):
        raise ablage.Konflikt("Das Projekt wurde inzwischen geändert. Bitte die neue Fassung prüfen und freigeben.")
    if not _sendet.acquire(blocking=False):
        raise ModellFehler("Es läuft schon eine Übermittlung.")
    try:
        antwort = _kurz(
            versand.senden(_projekt(d), str(d.get("zertifikat", "")).strip().strip('"'), str(d.get("pin", "")), echt)
        )
    finally:
        _sendet.release()
    return antwort | einrichtung({})  # erst nach der Freigabe der Sperre, sonst hieße es noch „wird übermittelt“


def _kurz(antwort: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in antwort.items() if k not in ("rueckgabe", "serverantwort")}


def protokoll_klaeren(d: dict[str, Any]) -> dict[str, Any]:
    versand.klaeren(str(d.get("ordner", "")), d.get("angekommen") is True)
    return einrichtung({})


AUFRUFE: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "start": start,
    "regeln": regeln,
    "projekt/oeffnen": projekt_oeffnen,
    "projekt/speichern": projekt_speichern,
    "projekt/freigeben": projekt_freigeben,
    "abgleich": abgleich,
    "beispiel": beispiel,
    "konten/einlesen": konten_einlesen,
    "konten/vorschlagen": konten_vorschlagen,
    "rechnung": rechnung,
    "xbrl": xbrl_datei,
    "steuernummer": steuernummer,
    "datei": datei_waehlen,
    "einrichtung": einrichtung,
    "eric/einrichten": eric_einrichten,
    "eric/lizenz": eric_lizenz,
    "einstellungen": einstellungen_speichern,
    "eric/pruefen": eric_pruefen,
    "eric/senden": eric_senden,
    "protokoll/klaeren": protokoll_klaeren,
}

# Mehr darf der Zugang nicht, den die Befehle der KI benutzen (server.json).
BEFEHLE: dict[str, Callable[[Server, dict[str, Any]], dict[str, Any]]] = {
    "fenster": fenster_lenken,
    "beenden": server_beenden,
}


# ------------------------------------------------------------------------- Server


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Unter Windows dürften sonst zwei Programme denselben Port belegen.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, port: int) -> None:
        super().__init__(("127.0.0.1", port), Anfrage)
        self.token = secrets.token_urlsafe(32)
        self.befehlstoken = secrets.token_urlsafe(32)
        self.zuletzt = time.monotonic()
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}

    def server_bind(self) -> None:
        # HTTPServer sucht hier den Namen des Rechners. Auf dem Mac dauert das je nach Netz viele Sekunden.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    @property
    def adresse(self) -> str:
        # Hinter dem # bleibt das Token im Browser und landet in keinem Protokoll.
        return f"http://127.0.0.1:{self.server_port}/#token={self.token}"


class Anfrage(BaseHTTPRequestHandler):
    server: Server
    server_version = "E-Bilanz"
    sys_version = ""

    def log_message(self, *_: Any) -> None:
        pass

    def _senden(self, status: int, typ: str, daten: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{typ}; charset=utf-8")
        self.send_header("Content-Length", str(len(daten)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(daten)

    def _json(self, status: int, inhalt: dict[str, Any]) -> None:
        self._senden(status, "application/json", json.dumps(inhalt, ensure_ascii=False).encode("utf-8"))

    def _host_ok(self) -> bool:
        # Schutz vor DNS-Rebinding: Eine fremde Domain, die auf 127.0.0.1 zeigt, wird abgewiesen.
        return self.headers.get("Host", "") in self.server.hosts

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._senden(403, "text/plain", b"Falscher Host")
        name = self.path.split("?")[0].lstrip("/") or "index.html"
        datei = WEB / name
        if "/" in name or "\\" in name or datei.suffix not in TYPEN or not datei.is_file():
            return self._senden(404, "text/plain", b"Nicht gefunden")
        self._senden(200, TYPEN[datei.suffix], datei.read_bytes())

    def do_POST(self) -> None:
        laenge = self.headers.get("Content-Length", "0")
        if not laenge.isdecimal() or int(laenge) > MAX_ANFRAGE:
            self.close_connection = True
            return self._json(413, {"fehler": "Die Datei ist zu groß."})
        # Auch vor einer Absage zu Ende lesen, sonst bricht Windows die Verbindung ohne Meldung ab.
        roh = self.rfile.read(int(laenge))
        herkunft = self.headers.get("Origin")
        token = self.headers.get("X-Token", "").encode("utf-8", "replace")
        name = self.path.removeprefix("/api/")
        erwartet = self.server.befehlstoken if name in BEFEHLE else self.server.token
        if (
            not self._host_ok()
            or (herkunft is not None and herkunft.removeprefix("http://") not in self.server.hosts)
            or not secrets.compare_digest(token, erwartet.encode())
        ):
            return self._json(403, {"fehler": "Zugriff verweigert. Bitte das Programm neu starten."})
        self.server.zuletzt = time.monotonic()
        aufruf = functools.partial(BEFEHLE[name], self.server) if name in BEFEHLE else AUFRUFE.get(name)
        if not aufruf:
            return self._json(404, {"fehler": "Unbekannter Aufruf."})
        try:
            daten = json.loads(roh or b"{}")
            if not isinstance(daten, dict):
                raise ModellFehler("Ungültige Anfrage.")
            self._json(200, aufruf(daten))
        except ablage.Konflikt as fehler:
            self._json(409, {"fehler": str(fehler)})
        except _EINGABEFEHLER as fehler:
            self._json(400, {"fehler": str(fehler)})
        except Exception as fehler:  # Unerwartetes nicht verschlucken, aber die Oberfläche am Leben halten
            traceback.print_exc()
            self._json(500, {"fehler": f"Interner Fehler: {type(fehler).__name__}: {fehler}"})


# Ohne offenes Fenster beendet sich der Hintergrunddienst nach dieser Zeit von selbst.
LEERLAUF = 45 * 60


def starten(port: int = 0, browser: bool = True, dienst: bool = False) -> None:
    """Oberfläche starten. Als `dienst` läuft sie im Hintergrund für die Befehle der KI."""
    try:
        server = Server(port)
    except OSError as fehler:
        sys.exit(f"Port {port} ist nicht frei. Läuft das Programm schon? ({fehler})")
    auskunft = ablage.ordner() / "server.json"
    ablage.geheim_schreiben(auskunft, json.dumps({"port": server.server_port, "token": server.befehlstoken}))
    if dienst:
        threading.Thread(target=_leerlauf, args=(server,), daemon=True).start()
    else:
        print(f"Nullkommanix läuft. Falls sich kein Browser öffnet, diese Adresse öffnen:\n\n  {server.adresse}\n")
        print("Zum Beenden dieses Fenster schließen oder Strg+C drücken.", flush=True)
        if browser:
            threading.Timer(0.3, webbrowser.open, [server.adresse]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if (laeuft := _auskunft()) and laeuft["token"] == server.befehlstoken:
            auskunft.unlink(missing_ok=True)


def _leerlauf(server: Server) -> None:
    while time.monotonic() - server.zuletzt < LEERLAUF:
        time.sleep(30)
    server.shutdown()


# ------------------------------------------------------- Zugang für die Befehle der KI


def _auskunft() -> dict[str, Any] | None:
    try:
        d = json.loads((ablage.ordner() / "server.json").read_text("utf-8"))
        return {"port": int(d["port"]), "token": str(d["token"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _fragen(zugang: dict[str, Any], aufruf: str, daten: dict[str, Any]) -> dict[str, Any] | None:
    anfrage = urllib.request.Request(
        f"http://127.0.0.1:{zugang['port']}/api/{aufruf}",
        json.dumps(daten).encode("utf-8"),
        {"X-Token": zugang["token"], "Content-Type": "application/json"},
    )
    # Ohne Proxy: Die Adresse ist immer dieser Rechner.
    oeffner = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with oeffner.open(anfrage, timeout=10) as antwort:
            return json.load(antwort)
    except urllib.error.HTTPError as fehler:
        try:
            text = json.load(fehler)["fehler"] if fehler.code == 400 else ""
        except (OSError, ValueError, KeyError, TypeError):
            text = ""
        if text:  # Die Oberfläche läuft, lehnt den Wunsch aber ab.
            raise ModellFehler(text) from fehler
        return None
    except (OSError, ValueError):
        return None


def _dienst_starten() -> None:
    fenster: dict[str, Any] = {"start_new_session": True}
    if sys.platform == "win32":
        fenster = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    ablage.ordner().mkdir(parents=True, exist_ok=True)
    with (ablage.ordner() / "server.log").open("ab") as protokoll:
        subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "ebilanz", "starten", "--dienst"],
            cwd=ablage.WURZEL,
            env={**os.environ, "EBILANZ_ORDNER": str(ablage.ordner().resolve())},
            stdin=subprocess.DEVNULL,
            stdout=protokoll,
            stderr=protokoll,
            **fenster,
        )


def beenden() -> bool:
    zugang = _auskunft()
    return bool(zugang and _fragen(zugang, "beenden", {}))


def zeigen(projekt: str, schritt: str, browser: bool = True) -> dict[str, Any]:
    """Projekt im Browser zeigen; startet die Oberfläche, falls sie noch nicht läuft."""
    wunsch = {"projekt": projekt, "schritt": schritt, "browser": browser}
    zugang = _auskunft()
    antwort = _fragen(zugang, "fenster", wunsch) if zugang else None
    if antwort is None:
        _dienst_starten()
        for _ in range(100):
            time.sleep(0.1)
            zugang = _auskunft()
            antwort = _fragen(zugang, "fenster", wunsch) if zugang else None
            if antwort is not None:
                return antwort
        else:
            raise ModellFehler(
                "Die Oberfläche ließ sich nicht im Hintergrund starten. Der Nutzer kann sie selbst starten: "
                "python -m ebilanz (oder Doppelklick auf „Nullkommanix starten.bat“)."
            )
    return antwort
