// Sonde : les sites de prix répondent-ils bien depuis le réseau de Cloudflare ? À mettre en ligne pour un essai court
// (sonde.jsonc), avant de lui confier la surveillance. Chaque visite interroge toutes les sources une fois.
import { chutes, hip3, relever } from "./sources.js";

async function mesurer(nom, action) {
  const debut = Date.now();
  try {
    return { nom, ok: true, ...(await action()), duree_ms: Date.now() - debut };
  } catch (e) {
    return { nom, ok: false, erreur: e.message, duree_ms: Date.now() - debut };
  }
}

/** Kraken de plusieurs façons : statut, mémoire du réseau et prix rendu, pour choisir celle qui donne le prix de la minute. */
async function facons() {
  const T = "https://api.kraken.com/0/public/Ticker?pair=XBTUSD", m = Math.floor(Date.now() / 60000);
  const lire = async (nom, url, init = {}) => {
    try {
      const r = await fetch(url, { headers: { "User-Agent": "lecteur/1.0" }, signal: AbortSignal.timeout(8000), ...init });
      const texte = await r.text();
      return [nom, r.status, r.headers.get("cf-cache-status"), r.headers.get("age"), texte.match(/"(?:c":\[|last(?:Price)?":|price":|last_trade_price":)"?([\d.]+)/)?.[1] ?? texte.slice(0, 90)];
    } catch (e) { return [nom, e.message]; }
  };
  const flux = async () => {
    try {
      const w = (await fetch("https://ws.kraken.com/v2", { headers: { Upgrade: "websocket" } })).webSocket;
      if (!w) return ["flux", "refusé"];
      w.accept();
      return await new Promise((fini) => {
        setTimeout(() => fini(["flux", "muet"]), 8000);
        w.addEventListener("message", (x) => { const d = JSON.parse(x.data); if (d.channel === "ticker") { w.close(); fini(["flux", 200, null, null, String(d.data[0].last)]); } });
        w.send(JSON.stringify({ method: "subscribe", params: { channel: "ticker", symbol: ["BTC/USD"] } }));
      });
    } catch (e) { return ["flux", e.message]; }
  };
  return Promise.all([
    lire("simple", T), lire("sans mémoire", T, { cache: "no-store" }), lire("minute", `${T}&t=${m}`),
    lire("envoi", "https://api.kraken.com/0/public/Ticker", { method: "POST", body: "pair=XBTUSD", headers: { "User-Agent": "lecteur/1.0", "Content-Type": "application/x-www-form-urlencoded" } }),
    lire("bougies", `https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=1&since=${m * 60 - 120}`),
    lire("futures", "https://futures.kraken.com/derivatives/api/v3/tickers/PF_XBTUSD"), flux(),
    lire("Coinbase", "https://api.exchange.coinbase.com/products/BTC-USD/ticker"), lire("Bitstamp", "https://www.bitstamp.net/api/v2/ticker/btcusd/"),
    lire("Gemini", "https://api.gemini.com/v1/pubticker/btcusd"), lire("Bitfinex", "https://api-pub.bitfinex.com/v2/ticker/tBTCUSD"),
    lire("KuCoin", "https://api.kucoin.com/api/v1/market/orderbook/level1?symbol=BTC-USDT"), lire("Gate", "https://api.gateio.ws/api/v4/spot/tickers?currency_pair=BTC_USDT"),
    lire("Bybit", "https://api.bybit.com/v5/market/tickers?category=spot&symbol=BTCUSDT"), lire("Hyperliquid", "https://api.hyperliquid.xyz/info", { method: "POST", body: '{"type":"allMids"}', headers: { "Content-Type": "application/json" } }),
  ]);
}

async function toutMesurer(lieu) {
  const etat = {}, t = Math.floor(Date.now() / 60000) * 60;
  const mesures = [
    await mesurer("prix", async () => {
      const { prix, okx, controle, secours, soucis } = await relever(null);
      return { prix, okx: Object.keys(okx).length, controle: controle[0], secours, soucis };
    }),
    await mesurer("actions Hyperliquid", async () => ({ lus: (await hip3()).length })),
    await mesurer("baisses Kraken", async () => { const r = await chutes(t, etat); return { suivies: r.lignes.length }; }),
    await mesurer("ntfy", async () => ({ statut: (await fetch("https://ntfy.sh/v1/health")).status })),
    await mesurer("GitHub", async () => ({ statut: (await fetch("https://api.github.com/zen", { headers: { "User-Agent": "lecteur/1.0" } })).status })),
  ];
  return { heure: new Date().toISOString(), lieu, mesures };
}

export default {
  // Chaque minute : le résultat va dans le journal du programme (wrangler tail).
  async scheduled() {
    console.log(JSON.stringify(await facons()));
    console.log(JSON.stringify(await toutMesurer(null)));
  },
  async fetch(requete) {
    if (new URL(requete.url).pathname !== "/mesure") return new Response("Sonde.\n");
    return Response.json(await toutMesurer(requete.cf?.colo ?? null));
  },
};
