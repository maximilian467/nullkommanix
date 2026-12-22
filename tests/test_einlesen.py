"""Saldenlisten, wie sie Buchhaltungen wirklich liefern: lieber nachfragen als still das Falsche lesen."""

import io
import time
import zipfile
from datetime import date

import pytest

from ebilanz import ablage, einlesen, kontenrahmen
from ebilanz.einlesen import MehrdeutigeSpalten, saldenliste, text_aus, verfallen
from ebilanz.kontenrahmen import ohne_merkkonten, vorschlagen
from ebilanz.modell import Konto, ModellFehler


def salden(text, **mehr):
    return {k.nummer: k.saldo / 100 for k in saldenliste(text, **mehr).konten}


@pytest.mark.parametrize(
    "kopf",
    [
        "Konto;Bezeichnung;Saldo 01.01.2025;Soll;Haben;Saldo 31.12.2025",
        "Konto;Bezeichnung;Saldo 2024;Saldo 2025",
        "Konto;Bezeichnung;Saldo;Soll;Haben;Endsaldo",
        "Konto;Bezeichnung;Saldo Soll;Saldo Haben;Saldo Soll;Saldo Haben",
        "Konto;Bezeichnung;Soll;Haben;Soll;Haben;Soll;Haben",
    ],
)
def test_mehrere_moegliche_endsalden_werden_nicht_geraten(kopf):
    with pytest.raises(MehrdeutigeSpalten):
        saldenliste(f"{kopf}\n1200;Bank;1;2;3;4;5;6")


@pytest.mark.parametrize("eroeffnung", ["Saldenvortrag", "AB", "Saldo alt", "Saldo per 01.01.", "Übertrag", "Vorjahr", "EB-Wert"])
def test_umsaetze_neben_einem_eroeffnungswert_sind_kein_saldo(eroeffnung):
    with pytest.raises(MehrdeutigeSpalten):
        saldenliste(f"Konto;Bezeichnung;{eroeffnung};Soll;Haben;Saldo kumuliert\n1200;Bank;1;2;3;4")


@pytest.mark.parametrize(
    "text",
    [
        "Konto;Bezeichnung;Soll;Haben\n1200;Bank;40;0\n0800;Kapital;0;40",
        "Konto;Bezeichnung;Abteilung;Soll;Haben\n1200;Bank;A;40;0\n0800;Kapital;A;0;40",
        "Konto;Bezeichnung;Soll;Haben;Saldo\n1200;Bank;90;50;40\n0800;Kapital;0;40;-40",
        "Konto;Bezeichnung;EB-Wert;Soll;Haben;Saldo Soll;Saldo Haben\n1200;Bank;1;90;51;40;\n0800;Kapital;1;0;39;;40",
        "Konto;Bezeichnung;EB-Wert;S/H;JVZ Soll;JVZ Haben;Saldo;S/H\n1200;Bank;10;H;90;40;40;S\n0800;Kapital;;;0;40;40;H",
        "Konto;Bezeichnung;S/H;Saldo\n1200;Bank;S;40\n0800;Kapital;H;40",
        "Konto,Bezeichnung,Saldo\n1200,Bank,\"40,00\"\n0800,Kapital,\"-40,00\"",
        "Konto\tBezeichnung\tSaldo\n1.200\tBank\t40\n800.0\tKapital\t-40",
    ],
)
def test_uebliche_aufbauten(text):
    assert salden(text) == {"1200": 40, "0800": -40}


def test_beleg_nennt_die_gelesene_spalte():
    assert "„Saldo Soll“, „Saldo Haben“" in saldenliste("Konto;Name;Saldo Soll;Saldo Haben\n1200;Bank;1;").hinweise[0]


def test_komma_als_trenner_verliert_keine_cent():
    with pytest.raises(ModellFehler, match="mehr Spalten"):
        saldenliste("Konto,Bezeichnung,Saldo\n1200,Bank,1234,56")


def test_zwischensummen_sind_keine_konten():
    text = "Konto;Name;Saldo\n1200;Bank;40\n12;Summe 12;40\n0800;Kapital;-40\n08;Summe 08;-40\n27;Lizenz;0\n4990;Summe Kleinkram;5"
    assert salden(text) == {"1200": 40, "0800": -40, "4990": 5}


def test_mehrere_listen_in_einer_mappe():
    kopf = ["Konto", "Bezeichnung", "Saldo"]
    mappe = _mappe({"SuSa 2024": [kopf, ["1200", "Bank", "10"]], "SuSa 2025": [kopf, ["1200", "Bank", "20"]]})
    with pytest.raises(ModellFehler, match="SuSa 2024, SuSa 2025"):
        text_aus(mappe)
    assert salden(text_aus(mappe, "SuSa 2025")) == {"1200": 20}
    with pytest.raises(ModellFehler, match="gibt es nicht. Vorhanden: SuSa 2024"):
        text_aus(mappe, "2025")


def _mappe(blaetter: dict) -> bytes:
    x = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    aus = io.BytesIO()
    with zipfile.ZipFile(aus, "w") as z:
        namen = "".join(f'<sheet name="{n}" sheetId="{i}" r:id="r{i}"/>' for i, n in enumerate(blaetter, 1))
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{x}" xmlns:r="{r}"><sheets>{namen}</sheets></workbook>')
        ziele = "".join(f'<Relationship Id="r{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(blaetter) + 1))
        z.writestr("xl/_rels/workbook.xml.rels", f"<Relationships>{ziele}</Relationships>")
        for i, zeilen in enumerate(blaetter.values(), 1):
            inhalt = "".join(
                f'<row r="{nr}">' + "".join(f'<c r="{"ABC"[j]}{nr}" t="inlineStr"><is><t>{w}</t></is></c>' for j, w in enumerate(zeile))
                + "</row>"
                for nr, zeile in enumerate(zeilen, 1)
            )
            z.writestr(f"xl/worksheets/sheet{i}.xml", f'<worksheet xmlns="{x}"><sheetData>{inhalt}</sheetData></worksheet>')
    return aus.getvalue()


def test_formel_ohne_ergebnis_ist_nicht_null():
    quelle = zipfile.ZipFile(io.BytesIO(_mappe({"A": [["Konto", "Name", "Saldo"], ["1200", "Bank", "X"]]})))
    aus = io.BytesIO()
    with zipfile.ZipFile(aus, "w") as z:
        for name in quelle.namelist():
            text = quelle.read(name).decode()
            z.writestr(name, text.replace('<c r="C2" t="inlineStr"><is><t>X</t></is></c>', '<c r="C2"><f>A1-B1</f><v></v></c>'))
    with pytest.raises(ModellFehler, match="Zeile 2, Konto 1200.*Formel ohne Ergebnis"):
        saldenliste(text_aus(aus.getvalue()))


def test_liste_ohne_salden_ersetzt_nichts():
    with pytest.raises(ModellFehler, match="Kein Konto"):
        saldenliste("Konto;Name;Saldo\n1200;Bank;0")
    with pytest.raises(ModellFehler, match="Kein Konto"):
        saldenliste("Konto;Name;Saldo\n9000;Saldenvorträge;-7\n9008;Saldenvorträge Debitoren;7")


# ------------------------------------------------------------------- Kontenrahmen


@pytest.mark.parametrize(
    "rahmen, nummer, form, ende",
    [
        ("SKR03", "0820", "GMBH", "subscribed.unpaidCap"), ("SKR04", "2910", "GMBH", "subscribed.unpaidCap"),
        ("SKR03", "0819", "GMBH", "ownSharesdeducted"), ("SKR04", "2909", "GMBH", "ownSharesdeducted"),
        ("SKR03", "0956", "GMBH", "accruals.tax.gewst"), ("SKR04", "3030", "GMBH", "accruals.tax.gewst"),
        ("SKR03", "0964", "GMBH", "accruals.other"), ("SKR04", "3050", "GMBH", "accruals.tax.other"),
        ("SKR03", "1746", "GMBH", "theroffTax"), ("SKR04", "3760", "GMBH", "theroffTax"),
        ("SKR03", "1749", "GMBH", "theroffTax"), ("SKR04", "3726", "GMBH", "theroffTax"),
        ("SKR03", "2114", "GMBH", "PartnersLoans.other"), ("SKR04", "7317", "GMBH", "participationOver25pt"),
        ("SKR03", "2128", "KG", "regularInterest.partners"), ("SKR04", "7328", "KG", "regularInterest.partners"),
        ("SKR03", "2127", "KG", "expenses.annuities"), ("SKR04", "7323", "KG", "expenses.amortDiscount"),
        ("SKR04", "2020", "KG", "liab.other.shareholders"),
        ("SKR03", "8315", "EU", "generalRateVAT"), ("SKR04", "4315", "EU", "generalRateVAT"),
        ("SKR03", "8320", "EU", "untaxable"), ("SKR04", "4320", "EU", "untaxable"),
        ("SKR03", "8335", "EU", "grossSales.UStG13b"), ("SKR04", "4340", "EU", "otherRateVAT"),
        ("SKR03", "8605", "GMBH", "otherOpRevenue.miscellaneous"), ("SKR03", "8610", "GMBH", "nonCashBenefitsOther"),
        # steuerlich unzulässig oder unklar: Das muss ein Mensch entscheiden.
        ("SKR03", "0976", "GMBH", ""), ("SKR04", "3092", "GMBH", ""), ("SKR03", "0968", "GMBH", ""),
        # latente Steuern und selbst geschaffene immaterielle Werte
        ("SKR03", "0983", "GMBH", ""), ("SKR03", "0043", "GMBH", ""), ("SKR04", "0143", "GMBH", ""),
        ("SKR04", "7645", "GMBH", ""), ("SKR04", "7649", "GMBH", ""),
        ("SKR04", "7643", "GMBH", "releaseTaxProv"), ("SKR04", "0980", "GMBH", "fin.otherFinAss.coopShares"),
        ("SKR03", "4655", "GMBH", "limitedDeductible.other"), ("SKR04", "6645", "GMBH", "limitedDeductible.other"),
        ("SKR03", "4638", "GMBH", "gifts.deductible"), ("SKR04", "6625", "GMBH", "gifts.deductible"),
        ("SKR04", "5750", "GMBH", "purchased.reducedRateVAT"), ("SKR03", "3760", "GMBH", "purchased.generalRateVAT"),
        ("SKR04", "5110", "GMBH", "rawMatConsSup.reducedRateVAT"), ("SKR03", "3060", "GMBH", "rawMatConsSup.intraEU"),
        ("SKR04", "5738", "GMBH", "rawMatConsSup.generalRateVAT"), ("SKR03", "3715", "GMBH", "rawMatConsSup.generalRateVAT"),
        ("SKR04", "5885", "GMBH", "rawMatConsSup.inventoryChange"), ("SKR03", "3955", "GMBH", "rawMatConsSup.inventoryChange"),
        ("SKR04", "5746", "GMBH", "purchased.intraEU"), ("SKR03", "3950", "GMBH", "purchased.inventoryChange"),
        ("SKR03", "3106", "GMBH", "services.OtherDedInputTax"), ("SKR03", "3109", "GMBH", "services.OtherNonDedInputTax"),
        ("SKR03", "0570", "EU", "otherFinAss.coopShares"), ("SKR04", "0980", "EU", "otherFinAss.coopShares"),
    ],
)  # fmt: skip
@pytest.mark.parametrize("version", ["6.9", "6.10"])
def test_besondere_konten(version, rahmen, nummer, form, ende):
    konto = Konto(nummer, "", -100)
    kontenrahmen.vorschlagen([konto], rahmen, ablage.taxonomie(version), form, "GKV")
    assert konto.position.endswith(ende) and bool(konto.position) == bool(ende), konto.position


def test_fremder_kontenrahmen_wird_nicht_erkannt():
    skr49 = [
        ("0945", "Bank"), ("0920", "Kasse"), ("8210", "Wareneinkauf"), ("8000", "Erlöse Fest"), ("8010", "Erlöse Speisen"),
        ("6500", "Raumkosten"), ("2110", "Mitgliedsbeiträge"), ("4110", "Mieteinnahmen"), ("6100", "Löhne"),
    ]  # fmt: skip
    assert kontenrahmen.erkennen([Konto(n, t, 100) for n, t in skr49]) == ""
    klein = [("1200", "Bank"), ("8400", "Erlöse"), ("2750", "Mieterträge"), ("4960", "Miete Drucker")]
    assert kontenrahmen.erkennen([Konto(n, t, 100) for n, t in klein]) == "SKR03"


# ---------------------------------------------------------------- Erneut einlesen


@pytest.mark.parametrize("zelle", ['r="C2"><v>1E+300000</v>', 'r="C2"><v>NaN</v>', 'r="AZZZZZ2"><v>1</v>'])
def test_unmoegliche_excel_zellen_werden_sofort_abgelehnt(zelle):
    aus = io.BytesIO()
    with zipfile.ZipFile(aus, "w") as z:
        x = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{x}"><sheetData><row r="2"><c {zelle}</c></row></sheetData></worksheet>')
    with pytest.raises(ModellFehler, match="unzulässige|unmögliche|beschädigt"):
        text_aus(aus.getvalue())


def test_sehr_breite_zeilen_bleiben_schnell():
    start = time.perf_counter()
    assert salden("Konto;Bezeichnung;Saldo\n1200;Bank;40" + ";" * 100_000 + "\n0800;Kapital;-40") == {"1200": 40, "0800": -40}
    assert time.perf_counter() - start < 5


def _vorschlagen(konten):
    kontenrahmen.vorschlagen(konten, "SKR03", ablage.taxonomie("6.9"), "GMBH", "GKV")
    return konten


def test_umsatzsteuer_wechselt_auch_nach_der_freigabe_die_seite():
    alt = _vorschlagen([Konto("1576", "Vorsteuer", 100), Konto("1776", "Umsatzsteuer", -500)])
    assert {k.position.split(".")[1] for k in alt} == {"eqLiab"}
    for k in alt:
        k.vorschlag = False  # vom Menschen bestätigt
    neu = [Konto("1576", "Vorsteuer", 900), Konto("1776", "Umsatzsteuer", -500)]
    assert einlesen.uebernehmen(neu, alt) == 2
    _vorschlagen(neu)
    assert {k.position.split(".")[1] for k in neu} == {"ass"} and all(k.vorschlag for k in neu)


def test_bewusste_zuordnung_mit_neuem_vorzeichen_wird_genannt():
    alt = [Konto("1360", "PayPal", 100, position="bs.ass.currAss.cashEquiv.bank", notiz="wie eine Bank")]
    neu = [Konto("1360", "PayPal", -100)]
    assert einlesen.uebernehmen(neu, alt) == 0
    assert "1360" in einlesen.verfallen(neu, alt)[0]
    assert not einlesen.verfallen([Konto("1360", "PayPal", 50, position="x")], alt)


@pytest.mark.parametrize("rahmen, nummer", [("SKR03", "2281"), ("SKR04", "7641")])
def test_gewerbesteuer_fuer_vorjahre_nach_vorzeichen(rahmen, nummer):
    tax = ablage.taxonomie("6.9")
    konten = [Konto(nummer, "Nachzahlung", 100), Konto(nummer, "Erstattung", -100)]
    vorschlagen(konten, rahmen, tax, "GMBH", "GKV")
    assert [k.position.rsplit(".", 1)[1] for k in konten] == ["prevPeriodPaid", "prevPeriodReceived"]


def test_erstattete_privatsteuer_ist_eine_einlage():
    tax = ablage.taxonomie("6.9")
    konten = [Konto("1811", "Einkommensteuer", 100), Konto("1812", "Erstattung", -100), Konto("1890", "Einlage", -5)]
    vorschlagen(konten, "SKR03", tax, "EU", "GKV")
    assert konten[0].position != konten[1].position == konten[2].position
    konten = [Konto("1811", "Einkommensteuer", 100), Konto("1812", "Erstattung", -100)]
    vorschlagen(konten, "SKR03", tax, "KG", "GKV")
    assert [k.bewegung for k in konten] == ["entnahme", "einlage"]


LISTE = "Konto;Name;Saldo\n1200;Bank;40\n0800;Kapital;-40\n"


def test_vortragskonten_sind_keine_bilanzkonten():
    e = saldenliste(LISTE + "9000;Saldenvorträge Sachkonten;-70\n9008;Saldenvorträge Debitoren;70")
    assert [k.nummer for k in e.konten] == ["1200", "0800"]
    assert any("9000, 9008" in h and "je 70,00 € höher" in h for h in e.hinweise)
    e = saldenliste(LISTE + "9000;Saldenvorträge Sachkonten;-70")
    assert "9000" in [k.nummer for k in e.konten] and any("nicht 0,00" in h for h in e.hinweise)
    assert len(saldenliste(LISTE + "9001;Sondererlöse;-5\n9002;Sonderkosten;5").konten) == 4


def test_weggelassene_konten_werden_genannt():
    hinweise = saldenliste(LISTE + "0027;Lizenz;0\n0410;Regal;0").hinweise
    assert any(h.startswith("2 Konten ohne Saldo wurden weggelassen: 0027, 0410.") for h in hinweise)


def test_kopf_ueber_zwei_zeilen():
    text = "Konto;Name;Saldo;\n;;Soll;Haben\n1200;Bank;40;\n0800;Kapital;;40"
    assert salden(text) == {"1200": 40, "0800": -40}
    with pytest.raises(ModellFehler, match="stehen mehrere Spalten: Januar, Februar"):
        saldenliste("Konto;Name;Saldo;\n;;Januar;Februar\n1200;Bank;40;50")


def test_zeilenenden_alter_mac_programme():
    assert salden("Konto;Name;Saldo\r1200;Bank;40\r0800;Kapital;-40") == {"1200": 40, "0800": -40}


def test_verlorene_zuordnung_wird_genannt():
    alt = [Konto("4964", "Lizenzen", 100, "x"), Konto("1200", "Bank", 100, "y", automatisch=True)]
    assert "4964" in " ".join(verfallen(saldenliste(LISTE).konten, alt))
    assert "1200" not in " ".join(verfallen([], alt))


@pytest.mark.parametrize(
    "kopf",
    [
        "Saldo zum 31.12.2024;31.12.2025", "Saldo per 01.01.2025;Umsatz Soll;Umsatz Haben;Endstand",
        "Saldo zum 01.01.;Bewegung;Stand 31.12.", "Saldo per 31.12.2025;Saldo 31.12.2024",
        "01.01.2025;Soll;Haben;31.12.2025", "Stand 01.01.2025;Soll;Haben;Stand 31.12.2025", "45658;Soll;Haben;46022",
        "Beginn;Soll;Haben;Ende", "Alt;Soll;Haben;Neu", "A;Soll;Haben;B",
        "Vorjahr Soll;Vorjahr Haben;Soll;Haben", "Vorjahr Soll;Vorjahr Haben;Soll;Haben;Stand 31.12.2025",
        "Saldo 31.12.2024;31.12.2025", "Saldo 2024;2025", "Saldo 45657;46022", "Saldo 01.01.2025;Soll;Haben;Stand 31.12.2025",
        "Saldo 01.01.2025;Soll;Haben;Kontostand", "Saldo;Soll;Haben;Saldo neu", "Soll;Haben;Saldo;Soll kum.;Haben kum.;Saldo kum.",
    ],
)  # fmt: skip
def test_anfangswerte_und_umsaetze_gelten_nie_als_endsaldo(kopf):
    n = kopf.count(";") + 1
    zeilen = [f"1200;Bank;{';'.join(['40', '60', '20', '80', '9', '71'][:n])}", f"0800;Kapital;{';'.join(['-40', '0', '40', '-80', '9', '-71'][:n])}"]
    with pytest.raises(MehrdeutigeSpalten):
        saldenliste("\n".join([f"Konto;Bezeichnung;{kopf}", *zeilen]))


@pytest.mark.parametrize(
    "text",
    [
        "Konto;Name;Saldo per 31.12.2025\n1200;Bank;40\n0800;Kapital;-40",
        "Konto;Name;Saldo per 31.12.2025;S/H\n1200;Bank;40;S\n0800;Kapital;40;H",
        "Konto;Name;Jahresumsatz Soll;Jahresumsatz Haben;Saldo per 31.12.2025\n1200;Bank;90;50;40\n0800;Kapital;0;40;-40",
        "Konto;Name;Abteilung;Soll;Haben\n1200;Bank;7;40;\n0800;Kapital;7;;40",
        "Konto;Name;Vorjahr Soll;Vorjahr Haben;Soll;Haben\n1200;Bank;30;;40;\n0800;Kapital;;30;;40",
        "Konto;Name;Saldo 31.12.2025;31.12.2024\n1200;Bank;40;30\n0800;Kapital;-40;-30",
        "Konto;Name;Saldo 2025;2024\n1200;Bank;40;30\n0800;Kapital;-40;-30",
        "Konto;Name;Saldo;Saldo VJ;Vorjahr\n1200;Bank;40;30;30\n0800;Kapital;-40;-30;-30",
        # Ein Konto, das nur im Vorjahr etwas hatte, und eine nummerierte Zwischensumme mit beiden Seiten
        "Konto;Name;Soll;Haben;VJ Soll;VJ Haben\n1200;Bank;40;;30;\n4980;Bedarf;;;50,00;\n0800;Kapital;;40;;80\n1;Summe Klasse 1;40;40;30;80",
        # Zahlen ohne Euro neben Umsätzen auf beiden Seiten
        "Konto;Name;Soll;Haben;USt-Satz;Anzahl Buchungen;Letzte Buchung\n1200;Bank;90;50;19;12;46022\n0800;Kapital;;40;;1;45658",
    ],
)
def test_eindeutige_endsalden_bleiben_lesbar(text):
    assert salden(text) == {"1200": 40, "0800": -40}


@pytest.mark.parametrize("rahmen, material, ware, skonto, bestand", [
    ("SKR03", "3030", "3400", "3736", "3960"), ("SKR04", "5130", "5400", "5736", "5880"),
])  # fmt: skip
def test_skonti_folgen_dem_einkauf(rahmen, material, ware, skonto, bestand):
    tax = ablage.taxonomie("6.9")

    def teile(*nummern):
        konten = [Konto(n, "", -5 if n == skonto else 100) for n in nummern]
        vorschlagen(konten, rahmen, tax, "GMBH", "GKV")
        return [".".join(k.position.split(".")[-2:]) for k in konten]

    nur = ["rawMatConsSup.generalRateVAT", "rawMatConsSup.generalRateVAT", "rawMatConsSup.inventoryChange"]
    assert teile(material, skonto, bestand) == nur
    assert teile(ware, skonto, bestand) == [n.replace("rawMatConsSup", "purchased") for n in nur]
    assert teile(material, ware, skonto)[2] == "purchased.generalRateVAT"


@pytest.mark.parametrize("kopf", ["Anf.-Best.;Soll;Haben;Endbest.", "2024;Soll;Haben;2025", "AB-Wert;Soll;Haben;X", ";Soll;Haben;"])
def test_ruhende_firma_mit_umsaetzen(kopf):
    """Kein Konto hat Soll und Haben zugleich, und das Kapital ist gar nicht bebucht."""
    zeilen = "0800;Kapital;-25.000,00;;;-25.000,00\n1200;Bank;25.000,00;;100,00;24.900,00\n4970;Nebenkosten;;100,00;;100,00"
    with pytest.raises(ModellFehler, match="Mehrere Spalten|Kopfzeile wurde nicht erkannt"):
        saldenliste(f"Konto;Name;{kopf}\n{zeilen}")


def test_merkkonten_gehoeren_nicht_in_die_bilanz():
    konten = [Konto("1200", "Bank", 5), Konto("0800", "Kapital", -5)]
    merk = [Konto("9970", "Investitionsabzugsbetrag", 900000), Konto("9971", "Gegenkonto", -900000)]
    uebrig, hinweise = ohne_merkkonten(konten + merk, "SKR03")
    assert uebrig == konten and "9970 Investitionsabzugsbetrag 9.000,00" in hinweise[0]
    assert ohne_merkkonten(konten + merk, "") == (konten + merk, [])  # in anderen Rahmen können es echte Konten sein
    assert ohne_merkkonten(konten + merk[:1], "SKR04") == (konten + merk[:1], [])  # geht nicht auf: nichts verschweigen


JAHR_2025 = {"beginn": date(2025, 1, 1), "ende": date(2025, 12, 31)}


@pytest.mark.parametrize(
    "kopf, werte",
    [
        # Anfangs- und Vorjahreswerte in zwei Spalten verdrängen den Endsaldo nicht
        ("Saldo 01.01.2025 Soll;Saldo 01.01.2025 Haben;Umsatz Soll;Umsatz Haben;Saldo 31.12.2025", ("20;;90;70;40", ";20;0;20;-40")),
        ("Saldo 01.01.2025 Soll;Saldo 01.01.2025 Haben;Saldo 31.12.2025 Soll;Saldo 31.12.2025 Haben", ("20;;40;", ";20;;40")),
        ("Saldo 31.12.2025;Saldo 31.12.2024", ("40;30", "-40;-30")),
        ("Saldo 2025;Saldo 2024", ("40;30", "-40;-30")),
        ("31.12.2025;Saldo 31.12.2024", ("40;30", "-40;-30")),
        ("31.12.2025;Saldo 31.12.2024;Stand 31.12.2025", ("40;30;40", "-40;-30;-40")),
        # Ein S/H neben dem Anfangswert gilt nicht für den Endsaldo
        ("EB-Wert;S/H;Saldo", ("10;H;40", "10;S;-40")),
        ("EB-Wert;S/H;Saldo;S/H", ("10;H;40;S", "10;S;40;H")),
        ("Saldo;Währung;S/H", ("40;EUR;S", "40;EUR;H")),
        # Was daneben erkennbar kein Saldo ist, stört nicht
        ("USt %;Soll;Haben", (";40;", "19;;40")),
        ("MwSt.;Soll;Haben", (";40;", "19;;40")),
        ("Soll;Haben;Vorjahr Soll;Vorjahr Haben;Abweichung", ("40;;50;;-10", ";40;;50;10")),
        ("EB-Wert;Monat Soll;Monat Haben;JVZ Soll;JVZ Haben;Saldo", ("20;9;3;90;70;40", "-20;0;5;0;20;-40")),
        ("1. Quartal;2. Quartal;Saldo", ("5000;3000;40", "-5000;-3000;-40")),
    ],
)
def test_endsaldo_neben_anderen_spalten(kopf, werte):
    text = f"Konto;Bezeichnung;{kopf}\n1200;Bank;{werte[0]}\n0800;Kapital;{werte[1]}"
    assert salden(text, **JAHR_2025) == {"1200": 40, "0800": -40}


@pytest.mark.parametrize(
    "kopf, werte",
    [
        ("Saldo 01.01.2025;Soll;Haben", ("20;90;70", "-20;0;20")),
        ("Soll;Haben;Saldo 2024", ("40;;30", ";40;-30")),
        ("Saldo Soll;Saldo Haben;Umsatz Soll;Umsatz Haben;Endsaldo", ("20;;90;70;40", ";20;0;20;-40")),
        ("Saldo Soll 2024;Saldo Haben 2024", ("20;", ";20")),
        ("Saldo 30.06.2025", ("20", "-20")),
        ("Saldo;Aktuell", ("2000;4000", "-2000;-4000")),
        # Ruhende Firma aus Excel: volle Euro ohne Komma, das Kapital ist nicht bebucht
        ("Anf.-Best.;S/H;Soll;Haben;Endbest.;S/H", ("25000;S;;100;24900;S", "25000;H;;;25000;H")),
    ],
)
def test_falscher_stichtag_wird_nicht_gelesen(kopf, werte):
    with pytest.raises(MehrdeutigeSpalten):
        saldenliste(f"Konto;Bezeichnung;{kopf}\n1200;Bank;{werte[0]}\n0800;Kapital;{werte[1]}", **JAHR_2025)


@pytest.mark.parametrize("kopf", ["Konto;Bezeichnung;EB-Wert;;Umsatz;;Saldo", "Konto;Bezeichnung;EB-Wert;;Umsatz;;Saldo;"])
def test_verbundene_zellen_am_rechten_rand(kopf):
    text = f"{kopf}\n;;Soll;Haben;Soll;Haben;Soll;Haben\n1200;Bank;20;;90;70;40;\n0800;Kapital;;20;0;20;;40"
    assert salden(text, **JAHR_2025) == {"1200": 40, "0800": -40}


def test_abweichendes_wirtschaftsjahr():
    text = "Konto;Bezeichnung;Saldo 30.06.2026\n1200;Bank;40\n0800;Kapital;-40"
    assert salden(text, beginn=date(2025, 7, 1), ende=date(2026, 6, 30)) == {"1200": 40, "0800": -40}
