"""Nachbildung der ERiC-Bibliothek mit echten C-Funktionszeigern.

Damit laufen alle Aufrufe durch dieselbe Typumwandlung wie bei der echten Bibliothek. Fachlich
prüft sie nichts: Ob die Finanzverwaltung einen Datensatz annimmt, zeigt nur das echte ERiC.
"""

from __future__ import annotations

import ctypes
from ctypes import CFUNCTYPE, POINTER, c_void_p, cast

from ebilanz.eric import _SIGNATUREN, DruckParameter, VerschluesselungsParameter, signaturen_setzen

VERSION = (
    "<EricVersion><Bibliothek><Name>libericapi.so</Name><Produktversion>{}</Produktversion></Bibliothek></EricVersion>"
)


class Nachbau:
    def __init__(self, code=0, rueckgabe="", antwort="", version="45, 2, 6, 0", zertifikat=0):
        self.code, self.rueckgabe, self.antwort = code, rueckgabe, antwort
        self.versionstext, self.zertifikat = version, zertifikat
        self.puffer: dict[int, ctypes.Array] = {}
        self.aufrufe: list[tuple] = []
        self._halten = []
        for name, (ergebnis, argumente) in _SIGNATUREN.items():
            typ = CFUNCTYPE(ergebnis, *argumente)
            zeiger = typ(getattr(self, "_" + name))
            self._halten.append(zeiger)
            # Über die Adresse neu gebunden: wie eine Funktion aus einer DLL
            setattr(self, name, typ(cast(zeiger, c_void_p).value))
        signaturen_setzen(self)

    def _schreiben(self, griff, text):
        self.puffer[griff] = ctypes.create_string_buffer(text.encode("utf-8"))

    def _EricInitialisiere(self, plugins, protokoll):
        self.aufrufe.append(("start", plugins, protokoll))
        return 0

    def _EricBeende(self):
        self.aufrufe.append(("ende",))
        return 0

    def _EricVersion(self, puffer):
        self._schreiben(puffer, VERSION.format(self.versionstext))
        return 0

    def _EricRueckgabepufferErzeugen(self):
        griff = 1000 + len(self.aufrufe) * 100 + len(self.puffer)
        self._schreiben(griff, "")
        return griff

    def _EricRueckgabepufferInhalt(self, griff):
        return ctypes.addressof(self.puffer[griff])

    def _EricRueckgabepufferFreigeben(self, griff):
        del self.puffer[griff]
        return 0

    def _EricHoleFehlerText(self, code, puffer):
        self._schreiben(puffer, f"Text zu {code}: Prüfung")
        return 0

    def _EricGetHandleToCertificate(self, griff, info, pfad):
        self.aufrufe.append(("zertifikat", pfad))
        griff[0] = 77
        return self.zertifikat

    def _EricCloseHandleToCertificate(self, griff):
        self.aufrufe.append(("zertifikat zu", griff))
        return 0

    def _EricBearbeiteVorgang(self, xml, datenart, flags, druck, schluessel, rueckgabe, antwort):
        # Über die Adresse gelesen, wie es C täte, unabhängig von der Python-Klasse des Aufrufers
        d = cast(cast(druck, c_void_p), POINTER(DruckParameter)).contents if druck else None
        s = cast(cast(schluessel, c_void_p), POINTER(VerschluesselungsParameter)).contents if schluessel else None
        self.aufrufe.append(
            ("vorgang", xml, datenart, flags, d and (d.version, d.pdfName), s and (s.version, s.zertifikatHandle, s.pin))
        )
        self._schreiben(rueckgabe, self.rueckgabe)
        self._schreiben(antwort, self.antwort)
        return self.code


