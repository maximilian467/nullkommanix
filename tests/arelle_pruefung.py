"""Unabhängige XBRL-Prüfung mit Arelle, ohne Internet, gegen das amtliche Taxonomiepaket.

Arelle prüft XML-Schema, XBRL 2.1, Dimensionen und Summenregeln. Die zusätzlichen Regeln der
Finanzverwaltung (Mussfelder, Kontennachweis) prüft nur ERiC.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

WURZEL = Path(__file__).parent.parent
_KATALOG = """<?xml version="1.0" encoding="UTF-8"?>
<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">
<rewriteURI uriStartString="http://www.xbrl.de/taxonomies/" rewritePrefix="../"/></catalog>"""
_PAKET = """<?xml version="1.0" encoding="UTF-8"?>
<tp:taxonomyPackage xmlns:tp="http://xbrl.org/2016/taxonomy-package" xml:lang="de">
<tp:identifier>http://www.xbrl.de/taxonomies/</tp:identifier><tp:name>HGB {v}</tp:name>
</tp:taxonomyPackage>"""


def paket(version: str, ordner: Path) -> Path:
    ziel = ordner / f"arelle-hgb-{version}.zip"
    if not ziel.exists():
        with zipfile.ZipFile(WURZEL / "taxonomien" / f"hgb-{version}.zip") as quelle:
            with zipfile.ZipFile(ziel, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as neu:
                for name in quelle.namelist():
                    if not name.endswith("/"):
                        neu.writestr(f"hgb/{name}", quelle.read(name))
                neu.writestr("hgb/META-INF/catalog.xml", _KATALOG)
                neu.writestr("hgb/META-INF/taxonomyPackage.xml", _PAKET.format(v=version))
    return ziel


def pruefen(dateien: list[Path], version: str, ordner: Path) -> tuple[list[str], str]:
    """(Beanstandungen, gesamte Ausgabe). Leere Liste heißt: gültig."""
    befehl = [
        sys.executable, "-m", "arelle.CntlrCmdLine",
        "--file", "|".join(str(d) for d in dateien),
        "--packages", str(paket(version, ordner)),
        "--internetConnectivity", "offline",
        "--disablePersistentConfig",
        "--validate", "--calc", "xbrl21",
        "--logFormat", "[%(messageCode)s] %(levelname)s %(message)s",
    ]  # fmt: skip
    lauf = subprocess.run(befehl, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    ausgabe = lauf.stdout + lauf.stderr
    zeilen = [
        z for z in ausgabe.splitlines()
        if (" ERROR " in z or " WARNING " in z or "INCONSISTENCY" in z or "Traceback" in z or "Exception" in z)
    ]  # fmt: skip
    if ausgabe.count("validated in") < len(dateien):
        zeilen.append("Arelle hat nicht alle Dateien geprüft.")
    return zeilen, ausgabe


if __name__ == "__main__":
    import tempfile

    mit = Path(tempfile.gettempdir())
    beanstandungen, text = pruefen([Path(a) for a in sys.argv[2:]], sys.argv[1], mit)
    print(text)
    sys.exit(bool(beanstandungen))
