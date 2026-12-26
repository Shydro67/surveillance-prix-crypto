// Relevé continu du marché sur Cloudflare (offre gratuite) : carnets, contrats, liquidations, gros comptes.
//
// Un objet durable, « Flux », se réveille chaque minute, garde les lignes dans sa base SQLite, puis enregistre chaque heure
// finie dans la branche BRANCHE du dépôt : AAAA-MM-JJ/HH.jsonl.gz, lisible par outils/flux.py comme le relevé GitHub.
// Chaque réveil a droit à 50 appels : les 200 comptes suivis sont donc lus en 7 minutes, et l'enregistrement a son réveil.
// Aucune adresse n'est enregistrée ni affichée. Secrets : JETON_GITHUB, COMPTES_GAGNANTS, COMPTES_PERDANTS.
import { DurableObject } from "cloudflare:workers";
import { appel } from "../../cloudflare/src/github.js";
import { ACTIFS, PLACES, adresses, carnet, compte, contrats, lignePortefeuilles, liquidations } from "./releves.js";

const DECALAGE_MS = 1000, PAR_MINUTE = 30, GARDE_H = 72;
const heureDe = (t) => new Date(t * 1000).toISOString().slice(0, 13).replace("T", "/");     // AAAA-MM-JJ/HH
const AUTEUR = { name: "surveillance-prix", email: "41898282+github-actions[bot]@users.noreply.github.com" };

async function compresser(texte) {
  const flux = new Blob([texte]).stream().pipeThrough(new CompressionStream("gzip"));
  const o = new Uint8Array(await new Response(flux).arrayBuffer());
  let s = "";
  for (let i = 0; i < o.length; i += 32768) s += String.fromCharCode(...o.subarray(i, i + 32768));
  return btoa(s);
}

export class Flux extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS lignes (n INTEGER PRIMARY KEY, heure TEXT NOT NULL, texte TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS par_heure ON lignes (heure);
      CREATE TABLE IF NOT EXISTS memoire (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL) WITHOUT ROWID;`);
  }
  lire() {
    const l = this.sql.exec("SELECT valeur FROM memoire WHERE cle = 'etat'").toArray()[0];
    const etat = l ? JSON.parse(l.valeur) : { minute: 0, vues: {}, tour: null };
    if (!etat.publiee) {                                       // avant le 26/12/2026, une ligne « publiee AAAA-MM-JJ/HH » par heure
      etat.publiee = this.sql.exec("SELECT max(cle) AS c FROM memoire WHERE cle LIKE 'publiee %'").toArray()[0]?.c?.slice(8) ?? "0";
    }
    return etat;
  }
  ecrire(etat) { this.sql.exec("INSERT INTO memoire VALUES ('etat', ?) ON CONFLICT (cle) DO UPDATE SET valeur = excluded.valeur", JSON.stringify(etat)); }

  async veiller() {
    const alarme = await this.ctx.storage.getAlarm();
    if (alarme === null || alarme < Date.now() - 90000) await this.ctx.storage.setAlarm(Date.now());
  }

  async alarm() {
    const t = Math.floor(Date.now() / 60000) * 60, suivante = (t + 60) * 1000 + DECALAGE_MS;
    await this.ctx.storage.setAlarm(suivante);                 // d'abord la suite : une erreur n'arrête jamais le relevé
    const etat = this.lire();
    if (t > etat.minute) {
      etat.minute = t;
      const lignes = await this.minute(t, etat);
      const parHeure = Map.groupBy(lignes, (l) => heureDe(l.t));
      for (const [h, ls] of parHeure) this.sql.exec("INSERT INTO lignes (heure, texte) VALUES (?, ?)", h, ls.map((l) => JSON.stringify(l) + "\n").join(""));
      this.ecrire(etat);
      if (this.aPublier(t, etat) && Date.now() + 8000 < suivante) await this.ctx.storage.setAlarm(Date.now() + 2000);
      return;
    }
    const heure = this.aPublier(t, etat);
    if (!heure) return;
    try {
      await this.publier(heure);
      etat.publiee = heure;
      this.ecrire(etat);
      this.sql.exec("DELETE FROM lignes WHERE heure < ?", heureDe(t - GARDE_H * 3600));
    } catch (e) { console.log(`Enregistrement de ${heure} : ${e.message}`); }        // nouvel essai à la minute suivante
  }

  /** Première heure finie et pas encore enregistrée (les lignes tardives ont deux minutes pour arriver).
   *  Appelée chaque minute : elle ne doit lire qu'une ligne (offre gratuite : 5 millions de lignes lues par jour pour tout le compte). */
  aPublier(t, etat) {
    return this.sql.exec("SELECT heure AS h FROM lignes WHERE heure > ? AND heure < ? ORDER BY heure LIMIT 1", etat.publiee, heureDe(t - 120)).toArray()[0]?.h;
  }

  async minute(t, etat) {
    const m = Math.floor(t / 60) % 60, lignes = [], attente = [];
    const faire = (quoi, promesse) => attente.push(promesse.then(
      (ls) => lignes.push(...ls.map((l) => ({ t: Math.round(Date.now() / 100) / 10, ...l }))),
      (e) => lignes.push({ t: Math.round(Date.now() / 100) / 10, g: "panne", quoi, erreur: String(e.message).slice(0, 120) })));
    for (const p of Object.keys(PLACES)) for (const a of ACTIFS) faire(`carnet ${p} ${a}`, carnet(p, a));
    await Promise.all(attente);                                // les carnets d'abord, au plus près de la minute pleine
    for (const a of ACTIFS) faire(`liquidations ${a}`, liquidations(a, etat.vues));
    if (m % 5 === 0) faire("contrats", contrats());
    if (m % 15 === 2) etat.tour = { fait: 0, gagnants: { lus: 0, x: {} }, perdants: { lus: 0, x: {} } };
    else if (etat.tour) faire("portefeuilles", this.portefeuilles(etat));
    await Promise.all(attente);
    return lignes;
  }

  /** Lit les 30 comptes suivants ; rend les deux totaux quand tous sont lus. */
  async portefeuilles(etat) {
    const tour = etat.tour;
    const tous = ["gagnants", "perdants"].flatMap((g) => adresses(this.env[`COMPTES_${g.toUpperCase()}`]).map((a) => [g, a]));
    if (!tous.length) { etat.tour = null; throw new Error("liste des comptes absente"); }
    const lot = tous.slice(tour.fait, tour.fait + PAR_MINUTE);
    await Promise.all(lot.map(([g, a]) => compte(a, tour[g]).catch(() => {})));       // un compte illisible manque dans « lus »
    tour.fait += lot.length;
    if (tour.fait < tous.length) return [];
    etat.tour = null;
    return ["gagnants", "perdants"].map((g) => lignePortefeuilles(g, tour[g]));
  }

  async publier(heure) {
    const texte = this.sql.exec("SELECT texte FROM lignes WHERE heure = ? ORDER BY n", heure).toArray().map((l) => l.texte).join("");
    const branche = `/git/refs/heads/${this.env.BRANCHE}`, poster = (chemin, corps) => appel(this.env, chemin, { methode: "POST", corps });
    let tete = null;
    try {
      tete = (await appel(this.env, `/git/ref/heads/${this.env.BRANCHE}`)).object.sha;
    } catch (e) { if (e.statut !== 404) throw e; }             // premier enregistrement : la branche n'existe pas encore
    const blob = await poster("/git/blobs", { content: await compresser(texte), encoding: "base64" });
    const base = tete && (await appel(this.env, `/git/commits/${tete}`)).tree.sha;
    const arbre = await poster("/git/trees", { ...(base ? { base_tree: base } : {}), tree: [{ path: `${heure}.jsonl.gz`, mode: "100644", type: "blob", sha: blob.sha }] });
    const commit = await poster("/git/commits", { message: `Flux ${heure.replace("/", " ")} h`, tree: arbre.sha, parents: tete ? [tete] : [], author: AUTEUR });
    if (tete) await appel(this.env, branche, { methode: "PATCH", corps: { sha: commit.sha, force: false } });
    else await poster("/git/refs", { ref: `refs/heads/${this.env.BRANCHE}`, sha: commit.sha });
  }
}

export default {
  async scheduled(_evenement, env) {
    await env.FLUX.get(env.FLUX.idFromName("principal"), { locationHint: "enam" }).veiller();
  },
};
