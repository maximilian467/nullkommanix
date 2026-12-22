# Nullkommanix

[![Tests](https://github.com/maximilian467/nullkommanix/actions/workflows/tests.yml/badge.svg)](https://github.com/maximilian467/nullkommanix/actions/workflows/tests.yml)
[![Lizenz: MIT](https://img.shields.io/badge/Lizenz-MIT-1d5c43.svg)](LICENSE)

**Ihre E-Bilanz für 0,nix €.** Nullkommanix macht aus den Unterlagen Ihrer Buchhaltung eine E-Bilanz nach § 5b EStG. Die
Schreibarbeit übernimmt ein KI-Agent wie Claude Code oder Codex. Sie prüfen am Ende im Browser, geben frei und senden selbst
an das Finanzamt.

![Übersicht im Browser mit Bilanzsumme, Jahresergebnis und den Angaben im Kopf der E-Bilanz](doku/uebersicht.jpg)

**Stand:** Version 0.2. Berechnung und XBRL sind gegen das amtliche Schema geprüft. Mit dem echten ERiC, der
Bibliothek der Finanzverwaltung, wurde noch **nicht** gesendet, denn dafür ist eine Hersteller-ID nötig. Vor der ersten
echten Abgabe unbedingt amtlich prüfen lassen und eine Testübermittlung ausführen. Das Programm ist keine Steuerberatung.

## So geht es

1. [Python](https://www.python.org/downloads/) 3.10 oder neuer installieren und diesen Ordner herunterladen, über „Code“ →
   „Download ZIP“ oder mit

   ```
   git clone https://github.com/maximilian467/nullkommanix.git
   ```
2. Unterlagen in den Ordner [`eingang`](eingang/LIESMICH.txt) legen: mindestens die Summen- und Saldenliste, am besten auch
   Bilanz, Vorjahresbilanz und Anlagenverzeichnis.
3. In diesem Ordner Claude Code (`claude`) oder Codex (`codex`) starten und schreiben: **Mach meine E-Bilanz.**
4. Fragen beantworten. Danach öffnet sich die Übersicht im Browser. Dort alles mit den Unterlagen vergleichen. Falsches
   ändern Sie selbst, oder Sie sagen es der KI; die Seite aktualisiert sich von allein.
5. „Geprüft, ich gebe frei“ klicken. Senden können Sie dann im Browser, oder Sie sagen der KI, dass sie senden soll. Die PIN
   Ihres Zertifikats geben Sie in beiden Fällen selbst im Browser ein.

**Ohne KI** geht es auch: `Nullkommanix starten.bat` doppelklicken (macOS und Linux: `python3 -m ebilanz`) und Schritt für
Schritt ausfüllen. Zum Umsehen gibt es dort drei erfundene Beispiele.

## Wer sieht meine Daten?

- Das Programm selbst sendet nichts, bis Sie die Übermittlung auslösen. Alles liegt in den Ordnern `eingang` und `daten`.
  Git ignoriert beide, damit nichts davon auf GitHub landet.
- **Ihr KI-Agent schickt die Unterlagen, die er liest, an seinen Anbieter.** Prüfen Sie dessen Bedingungen, besonders wenn
  Sie für andere arbeiten oder Lohndaten darin stehen.
- Die KI hat keinen Befehl zum Freigeben, und ihre Anleitung verbietet es ihr. Technisch erzwingen lässt sich das nicht,
  weil sie auf Ihrem Rechner dieselben Rechte hat wie Sie. Die eigentliche Sperre ist Ihre PIN: Ohne sie kann niemand
  senden, und Sie geben sie nur im Browser ein. Sehen Sie sich vorher die Zahlen noch einmal an.
- Ändert die KI über das Programm einen Kontensaldo, steht das in der Übersicht.

## Was Sie zum Senden brauchen

| Was | Woher | Dauer |
|---|---|---|
| ERiC 44 oder neuer, empfohlen 45.2.6.0 | [ELSTER-Entwicklerbereich](https://www.elster.de/eportal/infoseite/entwickler), nach Registrierung | wenige Tage |
| Hersteller-ID, 5 Ziffern | dort beantragen | Tage bis Wochen |
| ELSTER-Zertifikat (`.pfx`) mit PIN | [Mein ELSTER](https://www.elster.de), kostenloses Konto mit Zertifikatsdatei | 1 bis 2 Wochen |

Eingetragen wird es im Schritt „Senden“, oder Sie nennen der KI die Dateien. Die PIN speichert das Programm nie. Den
Lizenzvertrag von ERiC müssen Sie selbst lesen und annehmen. Ohne diese drei Dinge erzeugt und prüft das Programm die
XBRL-Datei trotzdem.

**Wer das Programm an andere weitergibt,** ist Softwarehersteller im Sinne des ERiC-Lizenzvertrags. Er braucht eine eigene
Hersteller-ID und hat Pflichten, zum Beispiel Support und aktuelle Versionen. ERiC liegt deshalb nicht bei. Eine eigene ID
lässt sich in `ebilanz/versand.py` voreinstellen; ob sie öffentlich stehen darf, vorher mit ELSTER klären.

**Eilig?** [myebilanz BASIS](https://www.myebilanz.de) ist ein fertiges, kostenloses Windows-Programm, das ohne eigene
Hersteller-ID sendet.

## Was Version 0.2 nicht kann

- keine Handelsbilanz mit Überleitungsrechnung. Gesendet wird immer eine Steuerbilanz; stimmt Ihre Handelsbilanz damit
  überein, nehmen Sie einfach deren Werte
- keine Restlaufzeiten und Sicherheiten von Forderungen und Schulden, kein Anhang, kein Lagebericht
- keine Ergebnisverwendung: Ausweis vor Verwendung des Ergebnisses. Die Pflichtrücklage der UG selbst beachten
- keine Eröffnungs-, Zwischen- oder Liquidationsbilanzen
- keine Sonder- und Ergänzungsbilanzen; ob sie nötig sind, wird nur angegeben
- keine Branchentaxonomien (Banken, Versicherungen, Krankenhäuser, Land- und Forstwirtschaft), keine KGaA
- keine Wirtschaftsjahre vor 2025

## Wie die E-Bilanz technisch aussieht

- Der Inhalt ist eine **XBRL-Datei**. Welche Positionen es gibt und welche Pflicht sind, legt die amtliche **Taxonomie** fest,
  veröffentlicht auf [esteuer.de](https://www.esteuer.de). Version 6.9 gilt hier für Wirtschaftsjahre, die 2025 oder 2026
  beginnen, 6.10 für spätere.
- Ein Teil sind Stammdaten (GCD), der andere Bilanz, GuV, Betriebsvermögensvergleich, Kapitalkonten, Anlagenspiegel und
  Kontennachweis (GAAP). Leere Pflichtfelder werden ausdrücklich als leer gesendet (`xsi:nil`).
- Drumherum liegt ein **ELSTER-XML-Umschlag** mit Verfahren `ElsterBilanz`, Datenart `Bilanz`, Finanzamt und Hersteller-ID.
- **ERiC** prüft das Ganze mit den amtlichen Regeln, verschlüsselt es mit dem Zertifikat und sendet es. Die Rückmeldung
  enthält das Transferticket als Nachweis.

## Für Entwickler

Zur Laufzeit wird nur die Standardbibliothek gebraucht. Die Module in `ebilanz/`: `taxonomie` liest die amtlichen Dateien,
`modell` ist das Projektformat, `ablage` speichert es, `einlesen` liest Saldenlisten, `kontenrahmen` schlägt Zuordnungen vor,
`berechnung` rechnet und prüft, `ansicht` baut Bilanz und Suche auf, `xbrl` schreibt die Dateien, `eric` spricht mit der
Bibliothek, `versand` steuert Ablauf und Protokoll. `agent` enthält die Befehle für die KI, `eintragen` übernimmt ihre
Angaben, `server` und `web/` sind die Oberfläche. Die Anleitung für Agenten ist `AGENTS.md`;
`CLAUDE.md` verweist nur darauf.

```
pip install -e ".[test]"
python -m pytest -m "not arelle"     # schnell
python -m pytest -m arelle           # unabhängige XBRL-Prüfung mit Arelle, einige Minuten
python -m ebilanz --help              # alle Befehle
```

Beim ersten Lauf laden die Tests die Taxonomien von esteuer.de. GitHub führt sie bei jeder Änderung unter Windows, macOS und
Linux aus.

## Lizenz

[MIT](LICENSE): frei nutzen, ändern und weitergeben, ohne Gewähr. Nullkommanix ist ein privates Projekt und kein Angebot der
Finanzverwaltung oder der DATEV eG. Die Zuordnung der Konten aus SKR03 und SKR04 ist ein eigener Vorschlag und nicht von
DATEV bestätigt. ELSTER, ERiC, DATEV und myebilanz sind Bezeichnungen ihrer jeweiligen Inhaber.
