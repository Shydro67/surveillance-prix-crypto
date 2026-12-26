// Essais du relevé sans Internet : horloge simulée, fausses places, faux GitHub.   node --test "cloudflare_flux/tests/*.test.mjs"
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { gunzipSync } from "node:zlib";

registerHooks({
  resolve: (nom, contexte, suite) => (nom === "cloudflare:workers"
    ? { url: "data:text/javascript,export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }", shortCircuit: true }
    : suite(nom, contexte)),
});
const { Flux } = await import("../src/index.js");
const { adresses, profondeur } = await import("../src/releves.js");

const DEBUT = Date.UTC(2026, 11, 23, 9, 50, 20);
const COMPTES = Buffer.from(Array.from({ length: 100 }, (_, i) => Array(20).fill(i)).flat()).toString("base64");

class Monde {
  constructor({ pannes = () => [], vieux = () => 0, env = {} } = {}) {
    Object.assign(this, { pannes, vieux, horloge: DEBUT, alarme: null, fichiers: {}, blobs: [], commits: 0, tete: null, appels: 0, max: 0, comptes: 0 });
    const db = new DatabaseSync(":memory:"), m = this;
    const sql = { exec(q, ...p) { if (!p.length && q.includes(";")) { db.exec(q); return null; } const l = db.prepare(q).all(...p); return { toArray: () => l }; } };
    this.sql = sql;
    this.f = new Flux({ storage: { sql, getAlarm: async () => m.alarme, setAlarm: async (t) => { m.alarme = t; } } },
      { DEPOT: "x/y", BRANCHE: "b", JETON_GITHUB: "g", COMPTES_GAGNANTS: COMPTES, COMPTES_PERDANTS: COMPTES, ...env });
  }
  get minute() { return Math.floor((this.horloge - DEBUT) / 60000); }
  async repondre(url, init) {
    const u = new URL(url), h = u.hostname, corps = init.body ? JSON.parse(init.body) : null, m = this.minute;
    const rep = (o, status = 200) => new Response(JSON.stringify(o), { status });
    this.appels++;
    if (this.pannes(m).includes(h)) return rep("panne", 503);
    const ts = this.horloge - this.vieux(h, m) * 1000, bids = [["99.99", "1"], ["97", "2"]], asks = [["100.01", "1"], ["103", "2"]];
    if (h === "api.exchange.coinbase.com") return rep({ bids, asks, time: new Date(ts).toISOString() });
    if (h === "www.bitstamp.net") return rep({ bids, asks, microtimestamp: String(ts * 1000) });
    if (h === "www.okx.com") return rep(u.pathname.endsWith("books") ? { data: [{ bids, asks, ts: String(ts) }] } : { data: [{ details: [{ ts: "5", posSide: "long", bkPx: "1", sz: "2" }] }] });
    if (h === "api.hyperliquid.xyz") {
      if (corps.type === "l2Book") return rep({ time: ts, levels: [bids, asks].map((l) => l.map(([px, sz]) => ({ px, sz }))) });
      if (corps.type === "metaAndAssetCtxs") return rep([{ universe: [{ name: "BTC" }] }, [{ markPx: "1", funding: "0", openInterest: "2", premium: null, dayNtlVlm: "9" }]]);
      this.comptes++;
      return rep({ assetPositions: [{ position: { coin: "BTC", szi: "-1", positionValue: "10" } }] });
    }
    if (h === "api.github.com") {
      const p = u.pathname.slice("/repos/x/y".length);
      if (p === "/git/ref/heads/b") return this.tete ? rep({ object: { sha: this.tete } }) : rep("", 404);
      if (p === "/git/blobs") { this.blobs.push(gunzipSync(Buffer.from(corps.content, "base64")).toString()); return rep({ sha: String(this.blobs.length - 1) }); }
      if (p === "/git/trees") { this.arbre = corps.tree; return rep({ sha: "a" }); }
      if (p === "/git/commits") return rep({ sha: `c${++this.commits}` });
      if (p.startsWith("/git/commits/")) return rep({ tree: { sha: "a" } });
      if (p === "/git/refs" || p === "/git/refs/heads/b") { this.tete = corps.sha; for (const f of this.arbre) { assert.ok(!(f.path in this.fichiers)); this.fichiers[f.path] = this.blobs[Number(f.sha)]; } return rep({}); }
    }
    throw new Error("adresse inattendue : " + url);
  }
  async avancer(minutes) {
    const fin = this.horloge + minutes * 60000, vrai = [Date.now, globalThis.fetch, console.log];
    Date.now = () => this.horloge; globalThis.fetch = (u, i = {}) => this.repondre(String(u), i); console.log = () => {};
    try {
      if (this.alarme === null) await this.f.veiller();
      while (this.alarme <= fin) {
        this.horloge = Math.max(this.horloge, this.alarme); this.alarme = null; this.appels = 0;
        await this.f.alarm();
        this.max = Math.max(this.max, this.appels);
      }
      this.horloge = fin;
    } finally { [Date.now, globalThis.fetch, console.log] = vrai; }
  }
  lignes(h, g) { return (this.fichiers[`2026-12-23/${h}.jsonl.gz`] ?? "").split("\n").filter(Boolean).map((l) => JSON.parse(l)).filter((l) => !g || l.g === g); }
}

test("deux heures : chaque heure enregistrée une fois, tous les genres, 50 appels au plus par réveil", async () => {
  const m = new Monde();
  await m.avancer(135);
  assert.deepEqual(Object.keys(m.fichiers).sort(), ["2026-12-23/09.jsonl.gz", "2026-12-23/10.jsonl.gz", "2026-12-23/11.jsonl.gz"]);
  assert.equal(m.lignes("10", "carnet").length, 60 * 10);
  assert.deepEqual([m.lignes("10", "contrats").length, m.lignes("10", "panne").length], [12, 0]);
  const p = m.lignes("10", "portefeuilles");
  assert.deepEqual([p.length, p[0]], [8, { t: p[0].t, g: "portefeuilles", groupe: "gagnants", lus: 100, x: { BTC: [0, 1000, 0, 100] } }]);
  assert.equal(m.lignes("09", "liquidations").length + m.lignes("10", "liquidations").length, 2);       // jamais deux fois la même
  assert.ok(m.max <= 50, `${m.max} appels`);
  assert.ok(!Object.values(m.fichiers).join("").includes("0x"));
});

test("un carnet venu d'une mémoire est jeté et noté", async () => {
  const m = new Monde({ vieux: (h) => (h === "api.exchange.coinbase.com" ? 42 : 1) });
  await m.avancer(75);
  assert.equal(m.lignes("10", "carnet").filter((l) => l.p === "coinbase").length, 0);
  assert.match(m.lignes("10", "panne")[0].erreur, /vieille de 42 s/);
  assert.equal(m.lignes("10", "carnet").length, 60 * 8);
});

test("GitHub en panne : l'heure part plus tard, complète", async () => {
  const m = new Monde({ pannes: (i) => (i < 90 ? ["api.github.com"] : []) });
  await m.avancer(140);
  assert.equal(m.lignes("10", "carnet").length, 600);
  assert.equal(Object.keys(m.fichiers).length, 3);
});

test("liste des comptes absente : noté, le reste continue", async () => {
  const m = new Monde({ env: { COMPTES_GAGNANTS: "", COMPTES_PERDANTS: "" } });
  await m.avancer(75);
  assert.equal(m.lignes("10", "panne").filter((l) => l.quoi === "portefeuilles").length, 4);
  assert.equal(m.lignes("10", "carnet").length, 600);
});

test("profondeur inconnue quand le carnet est trop court ; adresses relues sans perte", () => {
  assert.deepEqual(profondeur([["100", "1"]], [["101", "1"], ["104", "1"]]), { achat: 100, vente: 101, d_achat: [0, null, null, null], d_vente: [0, 101, 101, 101] });
  assert.deepEqual([adresses(COMPTES).length, adresses(COMPTES)[1]], [100, "0x" + "01".repeat(20)]);
});

test("passage depuis l'ancienne mémoire : les heures déjà enregistrées ne repartent pas", async () => {
  const m = new Monde();
  for (const h of ["08", "09"]) {
    m.sql.exec("INSERT INTO lignes (heure, texte) VALUES (?, ?)", `2026-12-23/${h}`, "{}\n");
    m.sql.exec("INSERT INTO memoire VALUES (?, '1')", `publiee 2026-12-23/${h}`);
  }
  await m.avancer(75);
  assert.deepEqual(Object.keys(m.fichiers), ["2026-12-23/10.jsonl.gz"]);
});
