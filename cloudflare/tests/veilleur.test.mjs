// Essais du veilleur sans Internet : horloge simulée, fausses bourses, faux GitHub, faux ntfy.   node --test "tests/*.test.mjs"
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import fs from "node:fs";

registerHooks({                                     // ce que Cloudflare fournit, remplacé pour tourner dans Node
  resolve: (nom, contexte, suite) => (nom === "cloudflare:workers"
    ? { url: "data:text/javascript,export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }", shortCircuit: true }
    : suite(nom, contexte)),
  load: (url, contexte, suite) => (url.endsWith(".json")
    ? { format: "module", source: "export default " + fs.readFileSync(new URL(url), "utf8"), shortCircuit: true } : suite(url, contexte)),
});
const { Veilleur } = await import("../src/index.js");
const { dechiffrer } = await import("../../.github/relais.mjs");
const { fusionner } = await import("../src/github.js");
const { BITSTAMP } = await import("../src/sources.js");

const BASE = { BTC: 45000, ETH: 1500, SOL: 58, BNB: 440, XRP: 0.75, HYPE: 64, JUP: 0.18, JLP: 3.2, USDC: 1, USDT: 1 };
const DEBUT = Date.UTC(2026, 11, 22, 10, 57, 30);
const reponse = (o, statut = 200) => new Response(typeof o === "string" ? o : JSON.stringify(o), { status: statut });

/** Un monde simulé : `prix(actif, minute)` donne les prix, `pannes` les sites muets. */
class Monde {
  constructor({ prix = (a) => BASE[a], pannes = () => [], env = {} } = {}) {
    Object.assign(this, { prix, pannes, horloge: DEBUT, alarme: null, tel: [], relais: [], reveils: [], commits: [], depot: {}, appels: 0, max: 0, tete: "t0" });
    this.db = new DatabaseSync(":memory:");
    this.env = { DEPOT: "x/y", BOITE_PR: "1", EN_SERVICE: "oui", NTFY_TOPIC: "c", NTFY_TOKEN: "j", JETON_GITHUB: "g", PALIERS: "[]", ...env };
    this.redemarrer();
  }
  redemarrer() {                                    // la mémoire vive disparaît, la base reste
    const db = this.db, m = this;
    const sql = {
      databaseSize: 0,
      exec(q, ...p) {
        if (!p.length && q.includes(";")) { db.exec(q); return null; }
        const l = db.prepare(q).all(...p);
        return { toArray: () => l, one: () => l[0] };
      },
    };
    this.v = new Veilleur({ storage: { sql, getAlarm: async () => m.alarme, setAlarm: async (t) => { m.alarme = t; } } }, this.env);
  }
  get minute() { return Math.floor((this.horloge - DEBUT) / 60000); }
  async repondre(url, init) {
    const u = new URL(url), h = u.hostname, m = this.minute;
    this.appels++;
    if (this.pannes(m).includes(h)) return reponse("panne", 503);
    if (h === "ntfy.sh") { this.tel.push([m, init.headers.Priority, init.body]); return reponse({}); }
    if (h === "www.bitstamp.net" && u.pathname.endsWith("/ticker/")) return reponse(BITSTAMP.map((a) => { const p = String(this.prix(a, m)); return { pair: `${a}/USD`, last: p, bid: p, ask: p }; }));
    if (h === "www.bitstamp.net") {                 // bougies
      const pas = Number(u.searchParams.get("step")), a = u.pathname.split("/").at(-2).slice(0, -3).toUpperCase(), ohlc = [];
      for (let t = Math.ceil(Number(u.searchParams.get("start")) / pas) * pas; t <= this.horloge / 1000 && ohlc.length < Number(u.searchParams.get("limit")); t += pas) {
        const p = String(this.prix(a, Math.floor((t * 1000 - DEBUT) / 60000)));
        ohlc.push({ timestamp: String(t), open: p, high: p, low: p, close: p, volume: "1" });
      }
      return reponse({ data: { ohlc } });
    }
    if (h === "www.okx.com") return reponse({ data: Object.keys(BASE).filter((a) => a !== "JLP").map((a) => ({ instId: a === "USDT" ? "USDT-USD" : `${a}-USDT`, last: String(this.prix(a, m, "okx")) })) });
    if (h === "lite-api.jup.ag") return reponse({ "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4": { usdPrice: this.prix("JLP", m) }, JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN: { usdPrice: this.prix("JUP", m) } });
    if (h === "api.hyperliquid.xyz" && init.body.includes("allMids")) return reponse(Object.fromEntries(Object.keys(BASE).filter((a) => !/^(JLP|USD)/.test(a)).map((a) => [a, String(this.prix(a, m, "hyperliquid"))])));
    if (h === "api.hyperliquid.xyz") return reponse({ levels: [[{ px: "10", sz: "1" }], [{ px: "10.1", sz: "2" }]] });
    if (h === "coins.llama.fi") return reponse({ coins: {} });
    if (h === "api.coingecko.com") return reponse({});
    if (h === "api.github.com") {
      const p = u.pathname.slice("/repos/x/y".length), corps = init.body ? JSON.parse(init.body) : null;
      if (p.endsWith("/telephone.txt")) {
        if (init.method !== "PUT") return this.depot[p.slice(10)] ? reponse({ sha: "s" }) : reponse("", 404);
        this.depot[p.slice(10)] = corps.content;
        this.relais.push([m, dechiffrer(Buffer.from(corps.content, "base64").toString(), "j")]);
        return reponse({});
      }
      if (p === "/git/ref/heads/main") return reponse({ object: { sha: this.tete } });
      if (p.startsWith("/contents/")) return this.depot[p.slice(10)] ? reponse(this.depot[p.slice(10)]) : reponse("", 404);
      if (p === "/git/trees") { this.arbre = corps.tree; return reponse({ sha: "a" }); }
      if (p === "/git/commits") { this.message = corps.message; return reponse({ sha: `c${this.commits.length + 1}` }); }
      if (p.startsWith("/git/commits/")) return reponse({ tree: { sha: "b" } });
      if (p === "/git/refs/heads/main") {
        if (this.conflit) { this.conflit = false; return reponse("pas en avance", 422); }
        for (const f of this.arbre) this.depot[f.path] = f.content;
        this.commits.push([m, this.message]); this.tete = corps.sha;
        return reponse({});
      }
      if (p.endsWith("/comments")) { this.reveils.push([m, corps.body]); return reponse({}, 201); }
    }
    throw new Error("adresse inattendue : " + url);
  }
  /** Avance de `minutes` minutes en jouant tous les réveils demandés. */
  async avancer(minutes) {
    const fin = this.horloge + minutes * 60000, vraiNow = Date.now, vraiFetch = globalThis.fetch, vraiLog = console.log;
    Date.now = () => this.horloge;
    globalThis.fetch = (u, i = {}) => this.repondre(String(u), i);
    console.log = () => {};
    try {
      if (this.alarme === null) await this.v.veiller();
      while (this.alarme !== null && this.alarme <= fin) {
        this.horloge = Math.max(this.horloge, this.alarme);
        this.alarme = null; this.appels = 0;
        await this.v.alarm();
        this.max = Math.max(this.max, this.appels);
      }
      this.horloge = fin;
    } finally { Date.now = vraiNow; globalThis.fetch = vraiFetch; console.log = vraiLog; }
  }
  lignes(f) { return (this.depot[`donnees/${f}`] ?? "").split("\r\n").filter(Boolean).slice(1); }
}

test("trois heures calmes : une ligne par minute, un enregistrement par heure, aucun appel de trop", async () => {
  const m = new Monde();
  await m.avancer(183);
  const n = m.lignes("minutes/2026-12-22.csv");
  assert.deepEqual([n.length, new Set(n.map((l) => l.slice(0, 16))).size], [184, 184]);        // 10:57 à 14:00
  assert.equal(n[0].slice(0, 16), "2026-12-22 10:57");
  assert.deepEqual(m.commits.map((c) => c[1]), ["Prix 2026-12-22 10:00", "Prix 2026-12-22 11:00", "Prix 2026-12-22 12:00", "Prix 2026-12-22 13:00", "Prix 2026-12-22 14:00"]);
  assert.deepEqual(m.lignes("prix_horaires.csv").map((l) => l.slice(0, 16)), ["2026-12-22 11:00", "2026-12-22 12:00", "2026-12-22 13:00", "2026-12-22 14:00"]);
  assert.equal(m.lignes("hip3/2026-12-22.csv").length, 184 * 24);
  assert.deepEqual([m.tel, m.reveils], [[], []]);
  assert.ok(m.max <= 50, `${m.max} appels dans un même réveil`);
});

test("krach de 7 % : une seule sonnerie, le fil réveillé, l'alerte enregistrée tout de suite", async () => {
  const m = new Monde({ prix: (a, i) => (["USDC", "USDT"].includes(a) ? 1 : BASE[a] * (1 - .07 * Math.min(Math.max(i - 100, 0), 10) / 10)) });
  await m.avancer(200);
  assert.equal(m.tel.filter((x) => x[1] === "high").length, 1);
  assert.match(m.tel[0][2], /BTC −/);
  assert.ok(m.reveils.length >= 1 && m.reveils[0][0] <= m.tel[0][0] + 1);
  assert.ok(m.commits.some((c) => c[1].startsWith("Alerte") && c[0] - m.tel[0][0] <= 1));
  assert.ok(m.lignes("alertes.csv").length >= 4);
});

test("une plateforme figée pendant un krach ne bloque pas l'alerte ; une plateforme seule qui se trompe n'en crée pas", async () => {
  const chute = (a, i) => (["USDC", "USDT", "JLP"].includes(a) ? BASE[a] : BASE[a] * (1 - .07 * Math.min(Math.max(i - 100, 0), 10) / 10));
  for (const figee of [undefined, "okx"]) {                       // sans nom : Bitstamp
    const m = new Monde({ prix: (a, i, source) => (source === figee ? BASE[a] : chute(a, i)) });
    await m.avancer(200);
    assert.equal(m.tel.filter((x) => x[1] === "high").length, 1, `${figee ?? "Bitstamp"} figé`);
    assert.match(m.tel[0][2], /BTC −/);
  }
  for (const fausse of [undefined, "okx"]) {
    const m = new Monde({ prix: (a, i, source) => (source === fausse ? chute(a, i) : BASE[a]) });
    await m.avancer(200);
    assert.deepEqual(m.tel, [], `${fausse ?? "Bitstamp"} seul`);
  }
});

test("krach du JLP pendant que CoinGecko ne répond pas : cru au cinquième relevé", async () => {
  const m = new Monde({ prix: (a, i) => (a === "JLP" && i >= 20 ? 2.5 : BASE[a]) });      // CoinGecko rend une réponse vide
  await m.avancer(70);
  const jlp = m.lignes("minutes/2026-12-22.csv").map((l) => l.split(",")[8]);
  const debut = jlp.indexOf("");
  assert.deepEqual(jlp.slice(debut - 1, debut + 6), ["3.2", "", "", "", "", "2.5", "2.5"]);      // quatre refus, puis cru
  assert.equal(jlp.filter((p) => p === "").length, 4);
});

test("arrêt brutal à chaque minute : aucune alerte perdue ni répétée", async () => {
  const prix = (a, i) => (["USDC", "USDT"].includes(a) ? 1 : BASE[a] * (1 - .09 * i / 300));
  const x = new Monde({ prix }), y = new Monde({ prix });
  await x.avancer(300);
  for (let i = 0; i < 300; i++) { await y.avancer(1); y.redemarrer(); }
  assert.deepEqual(y.tel, x.tel);
  assert.ok(x.tel.length >= 1);
});

test("Bitstamp muet : OKX prend le relais ; tout muet 10 minutes : le téléphone sonne", async () => {
  const m = new Monde({ pannes: (i) => (i >= 5 && i < 30 ? ["www.bitstamp.net"] : i >= 60 && i < 80 ? ["www.bitstamp.net", "www.okx.com", "lite-api.jup.ag", "api.hyperliquid.xyz"] : []) });
  await m.avancer(130);
  const l = Object.fromEntries(m.lignes("minutes/2026-12-22.csv").map((x) => [x.slice(11, 16), x.split(",")]));
  assert.equal(l["11:10"][1], "45000.00");
  assert.deepEqual(m.tel.map((x) => [x[1], x[2].slice(0, 40)]), [["high", "Les sources de prix ne répondent plus de"], ["default", "Les sources de prix répondent de nouveau"]]);
  assert.equal(new Set(Object.keys(l)).size, 124);         // les 20 minutes muettes ont été rattrapées avec les bougies
  assert.match(m.depot["donnees/rattrapages.csv"], /Bitstamp bougies 1 min/);
});

test("ntfy refuse Cloudflare : l'alerte passe par GitHub, chiffrée ; les deux en panne : elle part au retour, avec son heure", async () => {
  const prix = (a, i) => (a === "BTC" && i >= 50 ? 42000 : BASE[a]);
  const m = new Monde({ prix, pannes: () => ["ntfy.sh"] });
  await m.avancer(90);
  assert.equal(m.relais.length, 1);
  assert.match(m.relais[0][1].texte, /^BTC −/);
  assert.ok(m.relais[0][0] <= 51 && m.relais[0][1].priorite === "high");
  assert.ok(!Buffer.from(m.depot["donnees/telephone.txt"], "base64").toString().includes("BTC"));
  const n = new Monde({ prix, pannes: (i) => (i < 65 ? ["ntfy.sh", "api.github.com"] : []) });
  await n.avancer(90);
  assert.equal(n.tel.length, 1);
  assert.match(n.tel[0][2], /^\(alerte de \d\d:\d\d\) BTC/);
});

test("GitHub en panne puis conflit : l'heure est enregistrée plus tard, sans rien perdre", async () => {
  const m = new Monde({ pannes: (i) => (i < 40 ? ["api.github.com"] : []) });
  m.conflit = true;
  m.depot["donnees/minutes/2026-12-22.csv"] = "horodatage_utc,BTC,ETH,SOL,BNB,XRP,HYPE,JUP,JLP,USDC,USDT\r\n2026-12-22 10:50,1,2,3,4,5,6,7,8,9,10\r\n2026-12-22 10:57,garde,2,3,4,5,6,7,8,9,10\r\n";
  await m.avancer(70);
  const l = m.lignes("minutes/2026-12-22.csv");
  assert.equal(l[0], "2026-12-22 10:50,1,2,3,4,5,6,7,8,9,10");
  assert.equal(l[1].split(",")[1], "garde");                // une ligne déjà écrite n'est jamais remplacée
  assert.ok(l.length >= 60);
});

test("palier : deux relevés de suite, puis réarmement", async () => {
  const env = { PALIERS: JSON.stringify([{ id: "P9", actif: "ETH", sens: "<=", prix: 1490, texte: "Essai." }]) };
  const m = new Monde({ env, prix: (a, i) => (a === "ETH" && (i === 5 || (i >= 10 && i < 20) || i >= 40) ? 1489 : BASE[a]) });
  await m.avancer(60);
  assert.deepEqual(m.tel.map((x) => [x[0], x[1]]), [[11, "urgent"], [41, "urgent"]]);
});

test("Bitstamp et OKX muets : Hyperliquid suffit pour les prix et les alertes", async () => {
  const m = new Monde({ pannes: () => ["www.bitstamp.net", "www.okx.com", "coins.llama.fi"], prix: (a, i) => (a === "BNB" && i >= 50 ? 410 : BASE[a]) });
  await m.avancer(70);
  assert.equal(m.lignes("minutes/2026-12-22.csv").length, 64);
  assert.match(m.tel[0][2], /^BNB −6,8 %/);
});

test("essai à côté de l'ancien relevé : aucune alerte, fichiers rangés à part", async () => {
  const m = new Monde({ env: { EN_SERVICE: "non" }, prix: (a, i) => (i > 20 ? BASE[a] * (a.startsWith("USD") ? 1 : .9) : BASE[a]) });
  await m.avancer(130);
  assert.deepEqual([m.tel, m.reveils], [[], []]);
  assert.ok(Object.keys(m.depot).length >= 5 && Object.keys(m.depot).every((f) => f.startsWith("essai/")));
  assert.match(m.depot["essai/etat_veilleur.json"], /"minutes_24h": \d+/);
});

test("fusion de fichiers : tri, doublons et texte entre guillemets", () => {
  const e = ["horodatage_utc", "genre", "actif", "prix", "detail"];
  const a = fusionner("", e, [["2026-12-22 10:02", "x", "BTC", "1", "−8,1 %"], ["2026-12-22 10:01", "x", "BTC", "1", "b"]], 3);
  assert.equal(a, 'horodatage_utc,genre,actif,prix,detail\r\n2026-12-22 10:01,x,BTC,1,b\r\n2026-12-22 10:02,x,BTC,1,"−8,1 %"\r\n');
  assert.equal(fusionner(a, e, [["2026-12-22 10:02", "x", "BTC", "1", "autre"]], 3), null);
});

test("candidat B sur JUP : la clôture vient de notre dernier relevé de la veille", async () => {
  const m = new Monde({ prix: (a, i) => (a === "JUP" && i >= 800 ? 0.14 : BASE[a]) });      // minuit UTC à la minute 782
  await m.avancer(810);
  assert.equal(m.lignes("alertes.csv").filter((l) => l.includes("trading_b,JUP")).length, 1);
});

test("mise en service après l'essai : un message, aucune alerte de l'essai reprise, puis les vraies alertes sonnent", async () => {
  const m = new Monde({ env: { EN_SERVICE: "non" }, prix: (a, i) => (a !== "BTC" ? BASE[a] : i < 30 ? 45000 : i < 200 ? 42500 : 39000) });
  await m.avancer(90);
  assert.ok(m.lignes("alertes.csv").length === 0 && m.depot["essai/alertes.csv"].includes("volatilite,BTC"));
  m.env.EN_SERVICE = "oui";
  m.redemarrer();
  await m.avancer(60);
  assert.deepEqual(m.tel.map((x) => x[2]), ["La surveillance des prix tourne maintenant chez Cloudflare."]);
  assert.equal(m.lignes("alertes.csv").length, 0);
  await m.avancer(100);
  assert.ok(m.tel.length >= 2 && /^BTC a perdu 13,3/.test(m.tel[1][2]));
  assert.ok(m.lignes("alertes.csv").length >= 1);
});

test("essai du téléphone : part une seule fois, même hors service, et l'envoi accepté est noté", async () => {
  const m = new Monde({ env: { EN_SERVICE: "non", ESSAI_TELEPHONE: "Essai 1" } });
  await m.avancer(70);
  assert.deepEqual(m.tel.map((x) => x[2]), ["Essai 1"]);
  assert.match(m.depot["essai/etat_veilleur.json"], /telephone : accepté par ntfy/);
});
