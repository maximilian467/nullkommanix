"""Angaben gesammelt eintragen, zum Beispiel aus einer JSON-Datei, die eine KI geschrieben hat.

Es gilt alles oder nichts: Bei Fehlern kommt die vollständige Liste zurück und nichts ist geändert.
Beträge sind Euro ("1.234,56" oder 1234.56), nicht Cent.
"""

from __future__ import annotations

import copy
import difflib
import re
from dataclasses import fields
from decimal import Decimal
from typing import Any, Callable

from .berechnung import form_von, korrekturen, rechtsformen, zuordenbar
from .modell import (
    BEWEGUNGEN,
    GRUPPEN,
    KAPITALARTEN,
    KAPITALKONTO,
    Anlage,
    Gesellschafter,
    Konto,
    ModellFehler,
    Notiz,
    Projekt,
    betrag_lesen,
    betrag_text,
)
from .steuernummer import LAENDER, umrechnen
from .taxonomie import Taxonomie

ABSCHNITTE = (
    "unternehmen", "abschluss", "konten", "gesellschafter", "anlagen", "gewinnermittlung", "kontrolle", "notizen",
)  # fmt: skip
_KAPITALFELDER = ("gesellschafter", "kapitalart", "bewegung")
_ORTE = ("unternehmen", "konten", "kapital", "anlagen", "gewinn", "")


class EintragFehler(ModellFehler):
    def __init__(self, liste: list[str]) -> None:
        super().__init__("Nichts eingetragen. " + " | ".join(liste))
        self.liste = liste


def eintragen(projekt: Projekt, daten: Any, taxonomie: Callable[[Projekt], Taxonomie]) -> list[str]:
    """`daten` in das Projekt übernehmen und beschreiben, was sich geändert hat."""
    if not isinstance(daten, dict):
        raise EintragFehler(["Erwartet wird ein JSON-Objekt mit Abschnitten wie „konten“ oder „unternehmen“."])
    e = _Eintrag(copy.deepcopy(projekt))
    e.alles(daten, taxonomie)
    if e.fehler:
        raise EintragFehler(e.fehler)
    for f in fields(Projekt):
        setattr(projekt, f.name, getattr(e.p, f.name))
    return e.geaendert or ["Keine Änderung"]


class _Eintrag:
    def __init__(self, projekt: Projekt) -> None:
        self.p = projekt
        self.fehler: list[str] = []
        self.geaendert: list[str] = []

    def alles(self, daten: dict[str, Any], taxonomie: Callable[[Projekt], Taxonomie]) -> None:
        for k in daten:
            if k not in ABSCHNITTE:
                self.fehler.append(f"Den Abschnitt „{k}“ gibt es nicht{_meinten(k, ABSCHNITTE)}")
        # Rechtsform und Jahr entscheiden, welche Positionen es gibt, und kommen deshalb zuerst.
        if u := self._abschnitt(daten, "unternehmen"):
            self.unternehmen(dict(u))
        if a := self._abschnitt(daten, "abschluss"):
            self.felder(self.p.abschluss, a, "abschluss")
        if k := self._abschnitt(daten, "kontrolle"):
            self.felder(self.p.kontrolle, k, "kontrolle")
        self.notizen(daten.get("notizen", []))
        if not any(daten.get(k) for k in ("konten", "gesellschafter", "anlagen", "gewinnermittlung")):
            return self.rechtsform(daten, taxonomie) if self.p.abschluss.beginn else None
        try:
            tax = taxonomie(self.p)
        except ModellFehler as fehler:
            return self.fehler.append(str(fehler))
        form = form_von(tax, self.p.unternehmen.rechtsform)
        if not form:
            return self.fehler.append("Zuerst muss unternehmen.rechtsform feststehen (Kürzel siehe Befehl „felder“).")
        self.nur_privatkonten(daten, form)
        self.gesellschafter(self._abschnitt(daten, "gesellschafter"), form)
        self.konten(self._abschnitt(daten, "konten"), zuordenbar(tax, form, self.p.abschluss.verfahren), form)
        self.anlagen(self._abschnitt(daten, "anlagen"), zuordenbar(tax, form, self.p.abschluss.verfahren))
        self.gewinnermittlung(self._abschnitt(daten, "gewinnermittlung"), korrekturen(tax, form))

    def _abschnitt(self, daten: dict[str, Any], name: str) -> dict[str, Any]:
        wert = daten.get(name) or {}
        if not isinstance(wert, dict):
            self.fehler.append(f"{name}: Objekt erwartet, keine Liste.")
            return {}
        return wert

    # --------------------------------------------------------------- Einzelne Felder

    def felder(self, ziel: Any, werte: Any, wo: str, gesperrt: dict[str, str] | None = None, neu: bool = False) -> bool:
        """Bekannte Felder setzen. Liefert, ob sich etwas geändert hat; bei neuen Einträgen zählt jedes genannte Feld."""
        if not isinstance(werte, dict):
            self.fehler.append(f"{wo}: Objekt erwartet.")
            return False
        typen = {f.name: f.type for f in fields(ziel)}
        geaendert = False
        for name, wert in werte.items():
            if gesperrt and name in gesperrt:
                self.fehler.append(f"{wo}.{name}: {gesperrt[name]}")
            elif name not in typen:
                self.fehler.append(f"{wo}: Das Feld „{name}“ gibt es nicht{_meinten(name, typen)}")
            else:
                try:
                    wert = _wert(str(typen[name]), name, wert)
                except ModellFehler as fehler:
                    self.fehler.append(f"{wo}.{name}: {fehler}")
                    continue
                if neu or getattr(ziel, name) != wert:
                    setattr(ziel, name, wert)
                    self.geaendert.append(f"{wo}.{name}")
                    geaendert = True
        return geaendert

    def _steuernummer(self, werte: dict[str, Any], wo: str) -> str | None:
        """Nummer vom Bescheid umrechnen. „bundesland“ hilft nur dabei und wird nicht gespeichert."""
        land = werte.pop("bundesland", None)
        if werte.get("steuernummer"):
            try:
                werte["steuernummer"] = umrechnen(str(werte["steuernummer"]), str(land or ""))
            except ValueError as fehler:
                self.fehler.append(f"{wo}.steuernummer: {fehler} (Feld „bundesland“: {', '.join(LAENDER)})")
                del werte["steuernummer"]
        return land

    def unternehmen(self, werte: dict[str, Any]) -> None:
        land = self._steuernummer(werte, "unternehmen")
        vorher = self.p.unternehmen.steuernummer
        self.felder(self.p.unternehmen, werte, "unternehmen")
        if land and self.p.unternehmen.steuernummer != vorher:
            self.geaendert.append(f"Steuernummer für {land} umgerechnet: {self.p.unternehmen.steuernummer}")

    def rechtsform(self, daten: dict[str, Any], taxonomie: Callable[[Projekt], Taxonomie]) -> None:
        kuerzel = self.p.unternehmen.rechtsform
        if kuerzel:
            tax = taxonomie(self.p)
            if not form_von(tax, kuerzel):
                moeglich = [k for k, _, _ in rechtsformen(tax)]
                self.fehler.append(f"unternehmen.rechtsform: „{kuerzel}“ gibt es nicht. Möglich: {', '.join(moeglich)}")
            self.nur_privatkonten(daten, form_von(tax, kuerzel))

    def nur_privatkonten(self, daten: dict[str, Any], form: str) -> None:
        werte = daten.get("abschluss")
        for feld in ("ausschuettungen", "einlagen", "kapitalanpassung") if form == "EU" and isinstance(werte, dict) else ():
            if werte.get(feld):
                self.fehler.append(f"abschluss.{feld}: Beim Einzelunternehmen kommen diese Beträge von den Privatkonten.")

    # ------------------------------------------------------------------- Listen

    def konten(self, werte: dict[str, Any], moeglich: dict[str, str], form: str) -> None:
        da = {k.nummer: k for k in self.p.konten}
        for nummer, w in werte.items():
            wo = f"konten.{nummer}"
            konto = da.get(nummer)
            if w is None:
                if konto:
                    self.p.konten.remove(konto)
                    self.vermerken(f"Konto {nummer} {konto.name} ({betrag_text(konto.saldo)} €) wurde entfernt.")
                else:
                    self.fehler.append(f"{wo}: Das Konto gibt es nicht.")
                continue
            if isinstance(w, str):
                w = {"position": w}
            if not konto:
                if not (isinstance(w, dict) and w.get("name") and "saldo" in w):
                    self.fehler.append(f"{wo}: Das Konto gibt es nicht. Ein neues Konto braucht name und saldo.")
                    continue
                konto = Konto(nummer)
                self.p.konten.append(konto)
            nur_mensch = {
                "vorschlag": "Bestätigen kann nur der Mensch im Browser.",
                "nummer": "Die Nummer steht schon als Schlüssel da.",
                "automatisch": "Das setzt nur das Programm.",
            }
            vorher = konto.saldo if nummer in da else None
            geaendert = self.felder(konto, w, wo, nur_mensch)
            if isinstance(w, dict) and w.keys() & {"position", *_KAPITALFELDER} and (geaendert or konto.vorschlag):
                konto.automatisch = False  # auch die Übernahme des Vorschlags ist eine Entscheidung
            if vorher is None:
                self.vermerken(f"Konto {nummer} {konto.name} ({betrag_text(konto.saldo)} €) wurde ergänzt.")
            elif vorher != konto.saldo:
                self.vermerken(
                    f"Der Saldo von Konto {nummer} {konto.name} wurde von {betrag_text(vorher)} € "
                    f"auf {betrag_text(konto.saldo)} € geändert."
                )
            p = konto.position
            if p == KAPITALKONTO:
                if form != "PG":
                    self.fehler.append(f"{wo}: „{KAPITALKONTO}“ gibt es nur bei Personengesellschaften.")
                self._kapital(konto, wo)
            elif p and p not in moeglich:
                self.fehler.append(f"{wo}: Die Position „{p}“ gibt es hier nicht{_meinten(p, moeglich)}")
            else:
                if isinstance(w, dict) and any(w.get(f) for f in _KAPITALFELDER):
                    self.fehler.append(f"{wo}: {', '.join(_KAPITALFELDER)} gibt es nur mit position „{KAPITALKONTO}“.")
                konto.gesellschafter = konto.kapitalart = konto.bewegung = ""
            # Was eine KI ändert, sieht der Mensch vor dem Senden noch einmal.
            konto.vorschlag = bool(p) and (konto.vorschlag or geaendert)

    def vermerken(self, text: str) -> None:
        """Eingriffe in die Salden soll der Mensch sehen, auch wenn die KI sie nicht erwähnt."""
        self.p.notizen.append(Notiz(text, "konten"))
        self.geaendert.append(text)

    def _kapital(self, konto: Konto, wo: str) -> None:
        wer = next((g for g in self.p.gesellschafter if g.nummer == konto.gesellschafter), None)
        if not wer:
            nummern = ", ".join(g.nummer for g in self.p.gesellschafter) or "noch keine eingetragen"
            return self.fehler.append(f"{wo}.gesellschafter: Nummer eines Gesellschafters angeben ({nummern}).")
        arten = KAPITALARTEN[GRUPPEN.get(wer.gruppe, "teil")]
        if konto.kapitalart not in arten:
            self.fehler.append(f"{wo}.kapitalart: Möglich sind {_auswahl(arten)}.")
        bewegungen = {k: v[2] for k, v in BEWEGUNGEN.items() if k != "ergebnis"}
        if konto.bewegung not in bewegungen:
            self.fehler.append(f"{wo}.bewegung: Möglich sind {_auswahl(bewegungen)}.")

    def gesellschafter(self, werte: dict[str, Any], form: str) -> None:
        da = {g.nummer for g in self.p.gesellschafter}
        werte = {n: dict(w) if isinstance(w, dict) else w for n, w in werte.items()}
        for nummer, w in werte.items():
            if isinstance(w, dict):
                self._steuernummer(w, f"gesellschafter.{nummer}")
        for nummer, w in werte.items():
            if form == "PG" and nummer not in da and isinstance(w, dict):
                for feld in ("gruppe", "rechtsform"):  # die Vorgaben des Modells wären geraten
                    if not w.get(feld):
                        self.fehler.append(f"gesellschafter.{nummer}.{feld} fehlt. Erlaubte Werte nennt „felder“.")
        self._liste(self.p.gesellschafter, "nummer", Gesellschafter, werte, "gesellschafter")
        # Nur prüfen, was gerade kommt: Im Browser kann ein anderer Gesellschafter noch halb ausgefüllt sein.
        for nummer, w in werte.items():
            if isinstance(w, dict) and "gruppe" in w and w["gruppe"] not in GRUPPEN:
                self.fehler.append(f"gesellschafter.{nummer}.gruppe: Möglich sind {', '.join(GRUPPEN)}.")

    def anlagen(self, werte: dict[str, Any], moeglich: dict[str, str]) -> None:
        fix = {n: r for n, r in moeglich.items() if n.startswith("bs.ass.fixAss.")}
        for name, w in list(werte.items()):
            if w is not None and name not in fix:
                self.fehler.append(f"anlagen: Die Position „{name}“ gibt es im Anlagevermögen nicht{_meinten(name, fix)}")
                werte = {k: v for k, v in werte.items() if k != name}
        self._liste(self.p.anlagen, "position", Anlage, werte, "anlagen")

    def _liste(self, liste: list, schluessel: str, klasse: type, werte: dict[str, Any], wo: str) -> None:
        for name, w in werte.items():
            eintrag = next((x for x in liste if getattr(x, schluessel) == name), None)
            neu = eintrag is None
            if w is None:
                if eintrag:
                    liste.remove(eintrag)
                    self.geaendert.append(f"{wo}.{name} entfernt")
                continue
            if not eintrag:
                eintrag = klasse(**{schluessel: name})
                liste.append(eintrag)
                self.geaendert.append(f"{wo}.{name} angelegt")
            self.felder(eintrag, w, f"{wo}.{name}", {schluessel: "Steht schon als Schlüssel da."}, neu)

    def gewinnermittlung(self, werte: dict[str, Any], moeglich: list[str]) -> None:
        for name, w in werte.items():
            wo = f"gewinnermittlung.{name}"
            if name not in moeglich:
                grund = _meinten(name, moeglich) if moeglich else ". Kapitalgesellschaften haben diesen Abschnitt nicht."
                self.fehler.append(f"{wo}: Diese Korrektur gibt es hier nicht{grund}")
            elif w is None:
                if self.p.gewinnermittlung.pop(name, None) is not None:
                    self.geaendert.append(f"{wo} entfernt")
            else:
                try:
                    betrag = _euro(w)
                except ModellFehler as fehler:
                    self.fehler.append(f"{wo}: {fehler}")
                    continue
                if self.p.gewinnermittlung.get(name) != betrag:
                    self.p.gewinnermittlung[name] = betrag
                    self.geaendert.append(wo)

    def notizen(self, werte: Any) -> None:
        if not isinstance(werte, list):
            return self.fehler.append("notizen: Liste erwartet.")
        for w in werte:
            n = {"text": w} if isinstance(w, str) else w
            text = n.get("text") if isinstance(n, dict) and not set(n) - {"text", "ort"} else None
            if not isinstance(text, str) or not text.strip():
                self.fehler.append("notizen: Jeder Eintrag ist ein Text oder {text, ort}.")
            elif n.get("ort", "") not in _ORTE:
                self.fehler.append(f"notizen.ort: Möglich sind {', '.join(_ORTE[:-1])}.")
            elif not any(x.text == n["text"].strip() for x in self.p.notizen):
                self.p.notizen.append(Notiz(n["text"].strip(), n.get("ort", "")))
                self.geaendert.append(f"Notiz: {n['text'].strip()}")


# -------------------------------------------------------------------------- Werte


def _wert(typ: str, name: str, wert: Any) -> Any:
    if typ.startswith("int"):
        return _euro(wert) if wert is not None else None if "None" in typ else 0
    if typ == "bool":
        if not isinstance(wert, bool):
            raise ModellFehler("true oder false erwartet.")
        return wert
    if isinstance(wert, bool) or not isinstance(wert, (str, int, type(None))):
        raise ModellFehler("Text erwartet.")
    text = "" if wert is None else str(wert).strip()
    if name in ("beginn", "ende", "vorjahr_beginn", "vorjahr_ende") and text:
        if m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text):
            text = f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}"
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ModellFehler("Datum als JJJJ-MM-TT erwartet.")
    return text


def _euro(wert: Any) -> int:
    if isinstance(wert, bool) or not isinstance(wert, (int, float, str)):
        raise ModellFehler("Betrag in Euro erwartet, zum Beispiel \"1.234,56\".")
    if isinstance(wert, str):
        if not wert.strip():
            raise ModellFehler("Der Betrag ist leer. Für null bitte 0 angeben.")
        return betrag_lesen(wert)
    cent = Decimal(str(wert)) * 100
    if not cent.is_finite() or cent != int(cent):
        raise ModellFehler(f"{wert} hat mehr als zwei Nachkommastellen.")
    return int(cent)


def _meinten(name: str, moeglich: Any) -> str:
    nah = difflib.get_close_matches(name, list(moeglich), 3, 0.6)
    return f". Gemeint: {' oder '.join(nah)}?" if nah else "."


def _auswahl(werte: dict[str, str]) -> str:
    return ", ".join(f"{k} ({v})" for k, v in werte.items())
