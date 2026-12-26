// Lecture des prix publics depuis Cloudflare : mêmes règles que ../../surveiller.py, avec Bitstamp à la place de Kraken.
// Essai du 22/12/2026 : depuis Cloudflare, Kraken ne donne que des réponses déjà en mémoire (une minute de retard, ou
// l'erreur 526) ; Bitstamp répond en direct, en dollars, pour huit actifs sur dix. Les relevés propres à Kraken (fortes
// baisses et carnets, ../../collectes.py) restent donc sur GitHub.

import { ECART_CONFIRMATION, STABLES } from "./alertes.js";

export const ACTIFS = ["BTC", "ETH", "SOL", "BNB", "XRP", "HYPE", "JUP", "JLP", "USDC", "USDT"];
/** Actifs lus sur Bitstamp, en dollars. Le JUP vient de Jupiter : presque rien ne s'échange sur Bitstamp (4 % d'écart le 23/12/2026). */
export const BITSTAMP = ["BTC", "ETH", "SOL", "BNB", "XRP", "HYPE", "USDC", "USDT"];
const OKX = {
  BTC: "BTC-USDT", ETH: "ETH-USDT", SOL: "SOL-USDT", BNB: "BNB-USDT", XRP: "XRP-USDT",
  HYPE: "HYPE-USDT", JUP: "JUP-USDT", USDC: "USDC-USDT", USDT: "USDT-USD",
};
export const ACTIFS_OKX = Object.keys(OKX);
const JLP_MINT = "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4", JUP_MINT = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN";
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

/** Dernier prix échangé, ramené entre le meilleur achat et la meilleure vente du moment. */
function prixDuMoment(t) {
  const dernier = Number(t.last), achat = Number(t.bid), vente = Number(t.ask);
  return achat > 0 && achat <= vente ? Math.min(Math.max(dernier, achat), vente) : dernier;
}

async function releverBitstamp() {
  const d = await lireJson("https://www.bitstamp.net/api/v2/ticker/"), out = {};
  for (const x of d) {
    const [a, devise] = x.pair.split("/");
    if (devise === "USD" && BITSTAMP.includes(a) && Number(x.last) > 0) out[a] = prixDuMoment(x);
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

/** Prix du milieu des trois sources, pour les actifs où les deux premières diffèrent de plus de 1 % : une plateforme figée
 *  en plein krach ne doit pas bloquer l'alerte (même règle que departager() de surveiller.py). */
export function departager(prix, okx, hyper, secours) {
  const out = {};
  for (const [a, v] of Object.entries(prix)) {
    if (STABLES.includes(a) || secours.includes(a) || !okx[a] || !hyper[a]) continue;
    if (Math.abs(v / okx[a] - 1) * 100 > ECART_CONFIRMATION) out[a] = [v, okx[a], hyper[a]].sort((x, y) => x - y)[1];
  }
  return out;
}

const JLP_SANS_AVIS_MAX = 5;   // comme surveiller.py : au cinquième relevé sans avis de CoinGecko, le prix de Jupiter est cru

/** Une minute de prix : { prix, okx, controle, secours, soucis, departages, sansAvis }. `controle` est la deuxième source
 *  disponible (OKX, sinon Hyperliquid) ; `dernierJlp` sert à écarter un prix Jupiter aberrant, `sansAvis` compte les relevés
 *  de suite où CoinGecko n'a pas pu le juger. */
export async function relever(dernierJlp, sansAvis = 0) {
  const soucis = [];
  const essai = (nom, promesse) => promesse.catch((e) => { soucis.push(`${nom} : ${e.message}`); return null; });
  const [bitstamp, okxBrut, hyper, jup] = await Promise.all([
    essai("Bitstamp", releverBitstamp()), essai("OKX", releverOkx()), essai("Hyperliquid", releverHyperliquid()),
    essai("Jupiter", lireJson(`https://lite-api.jup.ag/price/v3?ids=${JLP_MINT},${JUP_MINT}`)),
  ]);
  const prix = { ...bitstamp }, secours = [], prixJup = Number(jup?.[JUP_MINT]?.usdPrice);
  if (prixJup > 0) prix.JUP = prixJup;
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
    if (douteux) {
      sansAvis = usd("JLP") ? 0 : sansAvis + 1;
      const contredit = usd("JLP") && Math.abs(jlp / usd("JLP") - 1) > 0.02;
      if (contredit || (sansAvis && sansAvis < JLP_SANS_AVIS_MAX)) { jlp = null; soucis.push("JLP Jupiter écarté"); }
    }
    for (const a of manquants) if (usd(a)) prix[a] = usd(a);
  }
  if (jlp) { prix.JLP = jlp; sansAvis = 0; }
  return {
    prix, okx, controle: okxBrut ? ["OKX", okx] : ["Hyperliquid", hyper ?? {}], secours, soucis,
    departages: departager(prix, okx, hyper ?? {}, secours), sansAvis,
  };
}

const bougies = async (a, pas, depuis, nombre) =>
  (await lireJson(`https://www.bitstamp.net/api/v2/ohlc/${a.toLowerCase()}usd/?step=${pas}&limit=${nombre}&start=${depuis}`)).data?.ohlc ?? [];

/** Clôture de la veille (journée UTC) sur Bitstamp, pour le candidat B du fil Trading. */
export async function cloturesVeille(t) {
  const hier = (Math.floor(t / 86400) - 1) * 86400, out = {};
  await Promise.all(BITSTAMP.filter((a) => !a.startsWith("USD")).map(async (a) => {
    try {
      for (const b of await bougies(a, 86400, hier, 1)) if (Number(b.timestamp) === hier) out[a] = Number(b.close);
    } catch { /* actif sans clôture ce jour-là : simplement pas surveillé pour cette règle */ }
  }));
  return out;
}

/** Bougies d'une minute de Bitstamp : { début: [ouverture, clôture] }, sans celle en cours ni les minutes sans échange. */
export async function bougiesMinute(a, depuis) {
  const enCours = Math.floor(Date.now() / 60000) * 60, out = {};
  for (const b of await bougies(a, 60, depuis, 1000)) {
    if (Number(b.timestamp) < enCours && Number(b.volume) > 0) out[b.timestamp] = [Number(b.open), Number(b.close)];
  }
  return out;
}

// --- collectes de marché, jamais bloquantes ------------------------------------------------------------------

const TITRES = ["NVDA", "SNDK", "EWY", "AMD", "MU", "NBIS", "DRAM", "SOXL", "SKHX", "GOOGL"];
const HIP3 = [...TITRES.map((t) => `io:${t}`), "para:IREN", "para:UNITREE", ...TITRES.map((t) => `xyz:${t}`), "xyz:IREN", "xyz:UNITREE"];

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
