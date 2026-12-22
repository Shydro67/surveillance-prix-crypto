// Lecture des prix publics : mêmes sources et mêmes règles que ../../surveiller.py et ../../collectes.py.
import { fmt } from "./alertes.js";

export const ACTIFS = ["BTC", "ETH", "SOL", "BNB", "XRP", "HYPE", "JUP", "JLP", "USDC", "USDT"];
/** Paires Kraken : nom demandé, puis noms possibles dans la réponse. */
export const KRAKEN = {
  BTC: ["XBTUSD", "XXBTZUSD"], ETH: ["ETHUSD", "XETHZUSD"], SOL: ["SOLUSD"], BNB: ["BNBUSD"], XRP: ["XRPUSD", "XXRPZUSD"],
  HYPE: ["HYPEUSD"], JUP: ["JUPUSD"], USDC: ["USDCUSD"], USDT: ["USDTZUSD", "USDTUSD"],
};
const OKX = {
  BTC: "BTC-USDT", ETH: "ETH-USDT", SOL: "SOL-USDT", BNB: "BNB-USDT", XRP: "XRP-USDT",
  HYPE: "HYPE-USDT", JUP: "JUP-USDT", USDC: "USDC-USDT", USDT: "USDT-USD",
};
export const ACTIFS_OKX = Object.keys(OKX);
const JLP_MINT = "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4";
const COINGECKO = {
  JLP: "jupiter-perpetuals-liquidity-provider-token", BNB: "binancecoin", HYPE: "hyperliquid", JUP: "jupiter-exchange-solana",
};

export async function lireJson(url, { corps, delai = 12000, entetes = {} } = {}) {
  const r = await fetch(url, {
    method: corps === undefined ? "GET" : "POST",
    headers: { "User-Agent": "lecteur/1.0", ...(corps === undefined ? {} : { "Content-Type": "application/json" }), ...entetes },
    body: corps === undefined ? undefined : JSON.stringify(corps),
    cache: "no-store",
    signal: AbortSignal.timeout(delai),
  });
  if (!r.ok) {
    await r.body?.cancel();
    throw new Error(`${new URL(url).hostname} répond ${r.status}`);
  }
  return r.json();
}

const minuteEnPlus = () => `&t=${Math.floor(Date.now() / 60000)}`;

/** Dernier prix échangé, ramené entre le meilleur achat et la meilleure vente du moment. */
function prixKraken(t) {
  const dernier = Number(t.c[0]), achat = Number(t.b[0]), vente = Number(t.a[0]);
  return achat > 0 && achat <= vente ? Math.min(Math.max(dernier, achat), vente) : dernier;
}

async function releverKraken() {
  // La minute dans l'adresse : sans elle, le réseau de Cloudflare rend la réponse de la minute d'avant (essai du 22/12/2026)
  const d = await lireJson("https://api.kraken.com/0/public/Ticker?pair=" + Object.values(KRAKEN).map((n) => n[0]).join(",") + minuteEnPlus());
  if (d.error?.length && !d.result) throw new Error("Kraken : " + d.error.join(", "));
  const out = {};
  for (const [a, noms] of Object.entries(KRAKEN)) {
    const nom = [...noms].reverse().find((n) => n in d.result);
    if (nom) out[a] = prixKraken(d.result[nom]);
  }
  return out;
}

async function releverOkx() {
  const d = await lireJson("https://www.okx.com/api/v5/market/tickers?instType=SPOT");
  const voulues = new Map(Object.entries(OKX).map(([a, p]) => [p, a])), out = {};
  for (const x of d.data ?? []) if (voulues.has(x.instId) && Number(x.last) > 0) out[voulues.get(x.instId)] = Number(x.last);
  return out;
}

/** Troisième source : milieu du carnet des contrats Hyperliquid, en dollars. Essai du 22/12/2026 : OKX refuse souvent les
 *  adresses partagées de Cloudflare (429) et Binance toujours (403) ; Hyperliquid répond à chaque minute. */
async function releverHyperliquid() {
  const d = await lireJson("https://api.hyperliquid.xyz/info", { corps: { type: "allMids" } }), out = {};
  for (const a of ACTIFS_OKX) if (Number(d[a]) > 0) out[a] = Number(d[a]);
  return out;
}

/** Une minute de prix : { prix, okx, controle, secours, soucis }. `controle` est la deuxième source disponible (OKX,
 *  sinon Hyperliquid) ; `dernierJlp` sert à écarter un prix Jupiter aberrant. */
export async function relever(dernierJlp) {
  const soucis = [];
  const essai = (nom, promesse) => promesse.catch((e) => { soucis.push(`${nom} : ${e.message}`); return null; });
  const [kraken, okxBrut, hyper, jup] = await Promise.all([
    essai("Kraken", releverKraken()), essai("OKX", releverOkx()), essai("Hyperliquid", releverHyperliquid()),
    essai("Jupiter", lireJson(`https://lite-api.jup.ag/price/v3?ids=${JLP_MINT}`)),
  ]);
  const prix = { ...kraken }, secours = [];
  const usdt = prix.USDT || okxBrut?.USDT || 1;            // paires en USDT ramenées en dollars
  const dollars = (d) => Object.fromEntries(Object.entries(d ?? {}).map(([a, v]) => [a, a === "USDT" ? v : v * usdt]));
  const okx = dollars(okxBrut);
  for (const source of [okx, hyper ?? {}]) for (const [a, v] of Object.entries(source)) if (!(a in prix)) { prix[a] = v; secours.push(a); }
  let jlp = Number(jup?.[JLP_MINT]?.usdPrice) || null;
  const manquants = Object.keys(COINGECKO).filter((a) => !(a in prix) && !(a === "JLP" && jlp));
  const douteux = jlp && dernierJlp && Math.abs(jlp / dernierJlp - 1) > 0.02;
  if (manquants.length || douteux) {
    const ids = [...new Set([...manquants, ...(douteux ? ["JLP"] : [])])];
    const cg = await essai("CoinGecko", lireJson(
      `https://api.coingecko.com/api/v3/simple/price?ids=${ids.map((a) => COINGECKO[a]).join(",")}&vs_currencies=usd`));
    const usd = (a) => Number(cg?.[COINGECKO[a]]?.usd) || null;
    if (douteux && !(usd("JLP") && Math.abs(jlp / usd("JLP") - 1) <= 0.02)) { jlp = null; soucis.push("JLP Jupiter écarté"); }
    for (const a of manquants) if (usd(a)) prix[a] = usd(a);
  }
  if (jlp) prix.JLP = jlp;
  return { prix, okx, controle: okxBrut ? ["OKX", okx] : ["Hyperliquid", hyper ?? {}], secours, soucis };
}

/** Clôture de la veille (journée UTC) sur Kraken, pour le candidat B du fil Trading. */
export async function cloturesVeille(t) {
  const hier = (Math.floor(t / 86400) - 1) * 86400, out = {};
  await Promise.all(Object.entries(KRAKEN).filter(([a]) => a !== "USDC" && a !== "USDT").map(async ([a, [paire]]) => {
    try {
      const d = await lireJson(`https://api.kraken.com/0/public/OHLC?pair=${paire}&interval=1440&since=${hier - 86400}`);
      for (const [k, v] of Object.entries(d.result ?? {})) if (k !== "last") for (const b of v) if (Number(b[0]) === hier) out[a] = Number(b[4]);
    } catch { /* actif sans clôture ce jour-là : simplement pas surveillé pour cette règle */ }
  }));
  return out;
}

/** Ouvertures des bougies d'une minute de Kraken : { début: [ouverture, clôture] } (la bougie en cours est écartée). */
export async function bougiesKraken(paire, depuis) {
  const d = await lireJson(`https://api.kraken.com/0/public/OHLC?pair=${paire}&interval=1&since=${depuis}`);
  const fin = Number(d.result?.last ?? 0), out = {};
  for (const [k, v] of Object.entries(d.result ?? {})) {
    if (k !== "last") for (const b of v) if (Number(b[0]) <= fin) out[b[0]] = [Number(b[1]), Number(b[4])];
  }
  return out;
}

// --- collectes de marché, jamais bloquantes ------------------------------------------------------------------

const TITRES = ["NVDA", "SNDK", "EWY", "AMD", "MU", "NBIS", "DRAM", "SOXL", "SKHX", "GOOGL"];
const HIP3 = [...TITRES.map((t) => `io:${t}`), "para:IREN", "para:UNITREE", ...TITRES.map((t) => `xyz:${t}`), "xyz:IREN", "xyz:UNITREE"];
const PAIRES = {
  XBTUSD: "XXBTZUSD", ETHUSD: "XETHZUSD", SOLUSD: "SOLUSD", XRPUSD: "XXRPZUSD", ADAUSD: "ADAUSD", XDGUSD: "XDGUSD", LTCUSD: "XLTCZUSD",
  DOTUSD: "DOTUSD", LINKUSD: "LINKUSD", AVAXUSD: "AVAXUSD", BCHUSD: "BCHUSD", XLMUSD: "XXLMZUSD", ATOMUSD: "ATOMUSD", UNIUSD: "UNIUSD",
  TRXUSD: "TRXUSD", SUIUSD: "SUIUSD", ZECUSD: "XZECZUSD", XMRUSD: "XXMRZUSD", ETCUSD: "XETCZUSD", NEARUSD: "NEARUSD", AAVEUSD: "AAVEUSD",
  FILUSD: "FILUSD", ALGOUSD: "ALGOUSD", PEPEUSD: "PEPEUSD", SHIBUSD: "SHIBUSD", HYPEUSD: "HYPEUSD", TONUSD: "TONUSD", APTUSD: "APTUSD",
  ARBUSD: "ARBUSD", OPUSD: "OPUSD", INJUSD: "INJUSD", SEIUSD: "SEIUSD", TAOUSD: "TAOUSD", HBARUSD: "HBARUSD", ONDOUSD: "ONDOUSD",
  WIFUSD: "WIFUSD", BONKUSD: "BONKUSD", RENDERUSD: "RENDERUSD", FETUSD: "FETUSD", ENAUSD: "ENAUSD",
};
export const COLLECTES = { HIP3, PAIRES };
const BAISSE_SUIVI = -10, BAISSE_CARNET = -15, BAISSE_FORTE = -20, SUIVI_APRES_H = 72, CARNETS_MAX = 12;
const NIVEAU = 1 + BAISSE_FORTE / 100;

/** Meilleur achat et meilleure vente des marchés d'actions suivis sur Hyperliquid. */
export async function hip3() {
  const lus = await Promise.all(HIP3.map(async (marche) => {
    try {
      const d = await lireJson("https://api.hyperliquid.xyz/info", { corps: { type: "l2Book", coin: marche }, delai: 10000 });
      const a = d.levels[0][0] ?? {}, v = d.levels[1][0] ?? {};
      return [marche, a.px ?? "", a.sz ?? "", v.px ?? "", v.sz ?? ""];
    } catch { return null; }
  }));
  return lus.filter(Boolean);
}

/** Python : f"{x:.8g}". */
function g8(x) {
  if (x === 0) return "0";
  const e = Math.floor(Math.log10(Math.abs(Number(x.toPrecision(8)))));
  if (e < -4 || e >= 8) {
    const [m, exp] = x.toExponential(7).split("e");
    return `${m.replace(/\.?0+$/, "")}e${exp[0]}${exp.slice(1).padStart(2, "0")}`;
  }
  const s = x.toFixed(Math.max(0, 7 - e));
  return s.includes(".") ? s.replace(/\.?0+$/, "") : s;
}

async function carnetKraken(paire, cle, dernier, niveau) {
  const d = await lireJson(`https://api.kraken.com/0/public/Depth?pair=${paire}&count=500`);
  const c = d.result[cle] ?? Object.values(d.result)[0];
  const achats = c.bids.map((x) => [Number(x[0]), Number(x[1])]), ventes = c.asks.map((x) => [Number(x[0]), Number(x[1])]);
  if (!achats.length || !ventes.length) return null;
  const plancher = niveau * 0.99, somme = (l) => Math.round(l.reduce((s, [p, q]) => s + p * q, 0));
  return [paire, dernier, g8(niveau), String(achats[0][0]), String(ventes[0][0]), String(somme(achats.filter(([p]) => p >= niveau))),
    String(somme(achats.filter(([p]) => plancher <= p && p < niveau))), String(somme(ventes.filter(([p]) => p <= ventes[0][0] * 1.01))),
    String(achats.length), achats[achats.length - 1][0] <= plancher ? "oui" : "non"];
}

/** Écart, volume et carnet des paires Kraken en forte baisse. `etat` = { suivi_jusqu, volumes }, modifié sur place. */
export async function chutes(t, etat) {
  const jour = new Date(t * 1000).toISOString().slice(0, 10);
  const suivi = (etat.suivi_jusqu ??= {}), volumes = (etat.volumes ??= {});
  const d = await lireJson("https://api.kraken.com/0/public/Ticker?pair=" + Object.keys(PAIRES).join(",") + minuteEnPlus(), { delai: 15000 });
  const lignes = [], aSonder = [];
  for (const [paire, cle] of Object.entries(PAIRES)) {
    const x = d.result?.[cle] ?? d.result?.[paire];
    if (!x) continue;
    const dernier = Number(x.c[0]), ouverture = Number(x.o), bas = Number(x.l[0]);
    if (!(ouverture > 0)) continue;
    const baisse = (dernier / ouverture - 1) * 100;
    if ((bas / ouverture - 1) * 100 <= BAISSE_FORTE && (suivi[paire] ?? 0) < t + (SUIVI_APRES_H - 1) * 3600) suivi[paire] = t + SUIVI_APRES_H * 3600;
    const volJour = Number(x.v[0]), avant = volumes[paire];
    if (baisse <= BAISSE_SUIVI || (suivi[paire] ?? 0) > t) {
      const volMinute = avant && avant[0] === jour && volJour >= avant[1] ? g8(volJour - avant[1]) : "";
      const achat = Number(x.b[0]), vente = Number(x.a[0]);
      lignes.push([paire, x.c[0], x.b[0], x.b[2], x.a[0], x.a[2], ((vente - achat) / ((vente + achat) / 2) * 10000).toFixed(2),
        x.v[0], volMinute, x.o, x.l[0], baisse.toFixed(2)]);
      volumes[paire] = [jour, volJour];
    } else delete volumes[paire];
    if (baisse <= BAISSE_CARNET) aSonder.push([baisse, paire, cle, x.c[0], ouverture * NIVEAU]);
  }
  const carnets = [];
  for (const [, paire, cle, dernier, niveau] of aSonder.sort((x, y) => x[0] - y[0]).slice(0, CARNETS_MAX)) {
    try {
      const l = await carnetKraken(paire, cle, dernier, niveau);
      if (l) carnets.push(l);
    } catch { /* carnet illisible cette minute : le suivant */ }
  }
  for (const p of Object.keys(suivi)) if (suivi[p] <= t) delete suivi[p];
  return { lignes, carnets };
}

export { fmt };
