from pathlib import Path

import pytest

from ebilanz.taxonomie import laden

TAXONOMIEN = Path(__file__).parent.parent / "taxonomien"


@pytest.fixture(scope="session")
def tax():
    """Taxonomie je Version, nur einmal geladen."""
    return {v: laden(v, TAXONOMIEN, herunterladen=True) for v in ("6.9", "6.10")}


@pytest.fixture(autouse=True)
def datenordner(tmp_path, monkeypatch):
    """Kein Test darf in den echten Benutzerordner schreiben."""
    monkeypatch.setenv("EBILANZ_ORDNER", str(tmp_path / "daten"))
    return tmp_path / "daten"
