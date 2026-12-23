// Relevés de marché : mêmes calculs et mêmes lignes que ../../flux/collecter.py (format en tête de ce fichier).
// Différences : BTC et ETH seulement, sans Binance ni Kraken (ils ne répondent pas à Cloudflare), et chaque carnet porte
// `s`, l'heure donnée par la place (secondes). Un carnet plus vieux que AGE_MAX_S vient d'une mémoire du réseau : il est jeté.

export const ACTIFS = ["BTC", "ETH"], SEUILS = [0.001, 0.005, 0.01, 0.02], AGE_MAX_S = 5;
const HL = "https://api.hyperliquid.xyz/info";
const CIBLES = [0.8, 0.9, 0.95, 1, 1.05, 1.1, 1.2];
const MOIS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(" ");

export async function lire(url, corps, delai = 12000) {
  const r = await fetch(url, {
    method: corps === undefined ? "GET" : "POST", cache: "no-store", signal: AbortSignal.timeout(delai),
    headers: { "User-Agent": "lecteur/1.0", "Content-Type": "application/json" }, body: corps === undefined ? undefined : JSON.stringify(corps),
  });
  if (!r.ok) {
    await r.body?.cancel();
    throw new Error(`répond ${r.status}`);
  }
  return r.json();
}

/** Résumé d'un carnet. `achats`, `ventes` : [[prix, quantité], ...] dans n'importe quel ordre. */
export function profondeur(achats, ventes) {
  const nombres = (l) => l.map(([p, q]) => [Number(p), Number(q)]);
  const A = nombres(achats).sort((x, y) => y[0] - x[0]), V = nombres(ventes).sort((x, y) => x[0] - y[0]);
  const b = A[0][0], a = V[0][0], m = (a + b) / 2, da = [], dv = [];
  const somme = (l, garde) => { let s = 0; for (const [p, q] of l) { if (!garde(p)) break; s += p * q; } return Math.round(s); };
  for (const s of SEUILS) {
    da.push(A.at(-1)[0] <= m * (1 - s) ? somme(A, (p) => p >= m * (1 - s)) : null);
    dv.push(V.at(-1)[0] >= m * (1 + s) ? somme(V, (p) => p <= m * (1 + s)) : null);
  }
  return { achat: b, vente: a, d_achat: da, d_vente: dv };
}

async function okx(a, suffixe = "", valeur = 1) {
  const d = (await lire(`https://www.okx.com/api/v5/market/books?instId=${a}-USDT${suffixe}&sz=400`)).data[0];
  const cote = (l) => l.map((x) => [x[0], Number(x[1]) * valeur]);
  return [cote(d.bids), cote(d.asks), Number(d.ts) / 1000];
}
/** Chaque place rend [achats, ventes, heure de la place en secondes]. */
export const PLACES = {
  coinbase: async (a) => {
    const d = await lire(`https://api.exchange.coinbase.com/products/${a}-USD/book?level=2`);
    return [d.bids, d.asks, Date.parse(d.time) / 1000];
  },
  bitstamp: async (a) => {
    const d = await lire(`https://www.bitstamp.net/api/v2/order_book/${a.toLowerCase()}usd/`);
    return [d.bids, d.asks, Number(d.microtimestamp) / 1e6];
  },
  okx: (a) => okx(a),
  okx_contrat: (a) => okx(a, "-SWAP", { BTC: 0.01, ETH: 0.1 }[a]),       // taille d'un contrat OKX, en jetons
  hyperliquid: async (a) => {                                             // 20 niveaux arrondis à 4 chiffres
    const d = await lire(HL, { type: "l2Book", coin: a, nSigFigs: 4 });
    return [...d.levels.map((l) => l.map((x) => [x.px, x.sz])), Number(d.time) / 1000];
  },
};

export async function carnet(place, actif) {
  const [achats, ventes, s] = await PLACES[place](actif), age = Date.now() / 1000 - s;
  if (!(age <= AGE_MAX_S)) throw new Error(`réponse vieille de ${Math.round(age)} s`);
  return [{ g: "carnet", p: place, a: actif, ...profondeur(achats, ventes), s: Math.round(s * 1000) / 1000 }];
}

export async function contrats() {
  const [meta, ctx] = await lire(HL, { type: "metaAndAssetCtxs" });
  const l = meta.universe.map((u, i) => [u.name, ctx[i]]).sort((x, y) => Number(y[1].dayNtlVlm) - Number(x[1].dayNtlVlm)).slice(0, 40);
  return [{ g: "contrats", x: Object.fromEntries(l.map(([n, c]) =>
    [n, [Number(c.markPx), Number(c.funding), Number(c.openInterest), Number(c.premium ?? 0), Math.round(Number(c.dayNtlVlm))]])) }];
}

/** `vues` = { actif: heure de la dernière position forcée connue }, modifié sur place. */
export async function liquidations(actif, vues) {
  const d = await lire(`https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly=${actif}-USDT&state=filled&limit=100`);
  const x = d.data.flatMap((b) => b.details).filter((o) => Number(o.ts) > (vues[actif] ?? 0))
    .map((o) => [Number(o.ts), o.posSide, Number(o.bkPx), Number(o.sz)]).sort((p, q) => p[0] - q[0]);
  if (!x.length) return [];
  vues[actif] = x.at(-1)[0];
  return [{ g: "liquidations", a: actif, x }];
}

const arrondi = (x, n) => Number(x.toFixed(n));
/** « 26MAR27 » : jours jusqu'à 8 h UTC ce jour-là. */
export const joursRestants = (e, t) =>
  (Date.UTC(2000 + Number(e.slice(-2)), MOIS.indexOf(e.slice(-5, -2)), Number(e.slice(0, -5)), 8) / 1000 - t) / 86400;

/** Par échéance : volatilité des options hors de la monnaie la plus proche de chaque prix relatif, encours, volumes [C, P]. */
export function resumeOptions(liste, t) {
  const ech = new Map();
  for (const o of liste) {
    const [, e, k, sens] = o.instrument_name.split("-"), s = o.underlying_price;
    if (!s || !o.mark_iv) continue;
    if (!ech.has(e)) ech.set(e, { iv: {}, oi: { C: 0, P: 0 }, vol: { C: 0, P: 0 } });
    const r = ech.get(e), m = Number(k) / s;
    r.oi[sens] += o.open_interest || 0;
    r.vol[sens] += o.volume || 0;
    if ((sens === "C") !== (m >= 1)) continue;
    for (const c of CIBLES) {
      const ecart = Math.abs(Math.log(m / c));
      if (ecart < 0.03 && ecart < (r.iv[c]?.[0] ?? 1)) r.iv[c] = [ecart, o.mark_iv];
    }
  }
  const sortie = [];
  for (const [e, r] of ech) {
    const j = joursRestants(e, t), iv = {};
    for (const c of CIBLES) if (r.iv[c]) iv[c === 1 ? "1.0" : String(c)] = r.iv[c][1];
    if (j > 0 && j <= 200) sortie.push({ j: arrondi(j, 2), iv, oi: ["C", "P"].map((s) => arrondi(r.oi[s], 1)), vol: ["C", "P"].map((s) => arrondi(r.vol[s], 1)) });
  }
  return sortie.sort((x, y) => x.j - y.j);
}

export async function options(actif) {
  const d = await lire(`https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=${actif}&kind=option`, undefined, 25000);
  return [{ g: "options", a: actif, x: resumeOptions(d.result, Date.now() / 1000) }];
}

/** Comptes suivis : 20 octets chacun, à la suite, en base64 (secrets COMPTES_*, refaits chaque jour par comptes.py). */
export function adresses(texte) {
  const o = Uint8Array.from(atob(texte ?? ""), (c) => c.charCodeAt(0)), out = [];
  for (let i = 0; i + 20 <= o.length; i += 20) out.push("0x" + [...o.subarray(i, i + 20)].map((x) => x.toString(16).padStart(2, "0")).join(""));
  return out;
}

/** Ajoute les positions d'un compte au total de son groupe { lus, x: { jeton: [achat $, vente $, nb, nb] } }. */
export async function compte(adresse, total) {
  const d = await lire(HL, { type: "clearinghouseState", user: adresse });
  total.lus++;
  for (const { position: p } of d.assetPositions) {
    const r = (total.x[p.coin] ??= [0, 0, 0, 0]), i = Number(p.szi) > 0 ? 0 : 1;
    r[i] += Math.round(Number(p.positionValue));
    r[i + 2]++;
  }
}
export const lignePortefeuilles = (groupe, { lus, x }) => ({
  g: "portefeuilles", groupe, lus, x: Object.fromEntries(Object.entries(x).sort((p, q) => q[1][0] + q[1][1] - p[1][0] - p[1][1]).slice(0, 40)),
});
