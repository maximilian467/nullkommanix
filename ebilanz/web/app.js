// Oberfläche ohne Framework. Alles, was gerechnet oder geprüft wird, macht der lokale Server.

const ANKER = new URLSearchParams(location.hash.slice(1));
if (ANKER.get("token")) {
  sessionStorage.setItem("token", ANKER.get("token"));
  history.replaceState(null, "", "/");
}
const TOKEN = sessionStorage.getItem("token") || "";
addEventListener("hashchange", () => location.reload()); // Adresse von Hand in dieses Fenster eingefügt
/** Nach dem Neuladen soll dieselbe Seite wieder da sein. Das Token gehört nicht in die Adresse. */
const merken = () => history.replaceState(null, "", z.projekt ? "/#" + new URLSearchParams({ projekt: z.name, schritt: z.schritt }) : "/");
const app = document.getElementById("app");

const SCHRITTE = [
  ["unternehmen", "Unternehmen"],
  ["konten", "Konten"],
  ["kapital", "Kapital und Gewinn"],
  ["anlagen", "Anlagevermögen"],
  ["pruefen", "Übersicht"],
  ["senden", "Senden"],
];
const ORT = { gewinn: "kapital" };

const z = {
  basis: null, name: "", projekt: null, regeln: null, rechnung: null, rechenfehler: "",
  schritt: "unternehmen", filter: "alle", rahmen: "auto", laenge: 4, gespeichert: true, antwort: null,
  stand: "", mitKonten: false, geholt: 0, geladen: "", neues: [],
  abgelegt: null, // Fassung, die zuletzt auf der Platte lag: nur dagegen zeigt sich, was die KI geändert hat
};

// ------------------------------------------------------------------ Hilfen

async function ruf(name, daten = {}) {
  let antwort;
  try {
    antwort = await fetch("/api/" + name, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Token": TOKEN },
      body: JSON.stringify(daten),
    });
  } catch {
    throw new Error("Das Programm antwortet nicht. Läuft das Startfenster noch?");
  }
  const inhalt = await antwort.json();
  if (!antwort.ok) throw Object.assign(new Error(inhalt.fehler || "Unbekannter Fehler"), { status: antwort.status });
  return inhalt;
}

function h(tag, merkmale, ...kinder) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(merkmale || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k in e && k !== "list" && k !== "role") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kinder.flat(9).filter((x) => x !== null && x !== undefined && x !== false));
  return e;
}

let notizUhr;
function notiz(text, fehler = false) {
  const n = document.getElementById("notiz");
  n.textContent = text;
  n.className = fehler ? "fehler" : "";
  clearTimeout(notizUhr);
  notizUhr = setTimeout(() => (n.textContent = ""), fehler ? 9000 : 4000);
}

/** Knopf, der während der Arbeit gesperrt ist und Fehler anzeigt. */
function knopf(text, tun, klasse = "", merkmale = {}) {
  const b = h("button", { type: "button", class: klasse, ...merkmale }, text);
  b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      await tun();
    } catch (f) {
      notiz(f.message, true);
    } finally {
      b.disabled = merkmale.disabled || false;
    }
  });
  return b;
}

const euro = new Intl.NumberFormat("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const geld = (cent) => euro.format(cent / 100);

/** Deutsche Schreibweise in Cent; null, wenn der Text kein Betrag ist. */
function geldLesen(text) {
  let t = text.replace(/[\s€']/g, "").replace("−", "-");
  if (!t) return 0;
  if (/^[+-]?(\d{1,3}(\.\d{3})+|\d+)(,\d{1,2})?$/.test(t)) t = t.replaceAll(".", "").replace(",", ".");
  else if (!/^[+-]?\d+\.\d{2}$/.test(t)) return null;
  const [ganz, bruch = ""] = t.replace(/^[+-]/, "").split(".");
  const cent = Number(ganz) * 100 + Number((bruch + "00").slice(0, 2));
  return !Number.isSafeInteger(cent) ? null : t.startsWith("-") ? -cent : cent;
}

function geldfeld(wert, setzen, merkmale = {}) {
  const leer = wert === null || wert === undefined;
  const e = h("input", { type: "text", class: "geld", inputMode: "decimal", value: leer ? "" : geld(wert), ...merkmale });
  e.addEventListener("change", () => {
    const cent = geldLesen(e.value);
    e.classList.toggle("falsch", cent === null);
    if (cent === null) return notiz(`„${e.value}“ ist kein Betrag. Beispiel: 1.234,56`, true);
    const nichts = merkmale.leerErlaubt && !e.value.trim();
    e.value = nichts ? "" : geld(cent);
    setzen(nichts ? null : cent);
  });
  return e;
}

function feld(beschriftung, eingabe, breite = "", hinweis = "") {
  return h("label", { class: "feld " + breite }, h("span", {}, beschriftung), eingabe, hinweis && h("small", {}, hinweis));
}

function textfeld(objekt, schluessel, merkmale = {}, danach = geaendert) {
  const e = h("input", { type: "text", value: objekt[schluessel] ?? "", ...merkmale });
  e.addEventListener("change", () => { objekt[schluessel] = e.value.trim(); danach(); });
  return e;
}

function auswahlfeld(objekt, schluessel, optionen, danach = geaendert, leer = "Bitte wählen", merkmale = {}) {
  const e = h("select", merkmale, leer && h("option", { value: "" }, leer), optionen.map(([w, t]) => h("option", { value: w }, t)));
  e.value = objekt[schluessel] ?? "";
  e.addEventListener("change", () => { objekt[schluessel] = e.value; danach(); });
  return e;
}

// ------------------------------------------------------- Speichern und Rechnen

let uhr;
let laufend = Promise.resolve();
function geaendert() {
  z.gespeichert = false;
  standZeichnen();
  clearTimeout(uhr);
  uhr = setTimeout(sichern, 500);
}

/** Speichern und neu rechnen, streng nacheinander, damit nie ein alter Stand gewinnt. */
function sichern() {
  clearTimeout(uhr);
  laufend = laufend.catch(() => {}).then(async () => {
    if (!z.gespeichert) {
      z.gespeichert = true; // Was ab jetzt geändert wird, setzt den Merker wieder zurück.
      const fassung = structuredClone(z.projekt);
      try {
        z.stand = (await ruf("projekt/speichern", { name: z.name, projekt: fassung, stand: z.stand })).stand;
        z.abgelegt = fassung;
      } catch (f) {
        if (f.status === 409) {
          const alt = z.projekt, basis = z.abgelegt;
          try { await holen(); } finally { offeneEingabe(); verlustMelden(alt, basis); }
          return zeichnenMitFokus();
        }
        z.gespeichert = false;
        notiz("Nicht gespeichert: " + f.message, true);
        uhr = setTimeout(sichern, 5000);
      }
    }
    await rechnen();
    standZeichnen();
  });
  return laufend;
}

/** Änderung an p sofort speichern, rechnen und anzeigen. Liefert, ob sie ankam; sonst steht schon eine Meldung da. */
async function festhalten(p = z.projekt) {
  if (p !== z.projekt) throw new Error(VERALTET); // Inzwischen wurde eine neue Fassung geholt, p speichert niemand mehr.
  z.gespeichert = false;
  await sichern();
  zeichnen();
  return z.gespeichert && p === z.projekt;
}

async function rechnen() {
  try {
    z.rechnung = await ruf("rechnung", { projekt: z.projekt });
    z.rechenfehler = "";
  } catch (f) {
    z.rechnung = null;
    z.rechenfehler = f.message;
  }
}

/** Gespeicherte Fassung laden, zum Beispiel nachdem die KI etwas geändert hat. */
async function holen() {
  const r = await ruf("projekt/oeffnen", { name: z.name });
  const alt = z.geladen === z.name ? z.abgelegt : null;
  const neues = alt ? andereTeile(alt, r.projekt) : [];
  z.neues = alt ? [...new Set([...z.neues, ...neues])] : [];
  Object.assign(z, { projekt: r.projekt, abgelegt: structuredClone(r.projekt), geladen: z.name, gespeichert: true, geholt: z.geholt + 1 });
  document.getElementById("auswahl").close(); // Der Dialog gehört noch zur alten Fassung.
  try {
    await regelnLaden();
  } catch (f) {
    if (f.status !== 400) throw f;
    // Zum Beispiel ein Beginn vor 2025: Das Projekt muss trotzdem aufgehen, sonst ist das Datum nie zu korrigieren.
    z.regeln = { version: "", form: "", positionen: [], korrekturen: [], nach: {} };
    notiz(f.message, true);
  }
  await rechnen();
  z.stand = r.stand; // zuletzt: Scheitert etwas davor, holt es der nächste Abgleich nach
}

const TEILE = {
  unternehmen: "Unternehmen", abschluss: "Wirtschaftsjahr und Vorjahr", konten: "Konten", gesellschafter: "Gesellschafter",
  anlagen: "Anlagevermögen", gewinnermittlung: "Steuerliche Korrekturen", kontrolle: "Vergleichswerte",
};
/** Zum Vergleichen: Leere Felder und die Reihenfolge der Felder sind kein Unterschied. */
const inhalt = (x) => JSON.stringify(x, (_, w) => (w && typeof w === "object" && !Array.isArray(w)
  ? Object.fromEntries(Object.entries(w).filter(([, y]) => y || y === 0).sort(([a], [b]) => (a < b ? -1 : 1))) : w));
const andereTeile = (a, b) => Object.keys(TEILE).filter((k) => inhalt(a[k]) !== inhalt(b[k]));
/** Eingaben in `alt` seit der gespeicherten Fassung `basis` sind weg, weil die KI schneller war. */
function verlustMelden(alt, basis) {
  const teile = andereTeile(alt, basis).map((k) => TEILE[k]).join(", ");
  notiz("Die KI hat das Projekt gleichzeitig geändert. Ihre letzten Eingaben wurden nicht übernommen, bitte "
    + (teile ? `dort alles nachsehen: ${teile}.` : "wiederholen."), true);
}
/** Vor dem Austauschen der Seite: Was gerade getippt wird, noch der alten Fassung zurechnen, damit die Meldung es nennt. */
function offeneEingabe() {
  const e = document.activeElement;
  document.getElementById("auswahl").close(); // vielleicht erst während des Holens geöffnet
  if (e?.type === "date") e.blur(); // Der Cursor käme sonst zurück auf den Tag, auch wenn er gerade im Jahr stand.
  else if (tippt && app.contains(e)) e.dispatchEvent(new Event("change", { bubbles: true }));
}
const VERALTET = "Das Projekt hat sich gerade geändert. Bitte noch einmal ansehen.";

// Solange jemand tippt oder eine Position aussucht, wird die Seite nicht unter den Händen ausgetauscht.
let tippt = false;
addEventListener("input", () => (tippt = true));
addEventListener("change", () => (tippt = false));
addEventListener("focusout", () => (tippt = false));

let gezeigt = 0;
async function abgleichen() {
  try {
    const r = await ruf("abgleich", { name: z.projekt ? z.name : "" });
    const neu = gezeigt && r.wunsch.nr > gezeigt;
    const imDatum = document.hasFocus() && document.activeElement?.type === "date";
    const frei = !tippt && !imDatum && z.gespeichert && !document.getElementById("auswahl").open;
    if (!neu || frei) gezeigt = r.wunsch.nr;
    if (neu) {
      if (!frei) notiz("Die KI möchte eine andere Seite zeigen, sobald Sie mit der Eingabe fertig sind.");
      else {
        if (z.projekt) await sichern();
        const alt = z.projekt, vorher = JSON.stringify(alt);
        await oeffnen(r.wunsch.projekt, r.wunsch.schritt);
        if (alt && JSON.stringify(alt) !== vorher) notiz("Ihre letzte Eingabe wurde nicht übernommen. Bitte wiederholen.", true);
      }
    } else if (z.projekt && r.stand && r.stand !== z.stand && z.gespeichert && frei) {
      const hoehe = scrollY, alt = z.projekt, vorher = JSON.stringify(alt), basis = z.abgelegt;
      let geholt = false, neues = false;
      await (laufend = laufend.catch(() => {}).then(async () => {
        // Ein gerade laufendes Speichern hat diese Fassung vielleicht schon geholt oder selbst geschrieben.
        if (r.stand === z.stand || !z.gespeichert) return;
        await holen();
        [geholt, neues] = [true, inhalt(z.abgelegt) !== inhalt(basis)];
      }));
      if (geholt) {
        offeneEingabe();
        const verloren = JSON.stringify(alt) !== vorher;
        zeichnenMitFokus();
        scrollTo(0, hoehe);
        if (verloren) verlustMelden(alt, basis);
        else if (neues) notiz("Von der KI aktualisiert.");
      }
    }
  } catch { /* Der nächste Versuch kommt gleich. */ }
  setTimeout(abgleichen, 2000);
}

async function regelnLaden() {
  const u = z.projekt.unternehmen, a = z.projekt.abschluss;
  z.regeln = await ruf("regeln", { rechtsform: u.rechtsform, beginn: a.beginn, verfahren: a.verfahren });
  z.regeln.nach = Object.fromEntries([...z.regeln.positionen, ...z.regeln.korrekturen].map((p) => [p.name, p]));
}

// --------------------------------------------------------------- Startseite

function startseite() {
  merken();
  const eingabe = h("input", { type: "text", placeholder: "Muster GmbH 2025", maxLength: 80, value: "" });
  const anlegen = async (projekt) => {
    const name = eingabe.value.trim();
    if (!name) { eingabe.focus(); throw new Error("Bitte einen Namen für die E-Bilanz eingeben."); }
    const jahr = Number(z.basis.heute.slice(0, 4)) - 1;
    projekt ??= { abschluss: { beginn: `${jahr}-01-01`, ende: `${jahr}-12-31` } };
    await ruf("projekt/speichern", { name, projekt, neu: true });
    await oeffnen(name);
  };
  app.replaceChildren(
    h("div", { class: "start" },
      h("header", {},
        h("h1", {}, "Nullkommanix"),
        h("p", {}, "Ihre E-Bilanz für 0,nix €"),
        h("p", { class: "leise-text" }, "Aus der Summen- und Saldenliste entsteht der amtliche Datensatz für das Finanzamt. Das Programm behält alle Daten auf diesem Rechner, bis Sie selbst senden.")),
      h("div", { class: "zweispaltig" },
        h("section", { class: "block" },
          h("h2", {}, "Neue E-Bilanz"),
          feld("Name", eingabe, "", "Nur für Ihre Übersicht, zum Beispiel Firma und Jahr."),
          h("div", { class: "knoepfe" }, knopf("Anlegen", () => anlegen(), "haupt")),
          h("p", { class: "leise-text" }, "Erst einmal umsehen? Ein erfundenes Beispiel öffnen:"),
          h("div", { class: "knoepfe" },
            [["gmbh", "GmbH"], ["einzelunternehmen", "Einzelunternehmen"], ["gmbh-co-kg", "GmbH & Co. KG"]].map(([art, text]) =>
              knopf(text, async () => {
                const { projekt } = await ruf("beispiel", { art });
                const da = new Set(z.basis.projekte.map((p) => p.name));
                let name = `Beispiel ${text}`;
                for (let n = 2; da.has(name); n++) name = `Beispiel ${text} ${n}`;
                eingabe.value = name;
                await anlegen(projekt);
              })))),
        h("section", { class: "block" },
          h("h2", {}, "Vorhandene"),
          z.basis.projekte.length
            ? h("ul", { class: "liste" }, z.basis.projekte.map((p) =>
                h("li", {}, knopf(p.name, () => oeffnen(p.name)))))
            : h("p", { class: "leise-text" }, "Noch keine E-Bilanz angelegt."),
          h("p", { class: "leise-text" }, "Gespeichert unter ", h("code", {}, z.basis.ordner)))),
      h("section", { class: "block" },
        h("h2", {}, "Mit einer KI geht es schneller"),
        h("p", { class: "leise-text" }, "Unterlagen in den Ordner ", h("code", {}, "eingang"), " legen, dort im Programmordner Claude Code oder Codex starten und schreiben: „Mach meine E-Bilanz.“ Hier prüfen Sie das Ergebnis und geben es frei. Was die KI liest, verarbeitet allerdings ihr Anbieter.")),
      h("p", { class: "leise-text" }, "Dieses Programm ist keine Steuerberatung. Für Inhalt und Zuordnung der Konten sind Sie selbst verantwortlich.")));
}

async function oeffnen(name, schritt = "unternehmen") {
  if (name !== z.name) { z.antwort = null; pin.value = wort.value = ""; entwurf = {}; }
  z.name = name;
  z.schritt = SCHRITTE.some(([id]) => id === schritt) ? schritt : "unternehmen";
  Object.assign(z.basis, await ruf("einrichtung"));
  await holen();
  zeichnen();
  scrollTo(0, 0);
}

// -------------------------------------------------------------- Arbeitsbereich

function zeichnen() {
  const seiten = { unternehmen, konten, kapital, anlagen, pruefen, senden };
  app.replaceChildren(
    h("div", { class: "arbeit" },
      h("nav", { class: "seite", id: "seite", "aria-label": "Schritte" }),
      h("main", { id: "haupt" }, seiten[z.schritt]())));
  standZeichnen();
  merken();
}

/** Felder, die nicht zum Projekt gehören, zum Beispiel eine eingefügte Saldenliste. Sie überstehen jedes Neuzeichnen. */
let entwurf = {};
const entwerfen = (feld) => (ereignis) => { entwurf[feld] = ereignis.target.value; };

/** Neu zeichnen, ohne dass das Eingabefeld Fokus und Markierung verliert. Knöpfe zählen nicht: Dort könnte jetzt etwas anderes stehen. */
function zeichnenMitFokus() {
  const name = (e) => e.getAttribute("aria-label") || e.closest("label")?.querySelector("span")?.textContent;
  const suchen = (gesucht) => [...app.querySelectorAll("main input, main select, main textarea")].filter((e) => name(e) === gesucht);
  const vorher = app.querySelector("main")?.contains(document.activeElement) && name(document.activeElement);
  const eindeutig = vorher && suchen(vorher).length === 1;
  const { selectionStart: von, selectionEnd: bis, value: wert } = document.activeElement;
  zeichnen();
  if (!eindeutig || suchen(vorher).length !== 1) return;
  const neu = suchen(vorher)[0];
  neu.focus({ preventScroll: true });
  // Ein mit Tab betretenes Feld ist ganz markiert; ohne Markierung hinge das Getippte hinter dem alten Wert.
  if (typeof von !== "number") return;
  if (neu.value !== wert || (von === 0 && bis === wert.length)) neu.select();
  else neu.setSelectionRange(von, bis);
}

function gehe(schritt) {
  z.schritt = ORT[schritt] || schritt;
  sichern()
    .then(async () => { if (z.schritt === "senden") Object.assign(z.basis, await ruf("einrichtung")); })
    .then(() => { zeichnen(); ueberschrift(); }, (f) => notiz(f.message, true));
  zeichnen();
  ueberschrift();
  scrollTo(0, 0);
}

function standZeichnen() {
  const seite = document.getElementById("seite");
  if (!seite) return;
  const r = z.rechnung;
  const zaehle = (schritt, art) => (r?.meldungen || []).filter((m) => m.art === art && (ORT[m.ort] || m.ort) === schritt).length;
  seite.replaceChildren(
    h("div", {}, h("div", { class: "firma" }, z.name),
      h("small", { class: "leise-text" }, z.gespeichert ? "Gespeichert" : "Wird gespeichert …")),
    h("ol", { class: "schritte" }, SCHRITTE.map(([id, text]) => {
      const f = zaehle(id, "fehler"), w = zaehle(id, "warnung");
      return h("li", {}, h("button", { type: "button", "aria-current": id === z.schritt ? "step" : null, onclick: () => gehe(id) },
        text, f ? h("span", { class: "zahl", title: `${f} Fehler` }, String(f)) : w ? h("span", { class: "zahl warnung", title: `${w} Warnungen` }, String(w)) : null));
    })),
    h("div", { class: "stand" },
      r ? [
        h("div", {}, h("span", {}, "Bilanzsumme"), h("b", {}, geld(r.bilanzsumme))),
        h("div", {}, h("span", {}, "Jahresergebnis"), h("b", { class: r.jahresergebnis < 0 ? "negativ" : "" }, geld(r.jahresergebnis))),
        h("div", {}, h("span", {}, "Taxonomie"), h("b", {}, r.version)),
      ] : h("span", { class: "leise-text" }, z.rechenfehler),
      h("button", { type: "button", class: "leise", onclick: async () => { await sichern(); if (!z.gespeichert) return; z.projekt = null; z.basis = await ruf("start"); startseite(); } }, "Alle E-Bilanzen")));
}

/** Nach dem Zeichnen ist der Fokus weg. Tastatur und Vorlesen sollen auf der neuen Seite weitergehen. */
const ueberschrift = () => app.querySelector("h1")?.focus({ preventScroll: true });
const kopf = (titel, text) => h("header", {}, h("h1", { tabIndex: -1 }, titel), text && h("p", { class: "leise-text" }, text));
const weiter = (schritt, text) => h("div", { class: "knoepfe" }, h("button", { type: "button", class: "haupt", onclick: () => gehe(schritt) }, text));

/** Nach Änderungen, die die zulässigen Positionen betreffen */
async function regelnGeaendert() {
  geaendert();
  if (z.projekt.abschluss.beginn.startsWith("0")) return; // Jahreszahl noch nicht fertig getippt
  try { await regelnLaden(); } catch (f) { notiz(f.message, true); }
}

// 1 ------------------------------------------------------------- Unternehmen

function unternehmen() {
  const u = z.projekt.unternehmen, a = z.projekt.abschluss;
  const form = z.regeln.form;
  const stnr = textfeld(u, "steuernummer", { inputMode: "numeric", placeholder: "13 Ziffern" });
  const bescheid = h("input", { type: "text", value: entwurf.bescheid ?? "", oninput: entwerfen("bescheid"), placeholder: "wie auf dem Steuerbescheid" });
  const land = h("select", { onchange: entwerfen("land") }, h("option", { value: "" }, "Bundesland des Finanzamts"), z.basis.laender.map((l) => h("option", {}, l)));
  land.value = entwurf.land ?? "";
  const datum = (k) => textfeld(a, k, { type: "date" }, regelnGeaendert);
  return [
    kopf("Unternehmen und Wirtschaftsjahr", "Diese Angaben stehen im Kopf der E-Bilanz."),
    h("section", { class: "block" },
      h("div", { class: "felder" },
        feld("Name des Unternehmens", textfeld(u, "name"), "b8", "Genau wie im Handelsregister oder auf dem Steuerbescheid."),
        feld("Rechtsform", auswahlfeld(u, "rechtsform", z.basis.rechtsformen, async () => { await regelnGeaendert(); zeichnenMitFokus(); }), "b4"),
        feld("Straße", textfeld(u, "strasse"), "b4"), feld("Hausnummer", textfeld(u, "hausnummer"), "b2"),
        feld("PLZ", textfeld(u, "plz"), "b2"), feld("Ort", textfeld(u, "ort"), "b4"),
        feld("Unternehmensgegenstand", textfeld(u, "gegenstand", { placeholder: "Zum Beispiel Einzelhandel mit Fahrrädern" }), "b8"),
        feld("Einkunftsart", auswahlfeld(u, "einkunftsart", Object.entries(z.basis.einkunftsarten), geaendert, ""), "b4"),
        feld("Telefon", textfeld(u, "telefon"), "b4", "Freiwillig, für Rückfragen."), feld("E-Mail", textfeld(u, "email", { type: "email" }), "b4", "Freiwillig."))),
    h("section", { class: "block" },
      h("h2", {}, "Steuernummer"),
      h("div", { class: "felder" },
        feld("Nummer vom Steuerbescheid", bescheid, "b4"), feld("Bundesland", land, "b4"),
        h("div", { class: "feld b4" }, h("span", {}, "\u00a0"), knopf("Umrechnen", async () => {
          const { steuernummer } = await ruf("steuernummer", { nummer: bescheid.value, land: land.value });
          if (u !== z.projekt.unternehmen) throw new Error(VERALTET);
          stnr.value = u.steuernummer = steuernummer; geaendert();
        })),
        feld("Steuernummer im ELSTER-Format", stnr, "b4"),
        form === "EU" && feld("Steuer-Identifikationsnummer des Inhabers", textfeld(u, "steuer_id", { inputMode: "numeric" }), "b4", "11 Ziffern."),
        feld("Wirtschafts-Identifikationsnummer", textfeld(u, "wirtschafts_id"), "b4", "Nur falls schon vergeben."))),
    h("section", { class: "block" },
      h("h2", {}, "Wirtschaftsjahr"),
      h("div", { class: "felder" },
        feld("Beginn", datum("beginn"), "b3"), feld("Ende", datum("ende"), "b3"),
        feld("Vorjahr: Beginn", datum("vorjahr_beginn"), "b3", "Leer lassen, wenn es zwölf Monate dauerte."), feld("Vorjahr: Ende", datum("vorjahr_ende"), "b3"),
        feld("Aufbau der GuV", auswahlfeld(a, "verfahren", [["GKV", "Gesamtkostenverfahren (üblich)"], ["UKV", "Umsatzkostenverfahren"]], regelnGeaendert, ""), "b4"),
        feld("Stand", auswahlfeld(a, "stand", [["E", "Erstmalige Übermittlung"], ["B", "Berichtigt"], ["G", "Geändert"], ["BG", "Berichtigt und geändert"]], geaendert, ""), "b4"),
        z.regeln.version === "6.9" && feld("Kein Kontennachweis möglich, weil", textfeld(a, "kontennachweis_grund"), "b12", "Nur ausfüllen, wenn es in Bilanz oder GuV gar kein Konto gibt."))),
    weiter("konten", "Weiter zu den Konten"),
  ];
}

// 2 ------------------------------------------------------------------ Konten

function konten() {
  const p = z.projekt;
  if (!z.regeln.form) return [kopf("Konten"), h("p", {}, "Bitte zuerst die Rechtsform auswählen."), weiter("unternehmen", "Zum Unternehmen")];
  const datei = h("input", { type: "file", accept: ".csv,.txt,.tsv,.xlsx", hidden: true });
  const text = h("textarea", { placeholder: "Konto\tBezeichnung\tSaldo\n1200\tBank\t41.499,50\n8400\tErlöse 19 %\t-120.000,00", "aria-label": "Saldenliste einfügen", oninput: entwerfen("liste") });
  text.value = entwurf.liste ?? "";
  /** Konten vom Server ausrechnen lassen und übernehmen. Der Dateidialog kann lange offen stehen, deshalb zählt das Projekt von jetzt. */
  const uebernehmen = async (weg, daten = {}) => {
    const jetzt = z.projekt;
    const r = await ruf(weg, { projekt: jetzt, rahmen: z.rahmen, laenge: Number(z.laenge), ...daten });
    if (jetzt !== z.projekt) throw new Error(VERALTET);
    jetzt.konten = r.konten;
    if (!(await festhalten(jetzt))) return false;
    notiz(r.hinweise.join(" "));
    return true;
  };
  datei.addEventListener("change", async () => {
    try {
      const bytes = new Uint8Array(await datei.files[0].arrayBuffer());
      let roh = "";
      for (let i = 0; i < bytes.length; i += 8192) roh += String.fromCharCode(...bytes.subarray(i, i + 8192));
      await uebernehmen("konten/einlesen", { datei: btoa(roh) });
    } catch (f) { notiz(f.message, true); }
    datei.value = "";
  });
  const offen = p.konten.filter((k) => k.saldo && !k.position).length;
  const vorschlaege = p.konten.filter((k) => k.vorschlag).length;
  const sichtbar = p.konten.filter((k) => z.filter === "alle" || (z.filter === "offen" ? k.saldo && !k.position : k.vorschlag));
  return [
    kopf("Konten zuordnen", "Jedes Konto mit Saldo gehört auf eine Position der amtlichen Bilanz oder GuV. Gebraucht wird die Saldenliste nach allen Abschlussbuchungen, aber vor dem Übertrag des Jahresergebnisses."),
    h("section", { class: "block" },
      h("h2", {}, "Summen- und Saldenliste einlesen"),
      h("div", { class: "felder" },
        feld("Kontenrahmen", auswahlfeld(z, "rahmen", [["auto", "Automatisch erkennen"], ["SKR03", "SKR03"], ["SKR04", "SKR04"], ["", "Anderer (ohne Vorschläge)"]], () => {}, ""), "b4"),
        feld("Stellen der Sachkonten", auswahlfeld(z, "laenge", [4, 5, 6, 7, 8].map((n) => [n, String(n)]), () => {}, ""), "b4", "Längere Nummern gelten als Kunden- und Lieferantenkonten.")),
      h("div", { class: "knoepfe" },
        h("button", { type: "button", class: p.konten.length ? "" : "haupt", onclick: () => datei.click() }, "CSV- oder Excel-Datei wählen"), datei,
        h("span", { class: "leise-text" }, "Spalten: Konto, Bezeichnung, Saldo. Haben-Salden mit Minus, H oder eigener Spalte.")),
      h("details", { open: Boolean(entwurf.liste) }, h("summary", {}, "Stattdessen aus Excel einfügen"), h("div", { class: "block" }, text, knopf("Einfügen und zuordnen", async () => {
        if (await uebernehmen("konten/einlesen", { text: text.value })) { entwurf.liste = ""; zeichnen(); }
      })))),
    h("section", { class: "block" },
      h("div", { class: "kopfzeile" },
        h("div", { class: "knoepfe", role: "group", "aria-label": "Anzeigen" },
          [["alle", `Alle (${p.konten.length})`], ["offen", `Offen (${offen})`], ["vorschlag", `Vorschläge (${vorschlaege})`]].map(([w, t]) =>
            h("button", { type: "button", class: z.filter === w ? "haupt" : "", "aria-pressed": String(z.filter === w), onclick: () => { z.filter = w; zeichnen(); } }, t))),
        h("div", { class: "knoepfe" },
          offen > 0 && z.rahmen && knopf("Offene vorschlagen", () => uebernehmen("konten/vorschlagen")),
          vorschlaege > 0 && knopf(`${vorschlaege} Vorschläge bestätigen`, async () => {
            for (const k of p.konten) k.vorschlag = false;
            if (await festhalten(p)) notiz("Alle Vorschläge sind bestätigt.");
          }),
          knopf("Konto hinzufügen", async () => {
            p.konten.push({ nummer: "", name: "", saldo: 0, position: "", gesellschafter: "", kapitalart: "", bewegung: "", vorschlag: false });
            z.filter = "alle"; zeichnen();
            document.querySelector("#kontenliste tr:last-child input")?.focus();
          }))),
      p.konten.length
        ? h("div", { class: "rollen" }, h("table", { class: "konten" },
            h("thead", {}, h("tr", {}, h("th", {}, "Konto"), h("th", {}, "Bezeichnung"), h("th", { class: "rechts" }, "Saldo (Haben −)"), h("th", {}, "Position in der E-Bilanz"), h("th", {}))),
            h("tbody", { id: "kontenliste" }, sichtbar.map(kontozeile))))
        : h("p", { class: "leise-text" }, "Noch keine Konten. Lesen Sie die Saldenliste ein oder fügen Sie Konten einzeln hinzu.")),
    weiter("kapital", "Weiter zu Kapital und Gewinn"),
  ];
}

function kontozeile(k) {
  const zeile = h("tr", {});
  const fuellen = () => {
    const pos = z.regeln.nach[k.position];
    const kapital = k.position === "kapitalkonto";
    const ges = z.projekt.gesellschafter.find((g) => g.nummer === k.gesellschafter);
    const haftung = z.basis.gruppen.find((g) => g.wert === ges?.gruppe)?.haftung || "teil";
    const setzen = () => { k.vorschlag = k.automatisch = false; geaendert(); fuellen(); };
    zeile.replaceChildren(
      h("td", {}, textfeld(k, "nummer", { size: 6, "aria-label": "Kontonummer" })),
      h("td", {}, textfeld(k, "name", { size: 26, "aria-label": "Bezeichnung" })),
      h("td", {}, geldfeld(k.saldo, (v) => { k.saldo = v; geaendert(); }, { size: 13, "aria-label": "Saldo" })),
      h("td", {},
        h("button", {
          type: "button", class: "pos" + (!k.position && k.saldo ? " offen" : k.vorschlag ? " vorschlag" : ""),
          onclick: () => positionWaehlen(k, setzen),
        }, kapital ? "Kapitalkonto eines Gesellschafters" : pos ? pos.kurz : k.position ? "Position gibt es hier nicht" : "Position wählen",
        pos && h("small", {}, [pos.bereich, pos.pfad].filter(Boolean).join(" › "), k.vorschlag ? " · Vorschlag" : "")),
        k.notiz && h("small", { class: "leise-text" }, k.notiz),
        kapital && h("div", { class: "kapitalwahl" },
          auswahlfeld(k, "gesellschafter", z.projekt.gesellschafter.map((g) => [g.nummer, `${g.vorname} ${g.name}`.trim() || `Nr. ${g.nummer}`]), setzen, "Gesellschafter", { "aria-label": "Gesellschafter" }),
          auswahlfeld(k, "kapitalart", Object.entries(z.basis.kapitalarten[haftung]), setzen, "Kontoart", { "aria-label": "Kontoart" }),
          auswahlfeld(k, "bewegung", Object.entries(z.basis.bewegungen), setzen, "Bewegung", { "aria-label": "Bewegung" }))),
      h("td", {}, h("button", { type: "button", class: "leise", "aria-label": `Konto ${k.nummer} entfernen`, onclick: () => {
        z.projekt.konten = z.projekt.konten.filter((x) => x !== k); zeile.remove(); geaendert();
      } }, "Entfernen")));
  };
  fuellen();
  return zeile;
}

function positionWaehlen(k, danach) {
  const eintraege = z.regeln.positionen.map((p) => ({ ...p, gruppe: p.bereich }));
  if (z.regeln.form === "PG") eintraege.unshift({ name: "kapitalkonto", kurz: "Kapitalkonto eines Gesellschafters", pfad: "Anfangsbestand, Einlagen, Entnahmen", gruppe: "Gesellschafter" });
  const projekt = z.projekt;
  waehlen(eintraege, async (p) => {
    try {
      if (projekt !== z.projekt) throw new Error(VERALTET);
      k.position = p.name;
      await danach();
    } catch (f) { notiz(f.message, true); }
  });
}

// Suchdialog für Positionen -----------------------------------------------

function waehlen(eintraege, fertig) {
  const dialog = document.getElementById("auswahl"), suche = document.getElementById("suchfeld"), liste = document.getElementById("treffer");
  // Rang 0: Name passt, 1: übliche Wörter, 2: auch über- oder untergeordnete Position, 3: nur die amtliche Erläuterung
  const texte = eintraege.map((p) => {
    const name = p.kurz.toLowerCase(), pfad = `${name} ${p.gruppe} ${p.pfad} ${p.name}`.toLowerCase();
    return [name, name, pfad, `${pfad} ${(p.doku || "").toLowerCase()}`];
  });
  // Übliche Wörter zählen nur vom Wortanfang an, sonst fände „Skonto“ auch „Verrechnungskonto“.
  const ueblich = (p, w) => ` ${p.worte || ""}`.includes(` ${w}`);
  let treffer = [], aktiv = 0;
  const nimm = (p) => { dialog.close(); fertig(p); };
  const markieren = () => {
    liste.querySelectorAll("[role=option]").forEach((e, i) => {
      e.setAttribute("aria-selected", String(i === aktiv));
      if (i === aktiv) { e.scrollIntoView({ block: "nearest" }); suche.setAttribute("aria-activedescendant", e.id); }
    });
  };
  const filtern = () => {
    const worte = suche.value.toLowerCase().split(/\s+/).filter(Boolean);
    const rang = eintraege.map((p, i) => texte[i].findIndex((t, stufe) => worte.every((w) => t.includes(w) || (stufe > 0 && ueblich(p, w)))));
    const vorn = (p) => worte.some((w) => ueblich(p, w));
    treffer = eintraege.map((p, i) => [p, rang[i]]).filter(([, r]) => r >= 0)
      .sort((a, b) => a[1] - b[1] || vorn(b[0]) - vorn(a[0])).map(([p]) => p);
    aktiv = 0;
    let gruppe = null;
    liste.replaceChildren(...treffer.flatMap((p, i) => {
      const ueberschrift = !worte.length && p.gruppe !== gruppe ? [h("h3", {}, (gruppe = p.gruppe))] : [];
      return [...ueberschrift, h("div", { role: "option", id: "treffer-" + i, title: p.doku || "", onclick: () => nimm(p) }, p.kurz, h("small", {}, [worte.length && p.gruppe, p.pfad].filter(Boolean).join(" › ")))];
    }));
    if (!treffer.length) liste.replaceChildren(h("p", { class: "laden" }, "Nichts gefunden. Versuchen Sie einen allgemeineren Begriff."));
    markieren();
  };
  suche.value = "";
  suche.oninput = filtern;
  suche.onkeydown = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      aktiv = Math.max(0, Math.min(treffer.length - 1, aktiv + (e.key === "ArrowDown" ? 1 : -1)));
      markieren();
    } else if (e.key === "Enter" && treffer[aktiv]) { e.preventDefault(); nimm(treffer[aktiv]); }
  };
  document.getElementById("auswahl-zu").onclick = () => dialog.close();
  filtern();
  dialog.showModal();
  suche.focus();
}

// 3 ------------------------------------------------------ Kapital und Gewinn

function kapital() {
  const p = z.projekt, a = p.abschluss, form = z.regeln.form;
  if (!form) return [kopf("Kapital und Gewinn"), h("p", {}, "Bitte zuerst die Rechtsform auswählen."), weiter("unternehmen", "Zum Unternehmen")];
  const g = (k, mehr) => geldfeld(a[k], (v) => { a[k] = v; geaendert(); }, mehr);
  const teile = [
    kopf("Kapital und Gewinn", "Hier zeigt sich, ob die Veränderung des Betriebsvermögens zum Gewinn passt."),
    h("section", { class: "block" },
      h("h2", {}, "Vergleich mit dem Vorjahr"),
      h("div", { class: "felder" },
        feld("Betriebsvermögen am Ende des Vorjahres", g("betriebsvermoegen_vorjahr", { leerErlaubt: true }), "b4", "Eigenkapital laut Vorjahresbilanz, negatives mit Minus. Im Gründungsjahr 0,00."),
        form !== "EU" && [
          feld(form === "PG" ? "Entnahmen aus der gemeinsamen Rücklage" : "Ausschüttungen im Jahr", g("ausschuettungen"), "b4"),
          feld(form === "PG" ? "Einzahlungen in die gemeinsame Rücklage" : "Einlagen und Kapitalzuführungen im Jahr", g("einlagen"), "b4"),
          feld("Kapitalanpassung", g("kapitalanpassung"), "b4", "Nur nach Betriebsprüfung oder Berichtigung."),
        ]),
      form !== "KSt" && h("p", { class: "leise-text" }, form === "PG" ? "Alle anderen Einlagen und Entnahmen kommen aus den Kapitalkonten." : "Einlagen und Entnahmen kommen aus den Privatkonten.")),
  ];
  if (form !== "EU") teile.push(gesellschafterblock(form));
  if (form !== "KSt") teile.push(korrekturblock());
  teile.push(weiter("anlagen", "Weiter zum Anlagevermögen"));
  return teile;
}

function gesellschafterblock(form) {
  const p = z.projekt, pg = form === "PG";
  const neuzeichnen = () => { geaendert(); zeichnen(); };
  return h("section", { class: "block" },
    h("div", { class: "kopfzeile" },
      h("h2", {}, pg ? "Gesellschafter und Ergebnisanteile" : "Gesellschafter"),
      h("div", { class: "knoepfe" },
        pg && p.gesellschafter.length > 0 && knopf("Ergebnis nach Anteilen verteilen", async () => { await sichern(); verteilen(); neuzeichnen(); }),
        h("button", { type: "button", onclick: () => {
          const nr = Math.max(0, ...p.gesellschafter.map((x) => Number(x.nummer) || 0)) + 1;
          p.gesellschafter.push({ nummer: String(nr), name: "", vorname: "", steuernummer: "", steuer_id: "", wirtschafts_id: "", rechtsform: "NPP", gruppe: pg ? "" : "limPartner", anteil_zaehler: "", anteil_nenner: "", ergebnisanteil: null, ergebnis_konto: "VK", sonderbilanz: false, ergaenzungsbilanz: false });
          neuzeichnen();
        } }, "Gesellschafter hinzufügen"))),
    !p.gesellschafter.length && h("p", { class: "leise-text" }, pg ? "Bitte alle Gesellschafter eintragen." : "Die Angabe ist freiwillig. Ohne Eintrag werden die Felder leer gesendet."),
    p.gesellschafter.map((g) => {
      const haken = (k, text) => h("label", { class: "haken" }, h("input", { type: "checkbox", checked: g[k], onchange: (e) => { g[k] = e.target.checked; geaendert(); } }), text);
      return h("div", { class: "block" },
        h("div", { class: "kopfzeile" }, h("h3", {}, `Nr. ${g.nummer}`), h("button", { type: "button", class: "leise", onclick: () => { p.gesellschafter = p.gesellschafter.filter((x) => x !== g); neuzeichnen(); } }, "Entfernen")),
        h("div", { class: "felder" },
          feld("Laufende Nummer", textfeld(g, "nummer"), "b2", "Jedes Jahr gleich."), feld("Vorname", textfeld(g, "vorname"), "b4", "Bei Firmen leer."), feld("Name", textfeld(g, "name"), "b6"),
          feld("Art", auswahlfeld(g, "rechtsform", [["NPP", "Person, Anteil im Privatvermögen"], ["NPB", "Person, Anteil im Betriebsvermögen"], ["PG", "Personengesellschaft"], ["KOER", "Körperschaft (z. B. GmbH)"]], geaendert, ""), "b4"),
          pg && feld("Stellung", auswahlfeld(g, "gruppe", z.basis.gruppen.map((x) => [x.wert, x.name]), () => { geaendert(); zeichnenMitFokus(); }, "Bitte wählen", { "aria-label": `Stellung von Nr. ${g.nummer}` }), "b8"),
          feld("Steuer-Identifikationsnummer", textfeld(g, "steuer_id", { inputMode: "numeric" }), "b4"), feld("Steuernummer (13 Ziffern)", textfeld(g, "steuernummer", { inputMode: "numeric" }), "b4"), feld("Wirtschafts-ID", textfeld(g, "wirtschafts_id"), "b4"),
          feld("Anteil: Zähler", textfeld(g, "anteil_zaehler", { inputMode: "numeric" }), "b3"), feld("Anteil: Nenner", textfeld(g, "anteil_nenner", { inputMode: "numeric" }), "b3"),
          pg && feld("Anteil am Jahresergebnis", geldfeld(g.ergebnisanteil, (v) => { g.ergebnisanteil = v; geaendert(); }, { leerErlaubt: true }), "b3", "Laut Gesellschaftsvertrag."),
          pg && feld("Gutschrift auf", auswahlfeld(g, "ergebnis_konto", Object.entries(z.basis.kapitalarten[z.basis.gruppen.find((x) => x.wert === g.gruppe)?.haftung || "teil"]), geaendert, ""), "b3")),
        pg && h("div", { class: "knoepfe" }, haken("sonderbilanz", "Eine Sonderbilanz ist nötig"), haken("ergaenzungsbilanz", "Eine Ergänzungsbilanz ist nötig")));
    }));
}

/** Ergebnis nach Bruchteilen; der Rundungsrest geht an den größten Anteil. */
function verteilen() {
  const alle = z.projekt.gesellschafter, gesamt = z.rechnung?.jahresergebnis;
  if (gesamt === undefined) throw new Error("Das Jahresergebnis steht noch nicht fest.");
  const anteile = alle.map((g) => (Number(g.anteil_zaehler) || 0) / (Number(g.anteil_nenner) || 1));
  const summe = anteile.reduce((x, y) => x + y, 0);
  if (Math.abs(summe - 1) > 1e-9) throw new Error("Die Anteile ergeben zusammen nicht ein Ganzes.");
  const cent = anteile.map((t) => Math.round(gesamt * t));
  cent[anteile.indexOf(Math.max(...anteile))] += gesamt - cent.reduce((x, y) => x + y, 0);
  alle.forEach((g, i) => (g.ergebnisanteil = cent[i]));
}

function korrekturblock() {
  const gm = z.projekt.gewinnermittlung;
  return h("section", { class: "block" },
    h("div", { class: "kopfzeile" }, h("h2", {}, "Steuerliche Korrekturen"),
      h("button", { type: "button", onclick: () => waehlen(
        z.regeln.korrekturen.map((k) => ({ ...k, gruppe: k.abzug ? "Verringert den Gewinn" : "Erhöht den Gewinn" })).sort((x, y) => Number(x.abzug) - Number(y.abzug)),
        (k) => { gm[k.name] ??= 0; geaendert(); zeichnen(); }) }, "Korrektur hinzufügen")),
    h("p", { class: "leise-text" }, "Zum Beispiel nicht abziehbare Betriebsausgaben, Gewerbesteuer oder der Investitionsabzugsbetrag. Beträge ohne Minus eingeben, nur Erstattungen mit Minus."),
    Object.keys(gm).length > 0 && h("div", { class: "rollen" }, h("table", {}, h("tbody", {}, Object.keys(gm).map((name) => {
      const k = z.regeln.nach[name];
      return h("tr", {}, h("td", {}, k?.kurz || name, h("div", { class: "leise-text" }, k ? (k.abzug ? "Verringert den Gewinn" : "Erhöht den Gewinn") : "Gibt es hier nicht")),
        h("td", {}, geldfeld(gm[name], (v) => { gm[name] = v; geaendert(); }, { "aria-label": k?.kurz || name })),
        h("td", {}, h("button", { type: "button", class: "leise", onclick: () => { delete gm[name]; geaendert(); zeichnen(); } }, "Entfernen")));
    })))));
}

// 4 ---------------------------------------------------------------- Anlagen

const ANLAGE_FELDER = [
  ["ahk_beginn", "Anschaffungskosten am Jahresanfang"], ["zugang", "Zugänge"], ["abgang", "Abgänge"], ["umbuchung", "Umbuchungen"],
  ["afa_beginn", "Abschreibungen bis Jahresanfang"], ["afa_planmaessig", "Planmäßige Abschreibung"], ["afa_sonder", "Sonderabschreibung"], ["afa_ausserplanmaessig", "Außerplanmäßige Abschreibung"],
  ["afa_abgang", "Abschreibungen auf Abgänge"], ["afa_umbuchung", "Umbuchung Abschreibungen"], ["afa_7g", "Kürzung nach § 7g Abs. 2"], ["afa_6b", "Abzug nach § 6b"], ["zuschreibung", "Zuschreibungen"],
];
const buchwert = (a) => a.ahk_beginn + a.zugang - a.abgang + a.umbuchung - a.afa_beginn - a.afa_planmaessig - a.afa_sonder - a.afa_ausserplanmaessig - a.afa_7g - a.afa_6b + a.afa_abgang - a.afa_umbuchung + a.zuschreibung;

function anlagen() {
  const p = z.projekt;
  const fix = z.regeln.positionen.filter((x) => x.name.startsWith("bs.ass.fixAss."));
  const leer = (position) => ({ position, ...Object.fromEntries(ANLAGE_FELDER.map(([k]) => [k, 0])) });
  const inBilanz = (name) => p.konten.filter((k) => k.position === name).reduce((s, k) => s + k.saldo, 0);
  const fehlend = fix.filter((x) => inBilanz(x.name) && !p.anlagen.some((a) => a.position === x.name));
  return [
    kopf("Anlagevermögen", "Der Anlagenspiegel zeigt je Position, wie sich der Buchwert entwickelt hat. Die Zahlen stehen im Anlagenverzeichnis."),
    h("div", { class: "knoepfe" },
      fehlend.length > 0 && h("button", { type: "button", class: "haupt", onclick: () => { p.anlagen.push(...fehlend.map((x) => leer(x.name))); geaendert(); zeichnen(); } }, `${fehlend.length} Positionen aus der Bilanz übernehmen`),
      h("button", { type: "button", onclick: () => waehlen(fix.map((x) => ({ ...x, gruppe: "Anlagevermögen" })), (x) => { if (!p.anlagen.some((a) => a.position === x.name)) p.anlagen.push(leer(x.name)); geaendert(); zeichnen(); }) }, "Position hinzufügen")),
    !p.anlagen.length && h("p", { class: "leise-text" }, fehlend.length ? "Zu Ihrem Anlagevermögen fehlt noch der Anlagenspiegel." : "Ohne Anlagevermögen ist hier nichts zu tun."),
    p.anlagen.map((a) => {
      const stand = h("p", {});
      const zeigen = () => {
        const b = buchwert(a), s = inBilanz(a.position);
        stand.className = b === s ? "gut" : "negativ";
        stand.textContent = b === s ? `Buchwert ${geld(b)} €, stimmt mit der Bilanz überein.` : `Buchwert ${geld(b)} €, in der Bilanz stehen ${geld(s)} €.`;
      };
      zeigen();
      const x = z.regeln.nach[a.position];
      return h("section", { class: "block" },
        h("div", { class: "kopfzeile" }, h("h2", {}, x?.kurz || "Position gibt es hier nicht"), h("button", { type: "button", class: "leise", onclick: () => { p.anlagen = p.anlagen.filter((y) => y !== a); geaendert(); zeichnen(); } }, "Entfernen")),
        h("div", { class: "felder" }, ANLAGE_FELDER.map(([k, t]) => feld(t, geldfeld(a[k], (v) => { a[k] = v; zeigen(); geaendert(); }), "b3"))), stand);
    }),
    weiter("pruefen", "Weiter zur Übersicht"),
  ];
}

// 5 ---------------------------------------------------------------- Prüfen

const ARTNAME = { fehler: "Fehler", warnung: "Warnung", hinweis: "Hinweis" };

function meldungsliste(liste) {
  const rang = { fehler: 0, warnung: 1, hinweis: 2 };
  return h("ul", { class: "meldungen" }, [...liste].sort((a, b) => rang[a.art] - rang[b.art]).map((m) =>
    h("li", { class: m.art }, h("div", {}, h("b", {}, ARTNAME[m.art] || m.art), " ", m.text, m.feld && h("div", { class: "leise-text" }, h("code", {}, m.feld))),
      m.ort && h("button", { type: "button", class: "leise", onclick: () => gehe(m.ort) }, "Ansehen"))));
}

function rechnungstabelle(titel, zeilen) {
  const betrag = (x) => h("td", { class: "rechts" + (x.betrag < 0 ? " negativ" : "") }, geld(x.betrag));
  return h("section", { class: "block" }, h("h2", {}, titel), h("div", { class: "rollen" }, h("table", { class: "rechnung" }, h("tbody", {}, zeilen.map((x) => [
    h("tr", { class: "t" + Math.min(9, x.tiefe) }, h("td", { title: x.name }, x.kurz), betrag(x)),
    z.mitKonten && x.konten.map((k) => h("tr", { class: "konto t" + Math.min(9, x.tiefe + 1) }, h("td", {}, `${k.nummer} ${k.name}`), betrag(k))),
  ])))));
}

const tag = (iso) => iso.split("-").reverse().join(".");

function kennzahl(name, wert, zusatz = "", art = "") {
  return h("div", {}, h("dt", {}, name), h("dd", {}, wert), zusatz && h("small", { class: art }, zusatz));
}

/** Vergleich mit der Bilanz, die der Nutzer aus seiner Buchhaltung mitgebracht hat */
function vergleich(soll, ist, quelle) {
  if (soll === null) return ["Kein Vergleichswert aus der Buchhaltung", "leise-text"];
  if (soll === ist) return [`Stimmt mit ${quelle || "der Buchhaltung"} überein`, "stimmt"];
  return [`Laut ${quelle || "Buchhaltung"}: ${geld(soll)}`, "negativ"];
}

/** Eine Zuordnung, die noch kein Mensch bestätigt hat */
function pruefzeile(k, i) {
  const pos = z.regeln.nach[k.position], p = z.projekt;
  const fertig = async () => {
    k.vorschlag = false;
    await festhalten(p);
    const rest = app.querySelectorAll(".zuordnungen td:last-child button");
    // Nie von selbst auf den Freigabeknopf: Wer mit Enter weitermacht, gäbe sonst ungesehen frei.
    (rest[i] ?? rest[rest.length - 1] ?? app.querySelector("h1"))?.focus({ preventScroll: true });
  };
  return h("tr", {},
    h("td", {}, h("strong", {}, k.nummer), " ", k.name),
    h("td", { class: "rechts" + (k.saldo < 0 ? " negativ" : "") }, geld(k.saldo)),
    h("td", {},
      h("button", { type: "button", class: "pos", onclick: () => positionWaehlen(k, fertig) },
        k.position === "kapitalkonto" ? "Kapitalkonto eines Gesellschafters" : pos?.kurz || "Position gibt es hier nicht",
        pos && h("small", {}, [pos.bereich, pos.pfad].filter(Boolean).join(" › "))),
      k.notiz && h("small", { class: "leise-text" }, k.notiz)),
    h("td", {}, knopf("Stimmt", fertig, "leise", { "aria-label": `Zuordnung von Konto ${k.nummer} stimmt` })));
}

function gesellschafterzeile(g) {
  const pg = z.regeln.form === "PG";
  const angaben = [
    pg && (z.basis.gruppen.find((x) => x.wert === g.gruppe)?.name || "Stellung fehlt"),
    pg && ({ NPP: "Privatvermögen", NPB: "Betriebsvermögen", PG: "Personengesellschaft", KOER: "Körperschaft" }[g.rechtsform]),
    g.anteil_zaehler && `Anteil ${g.anteil_zaehler}/${g.anteil_nenner}`,
    g.steuer_id && `Steuer-ID ${g.steuer_id}`, g.steuernummer && `Steuernummer ${g.steuernummer}`, g.wirtschafts_id && `Wirtschafts-ID ${g.wirtschafts_id}`,
    g.sonderbilanz && "Sonderbilanz nötig", g.ergaenzungsbilanz && "Ergänzungsbilanz nötig",
  ];
  return h("tr", {}, h("td", {}, `${g.vorname} ${g.name}`.trim() || `Nr. ${g.nummer}`),
    h("td", { class: "leise-text" }, angaben.filter(Boolean).join(" · ")),
    h("td", { class: "rechts" }, pg && g.ergebnisanteil !== null && `Ergebnis ${geld(g.ergebnisanteil)}`));
}

function pruefen() {
  const r = z.rechnung, p = z.projekt, u = p.unternehmen, a = p.abschluss;
  if (!r) return [kopf("Übersicht"), h("p", {}, z.rechenfehler || "Wird gerechnet …")];
  const geholt = z.geholt;
  const fehler = r.meldungen.filter((m) => m.art === "fehler").length;
  const notizen = p.notizen.filter((n) => !n.geklaert);
  // Begründete Zuordnungen zuerst: Dort musste die KI abwägen.
  const vorschlaege = p.konten.filter((k) => k.vorschlag && k.saldo).sort((x, y) => Boolean(y.notiz) - Boolean(x.notiz));
  const form = z.basis.rechtsformen.find(([w]) => w === u.rechtsform)?.[1] || "fehlt";
  const angaben = [
    ["Unternehmen", u.name], ["Rechtsform", form], ["Steuernummer", u.steuernummer], ["Gegenstand", u.gegenstand],
    ...(z.regeln.form === "EU" ? [["Steuer-ID des Inhabers", u.steuer_id]] : []),
    ["Anschrift", `${u.strasse} ${u.hausnummer}, ${u.plz} ${u.ort}`],
    ["Betriebsvermögen am Ende des Vorjahres", a.betriebsvermoegen_vorjahr === null ? "fehlt" : geld(a.betriebsvermoegen_vorjahr)],
    ["Einkunftsart", z.basis.einkunftsarten[u.einkunftsart]],
    ["Vorjahr", a.betriebsvermoegen_vorjahr === 0 && !a.vorjahr_beginn ? "keins (Gründung)" : (a.vorjahr_beginn ? [a.vorjahr_beginn, a.vorjahr_ende] : z.regeln.vorjahr || []).map(tag).join(" bis ")],
    ["Art der Übermittlung", { E: "erstmalig", B: "berichtigt", G: "geändert", BG: "berichtigt und geändert" }[a.stand]],
  ];
  const freigeben = knopf("Geprüft, ich gebe frei", async () => {
    await sichern();
    if (geholt !== z.geholt) throw new Error(VERALTET);
    const antwort = await ruf("projekt/freigeben", { name: z.name, projekt: z.projekt, stand: z.stand });
    Object.assign(z, { projekt: antwort.projekt, abgelegt: structuredClone(antwort.projekt), stand: antwort.stand, neues: [] });
    await rechnen();
    zeichnen();
    notiz("Freigegeben.");
  }, "haupt", { disabled: fehler > 0 });
  return [
    kopf(u.name || "Übersicht", `Wirtschaftsjahr ${tag(a.beginn)} bis ${tag(a.ende)}. Bitte alles einmal mit Ihren Unterlagen vergleichen.`),
    h("section", { class: "block" },
      h("dl", { class: "kennzahlen" },
        kennzahl("Bilanzsumme", geld(r.bilanzsumme), ...vergleich(p.kontrolle.bilanzsumme, r.bilanzsumme, p.kontrolle.quelle)),
        kennzahl("Jahresergebnis", geld(r.jahresergebnis), ...vergleich(p.kontrolle.jahresergebnis, r.jahresergebnis, p.kontrolle.quelle)),
        r.gewinn.length > 0 && kennzahl("Steuerlicher Gewinn", geld(r.gewinn[0].betrag))),
      fehler ? h("h2", { class: "negativ" }, fehler === 1 ? "Ein Fehler ist noch offen" : `${fehler} Fehler sind noch offen`)
        : h("p", { class: "gut" }, "Bilanz, GuV und Betriebsvermögensvergleich passen zusammen."),
      r.meldungen.length > 0 && meldungsliste(r.meldungen)),
    z.neues.length > 0 && h("section", { class: "block" },
      h("h2", {}, "Von der KI geändert"),
      h("p", {}, `Seit Sie dieses Projekt geöffnet haben: ${z.neues.map((k) => TEILE[k]).join(", ")}. Bitte dort noch einmal vergleichen.`),
      knopf("Gesehen", () => { z.neues = []; zeichnen(); }, "leise")),
    notizen.length > 0 && h("section", { class: "block" },
      h("h2", {}, "Annahmen und Eingriffe"),
      h("ul", { class: "meldungen annahmen" }, notizen.map((n, i) => h("li", { class: "warnung" }, h("div", {}, n.text),
        h("div", { class: "knoepfe" }, n.ort && h("button", { type: "button", class: "leise", onclick: () => gehe(n.ort) }, "Ansehen"),
          knopf("Stimmt", async () => {
            n.geklaert = true;
            await festhalten(p);
            const rest = app.querySelectorAll(".annahmen .knoepfe button:last-child");
            (rest[i] ?? rest[rest.length - 1] ?? app.querySelector("h1"))?.focus({ preventScroll: true });
          }, "leise", { "aria-label": `Stimmt: ${n.text}` })))))),
    vorschlaege.length > 0 && h("section", { class: "block" },
      h("h2", {}, vorschlaege.length === 1 ? "Eine Zuordnung ansehen" : `${vorschlaege.length} Zuordnungen ansehen`),
      h("p", { class: "leise-text" }, "Diese Konten hat das Programm oder die KI zugeordnet. Zum Ändern auf die Position klicken."),
      h("div", { class: "rollen" }, h("table", { class: "zuordnungen" }, h("tbody", {}, vorschlaege.map(pruefzeile))))),
    h("section", { class: "block" }, h("h2", {}, "Angaben im Kopf"),
      h("div", { class: "rollen" }, h("table", {}, h("tbody", {}, angaben.map(([n, w]) => h("tr", {}, h("td", { class: "leise-text" }, n), h("td", {}, w || "fehlt"))))))),
    p.gesellschafter.length > 0 && h("section", { class: "block" }, h("h2", {}, "Gesellschafter"),
      h("div", { class: "rollen" }, h("table", {}, h("tbody", {}, p.gesellschafter.map(gesellschafterzeile))))),
    p.anlagen.length > 0 && h("section", { class: "block" }, h("h2", {}, "Anlagenspiegel"),
      h("div", { class: "rollen" }, h("table", {}, h("tbody", {}, p.anlagen.map((x) => h("tr", {}, h("td", {}, z.regeln.nach[x.position]?.kurz || x.position),
        h("td", { class: "leise-text" }, ANLAGE_FELDER.filter(([k]) => x[k]).map(([k, t]) => `${t} ${geld(x[k])}`).join(" · ")),
        h("td", { class: "rechts" }, geld(buchwert(x))))))))),
    h("label", { class: "haken" }, h("input", { type: "checkbox", checked: z.mitKonten, onchange: (e) => { z.mitKonten = e.target.checked; const y = scrollY; zeichnen(); scrollTo(0, y); } }), "Einzelne Konten in den Aufstellungen zeigen"),
    h("div", { class: "zweispaltig" }, rechnungstabelle("Aktiva", r.aktiva), rechnungstabelle("Passiva", r.passiva)),
    rechnungstabelle("Gewinn- und Verlustrechnung", r.guv),
    h("div", { class: "zweispaltig" }, rechnungstabelle("Betriebsvermögensvergleich", r.bvv), r.gewinn.length > 0 && rechnungstabelle("Steuerlicher Gewinn", r.gewinn)),
    r.feststellung.length > 2 && rechnungstabelle("Steuerlicher Gewinn im Feststellungsverfahren", r.feststellung),
    h("section", { class: "block" },
      h("h2", {}, r.freigegeben ? "Freigegeben" : "Freigabe"),
      h("p", {}, r.freigegeben ? "Sie haben diese Fassung geprüft. Jede Änderung hebt die Freigabe wieder auf."
        : "Mit der Freigabe bestätigen Sie alle Zuordnungen und Annahmen. Gesendet wird dabei noch nichts."),
      h("div", { class: "knoepfe" }, r.freigegeben ? h("button", { type: "button", class: "haupt", onclick: () => gehe("senden") }, "Weiter zum Senden") : freigeben,
        !fehler && knopf("XBRL-Datei speichern", async () => {
          const { xml, name } = await ruf("xbrl", { projekt: z.projekt });
          const url = URL.createObjectURL(new Blob([xml], { type: "application/xml" }));
          h("a", { href: url, download: name }).click();
          setTimeout(() => URL.revokeObjectURL(url), 5000);
        }))),
  ];
}

// 6 ---------------------------------------------------------------- Senden

// Außerhalb, damit Getipptes ein Neuzeichnen übersteht
const pin = h("input", { type: "password", autocomplete: "off", "aria-label": "PIN des Zertifikats" });
const getippt = {};
const wort = h("input", { type: "text", autocomplete: "off", placeholder: "SENDEN", "aria-label": "Zur Bestätigung SENDEN eingeben" });

function senden() {
  const e = z.basis.einrichtung, geholt = z.geholt;
  const uebernimm = (r) => { z.basis.einrichtung = r.einrichtung; z.basis.protokolle = r.protokolle; ergebnisZeigen(); };
  const merken = (feld) => (ereignis) => { getippt[feld] = ereignis.target.value; };
  const paket = h("input", { type: "text", value: getippt.eric ?? "", oninput: merken("eric"), "aria-label": "ERiC-Paket", placeholder: "Pfad zur ERiC-Datei (.jar) oder zum entpackten Ordner" });
  const hersteller = h("input", { type: "text", value: getippt.hersteller_id ?? e.hersteller_id, oninput: merken("hersteller_id"), inputMode: "numeric", maxLength: 5, "aria-label": "Hersteller-ID", placeholder: "5 Ziffern" });
  const zertifikat = h("input", { type: "text", value: getippt.zertifikat ?? e.zertifikat, oninput: merken("zertifikat"), "aria-label": "ELSTER-Zertifikat", placeholder: "Pfad zur .pfx-Datei" });
  const lizenz = h("input", { type: "checkbox" });
  const einstellen = async () => {
    const r = await ruf("einstellungen", {
      hersteller_id: hersteller.value === e.hersteller_id ? undefined : hersteller.value,
      zertifikat: zertifikat.value === e.zertifikat ? undefined : zertifikat.value,
    });
    delete getippt.hersteller_id;
    delete getippt.zertifikat;
    uebernimm(r);
  };
  const dialog = (art, ziel) => knopf("Datei wählen", async () => { const { pfad } = await ruf("datei", { art }); if (pfad) ziel.value = getippt[art] = pfad; });
  const punkt = (fertig, titel, ...inhalt) => h("li", {}, h("span", { class: "punkt" + (fertig ? " fertig" : ""), role: "img", "aria-label": fertig ? "Erledigt" : "Offen" }), h("div", {}, h("h3", {}, titel), inhalt));
  const bereit = e.eric && e.eric_lizenz && e.hersteller_id;
  const fehler = (z.rechnung?.meldungen || []).filter((m) => m.art === "fehler").length;
  const abschicken = (echt) => async () => {
    await sichern();
    if (geholt !== z.geholt) throw new Error(VERALTET);
    const { name, stand } = z;
    const daten = { name, stand, projekt: z.projekt, zertifikat: zertifikat.value, pin: pin.value, echt, bestaetigung: wort.value.trim() };
    pin.value = "";
    if (echt) wort.value = ""; // Jede echte Übermittlung braucht eine eigene Bestätigung.
    notiz("Wird übermittelt. Bitte das Fenster nicht schließen …");
    const r = await ruf("eric/senden", daten);
    z.antwort = { ...r, art: echt ? "echt" : "test", name };
    uebernimm(r);
  };
  return [
    kopf("Prüfen lassen und senden", "Die amtliche Prüfung und der Versand laufen über ERiC, die kostenlose Bibliothek der Finanzverwaltung."),
    fehler > 0 && h("section", { class: "block" }, h("p", {}, `In der Übersicht sind noch ${fehler} Fehler offen. Vorher ist kein Versand möglich.`), weiter("pruefen", "Fehler ansehen")),
    !fehler && !z.rechnung?.freigegeben && h("section", { class: "block" }, h("p", {}, "Diese Fassung ist noch nicht freigegeben. Bis dahin sind nur Prüfung und Testübermittlung möglich."), weiter("pruefen", "Zur Übersicht")),
    h("section", { class: "block" },
      h("h2", {}, "Einmalig einrichten"),
      h("ul", { class: "einrichtung" },
        punkt(e.eric, "ERiC", e.eric
          ? h("p", { class: "leise-text" }, "Eingerichtet: ", h("code", {}, e.eric), e.eric_quelle && [" aus ", h("code", {}, e.eric_quelle), ". Nur bestätigen, wenn Sie das Paket selbst von elster.de geladen haben."])
          : h("p", { class: "leise-text" }, "ERiC gibt es nach kostenloser Registrierung im ", h("a", { href: "https://www.elster.de/eportal/infoseite/entwickler", target: "_blank", rel: "noreferrer" }, "ELSTER-Entwicklerbereich"), ". Nötig ist Version 44 oder neuer, empfohlen 45.2.6.0 für Ihr Betriebssystem."),
          h("div", { class: "reihe" }, paket, dialog("eric", paket), knopf("Einrichten", async () => { notiz("ERiC wird entpackt, das dauert etwas …"); const r = await ruf("eric/einrichten", { pfad: paket.value }); delete getippt.eric; uebernimm(r); notiz("ERiC ist eingerichtet."); }))),
        punkt(e.eric_lizenz, "Lizenzvertrag von ERiC", e.eric_lizenz
          ? h("p", { class: "leise-text" }, `Bestätigt am ${e.eric_lizenz.split("-").reverse().join(".")}.`)
          : [h("p", { class: "leise-text" }, "Der Vertrag liegt als lizenz.pdf im ERiC-Paket. Er gilt zwischen Ihnen und der Finanzverwaltung."),
             h("label", { class: "haken" }, lizenz, "Ich habe den Lizenzvertrag gelesen und stimme ihm zu."),
             knopf("Bestätigen", async () => uebernimm(await ruf("eric/lizenz", { bestaetigt: lizenz.checked })), "", { disabled: !e.eric })]),
        punkt(e.hersteller_id, "Hersteller-ID",
          h("p", { class: "leise-text" }, "Eine fünfstellige Kennung für das sendende Programm, zu beantragen im ELSTER-Entwicklerbereich. ERiC verlangt sie auch zum Prüfen."),
          h("div", { class: "reihe" }, hersteller, knopf("Speichern", einstellen))),
        punkt(e.zertifikat, "ELSTER-Zertifikat",
          h("p", { class: "leise-text" }, "Die .pfx-Datei aus Ihrem Konto bei Mein ELSTER. Nur nötig zum Senden, nicht zum Prüfen."),
          h("div", { class: "reihe" }, zertifikat, dialog("zertifikat", zertifikat), knopf("Speichern", einstellen))))),
    z.antwort && antwortblock(z.antwort),
    h("section", { class: "block" },
      h("h2", {}, "Amtlich prüfen"),
      h("p", { class: "leise-text" }, "ERiC prüft den Datensatz mit denselben Regeln wie das Finanzamt. Dabei wird nichts gesendet."),
      h("div", { class: "knoepfe" }, knopf("Jetzt prüfen", async () => { await sichern(); const { name } = z, k = kern(z.projekt); z.antwort = { ...(await ruf("eric/pruefen", { projekt: z.projekt })), art: "pruefung", name, kern: k }; ergebnisZeigen(); }, "haupt", { disabled: !bereit || fehler > 0 }))),
    h("section", { class: "block" },
      h("h2", {}, "Senden"),
      h("div", { class: "felder" }, feld("PIN des Zertifikats", pin, "b4", "Wird nicht gespeichert.")),
      h("div", { class: "knoepfe" }, knopf("Testübermittlung", abschicken(false), "", { disabled: !bereit || fehler > 0 }), h("span", { class: "leise-text" }, "Geht an den Server der Finanzverwaltung, wird dort aber verworfen.")),
      h("p", {}, h("strong", {}, "Echte Übermittlung. "), "Sie gilt als Abgabe beim Finanzamt und lässt sich nicht zurückholen, nur berichtigen."),
      z.rechnung?.schon_gesendet && h("p", { class: "negativ" }, `Für diesen Abschluss gibt es schon eine Übermittlung vom ${z.rechnung.schon_gesendet.zeit.slice(0, 10).split("-").reverse().join(".")}.`),
      h("div", { class: "felder" }, feld("Zur Bestätigung SENDEN eintippen", wort, "b4")),
      h("div", { class: "knoepfe" }, knopf("Echt an das Finanzamt senden", abschicken(true), "gefahr", { disabled: !bereit || fehler > 0 || !z.rechnung?.freigegeben }))),
    z.basis.protokolle.length > 0 && h("section", { class: "block" }, h("h2", {}, "Bisherige Übermittlungen"), h("div", { class: "rollen" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Zeit", "Firma", "Art", "Ergebnis", "Ticket und Ablage"].map((t) => h("th", {}, t)))),
      h("tbody", {}, z.basis.protokolle.map((p) => h("tr", {}, h("td", {}, p.zeit.replace("T", " ")), h("td", {}, `${p.firma}, ${p.ende}`), h("td", {}, p.echt ? "Echt" : "Test"), h("td", {}, p.status === "gestartet" && e.sendet ? "Wird gerade übermittelt" : STATUS[p.status]?.[0] || p.status,
        p.echt && !e.sendet && ["unklar", "gestartet"].includes(p.status) && h("div", { class: "knoepfe" }, h("small", {}, "Laut Finanzamt:"),
          [["Angekommen", true], ["Nicht angekommen", false]].map(([t, angekommen]) => knopf(t, async () => uebernimm(await ruf("protokoll/klaeren", { ordner: p.ordner, angekommen })))))), h("td", {}, h("code", {}, p.ticket || "–"), h("div", { class: "leise-text" }, h("code", {}, p.ordner))))))))),
  ];
}

const STATUS = {
  ok: ["Angenommen", "gut"], hinweise: ["Gültig, mit Hinweisen", "gut"], fehler: ["Fehler", "negativ"],
  abgelehnt: ["Vom Server abgelehnt", "negativ"], unklar: ["Unklar", "negativ"], gestartet: ["Unklar (abgebrochen)", "negativ"],
  nicht_angekommen: ["Nicht angekommen", "negativ"],
};

/** Was im Datensatz landet. Bestätigungen, Notizen und Freigabe gehören nicht dazu. */
const kern = (p) => inhalt({ ...p, freigabe: "", notizen: [], kontrolle: {}, konten: p.konten.map((k) => ({ ...k, vorschlag: false, automatisch: false, notiz: "" })) });

function ergebnisZeigen() {
  if (z.projekt && z.schritt === "senden") zeichnen();
  else notiz("Das Ergebnis steht im Schritt „Senden“.");
}

function antwortblock(r) {
  let titel = STATUS[r.status]?.[0] || r.status;
  if (r.art === "pruefung" && r.status === "ok") titel = "Der Datensatz ist gültig";
  if (r.art === "echt" && r.status === "ok") titel = "Die E-Bilanz ist beim Finanzamt angekommen";
  if (r.art === "test" && r.status === "ok") titel = "Die Testübermittlung wurde angenommen";
  const anderes = r.name !== z.name;
  if (!anderes && r.kern && r.kern !== kern(z.projekt) && r.art === "pruefung") return h("section", { class: "block" }, h("p", {}, "Seit der amtlichen Prüfung hat sich das Projekt geändert. Bitte noch einmal prüfen lassen."));
  if (anderes) titel = `${r.name}: ${titel}`;
  return h("section", { class: "block" }, h("h2", { class: STATUS[r.status]?.[1] === "negativ" ? "negativ" : "" }, titel),
    r.text && h("p", {}, r.text, r.code > 0 && ` (Code ${r.code})`),
    r.status === "unklar" && h("p", {}, "Es ist offen, ob die Daten angekommen sind. Bitte nicht noch einmal senden, sondern erst beim Finanzamt nachfragen."),
    r.ticket && h("p", {}, "Transferticket: ", h("code", {}, r.ticket)), r.ordner && h("p", {}, "Protokoll: ", h("code", {}, r.ordner)),
    r.meldungen?.length > 0 && meldungsliste(r.meldungen));
}

// -------------------------------------------------------------------- Start

addEventListener("beforeunload", (e) => { if (z.projekt && !z.gespeichert) e.preventDefault(); });

try {
  z.basis = await ruf("start");
  const ziel = ANKER.get("projekt");
  if (z.basis.projekte.some((p) => p.name === ziel)) await oeffnen(ziel, ANKER.get("schritt"));
  else startseite();
  abgleichen();
} catch (f) {
  app.replaceChildren(h("p", { class: "laden" }, f.message));
}
