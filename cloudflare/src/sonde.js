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

export default {
  async fetch(requete) {
    if (new URL(requete.url).pathname !== "/mesure") return new Response("Sonde.\n");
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
    return Response.json({ heure: new Date().toISOString(), lieu: requete.cf?.colo ?? null, mesures });
  },
};
