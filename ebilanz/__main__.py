"""Start: `python -m ebilanz` öffnet die Oberfläche, `python -m ebilanz --help` zeigt die Befehle."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import NoReturn

from . import agent


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        """Die KI liest JSON von der Standardausgabe, auch wenn sie einen Befehl falsch schreibt."""
        agent.ausgeben({"fehler": [f"Aufruf nicht verstanden: {message}"], "aufruf": self.format_usage().strip()})
        sys.exit(2)


def main() -> int:
    # Umgeleitete Ausgaben wären unter Windows sonst nicht UTF-8.
    for strom in (sys.stdout, sys.stderr):
        strom.reconfigure(encoding="utf-8")
    p = _Parser(prog="python -m ebilanz", description="Nullkommanix: E-Bilanz kostenlos erstellen und übermitteln")
    p.add_argument("--ordner", type=Path, help="Datenordner (sonst „daten“ im Projektordner)")
    unter = p.add_subparsers(metavar="BEFEHL")
    s = unter.add_parser("starten", help="Oberfläche starten (Standard ohne Befehl)")
    s.add_argument("--port", type=int, default=0, help="fester Port (sonst ein freier)")
    s.add_argument("--kein-browser", action="store_true", help="nur die Adresse anzeigen")
    s.add_argument("--dienst", action="store_true", help=argparse.SUPPRESS)
    agent.anmelden(unter)
    a = p.parse_args()
    if a.ordner:
        os.environ["EBILANZ_ORDNER"] = str(a.ordner.resolve())
    if hasattr(a, "funktion"):
        return agent.ausfuehren(a)
    from .server import starten

    starten(getattr(a, "port", 0), not getattr(a, "kein_browser", False), getattr(a, "dienst", False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
