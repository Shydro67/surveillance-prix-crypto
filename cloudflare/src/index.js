// Surveillance des prix à la minute sur Cloudflare (offre gratuite), à la place de la boucle GitHub Actions.
//
// Un objet durable, « Veilleur », se réveille 3 s après chaque minute pleine : il lit les prix, cherche les alertes
// (alertes.js), prévient le téléphone (ntfy), range la minute dans sa base SQLite, puis enregistre chaque heure les
// fichiers du jour dans le dépôt GitHub, sous la même forme qu'avant. Un déclencheur chaque minute le relance s'il
// s'était arrêté. Aucune adresse publique : sa santé est dans etat_veilleur.json, enregistré avec le reste.
//
// Réglages (wrangler.jsonc) : DEPOT, BOITE_PR, EN_SERVICE. « oui » : alertes envoyées, fichiers dans donnees/.
//   Sinon c'est un essai à côté de l'ancien relevé : aucune alerte, fichiers dans essai/.
// Secrets : NTFY_TOPIC, NTFY_TOKEN, JETON_GITHUB (Contents et Pull requests en écriture sur ce seul dépôt),
//   PALIERS (facultatif, même forme que pour surveiller.py).
import { DurableObject } from "cloudflare:workers";
import contexte from "../../contexte_alertes.json";
import { Vigie, fmt, message } from "./alertes.js";
import { publier, relayer, reveiller } from "./github.js";
import { ACTIFS, ACTIFS_OKX, BITSTAMP, bougiesMinute, cloturesVeille, hip3, lireJson, relever } from "./sources.js";

const DECALAGE_MS = 3000;            // le relevé d'une minute part 3 s après la minute pleine
const MARGE_REARMEMENT = 0.005;      // un palier se réarme quand le prix repasse 0,5 % de l'autre côté
const GARDE_J = 40;                  // durée de garde des minutes dans la base (le dépôt garde tout)
const RATTRAPAGE_S = 11 * 3600;      // Bitstamp rend au plus 1000 bougies d'une minute par demande
const JLP = "solana:27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4";

const texteMinute = (t) => new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ");
const jourDe = (t) => texteMinute(t).slice(0, 10);
const debutJour = (t) => Math.floor(t / 86400) * 86400;

export class Veilleur extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS minutes (t INTEGER PRIMARY KEY, prix TEXT NOT NULL, okx TEXT);
      CREATE TABLE IF NOT EXISTS hip3 (t INTEGER PRIMARY KEY, lignes TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS alertes (n INTEGER PRIMARY KEY, t INTEGER NOT NULL, ligne TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS memoire (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL) WITHOUT ROWID;`);
  }

  get enService() { return this.env.EN_SERVICE === "oui"; }
  get dossier() { return this.enService ? "donnees" : "essai"; }
  lire() {
    const l = this.sql.exec("SELECT valeur FROM memoire WHERE cle = 'etat'").toArray()[0];
    return l ? JSON.parse(l.valeur) : { minute: 0, echecs: 0, aveugle: false, arme: {}, vu: {}, envois: [], soucis: [] };
  }
  ecrire(etat) { this.sql.exec("INSERT INTO memoire VALUES ('etat', ?) ON CONFLICT (cle) DO UPDATE SET valeur = excluded.valeur", JSON.stringify(etat)); }
  souci(etat, texte) {
    console.log(texte);
    etat.soucis = [...(etat.soucis ?? []), `${texteMinute(Date.now() / 1000)} ${texte}`].slice(-30);
  }

  /** Appelé chaque minute par le déclencheur : relance le veilleur s'il ne tourne pas. */
  async veiller() {
    const alarme = await this.ctx.storage.getAlarm();
    if (alarme === null || alarme < Date.now() - 90000) await this.ctx.storage.setAlarm(Date.now());
  }

  /** Un réveil : la minute en cours si elle n'est pas encore lue, sinon le travail en attente (rattrapage, dépôt). */
  async alarm() {
    const t = Math.floor(Date.now() / 60000) * 60, suivante = (t + 60) * 1000 + DECALAGE_MS;
    await this.ctx.storage.setAlarm(suivante);          // d'abord la suite : une erreur n'arrête jamais la surveillance
    const etat = this.lire();
    try {
      if (t > etat.minute) {
        etat.minute = t;
        await this.tour(t, etat);
      } else if (etat.a_rattraper) {
        etat.a_rattraper = false;
        await this.rattraper(t, etat);
      } else if (etat.a_publier) {
        const quoi = etat.a_publier;
        etat.a_publier = null;
        try {
          await this.enregistrer(quoi, etat);
        } catch (e) {                                   // GitHub indisponible : nouvel essai à la minute suivante
          etat.a_publier = quoi;
          throw e;
        }
      }
    } catch (e) {
      this.souci(etat, `Erreur : ${e.message}`);
      this.ecrire(etat);
      return;
    }
    this.ecrire(etat);
    // chaque travail a son propre réveil, avec ses 50 appels permis par l'offre gratuite
    if ((etat.a_rattraper || etat.a_publier) && Date.now() + 8000 < suivante) await this.ctx.storage.setAlarm(Date.now() + 2000);
  }

  async tour(t, etat) {
    if (etat.en_service !== undefined && etat.en_service !== this.enService) this.changerDeRole(etat);
    etat.en_service = this.enService;
    const essai = this.env.ESSAI_TELEPHONE;                     // un texte nouveau dans ce réglage part une fois, même hors service
    if (essai && essai !== etat.essai_telephone) {
      etat.essai_telephone = essai;
      etat.envois.push({ vers: "telephone", texte: essai, priorite: "high", depuis: Date.now(), essai: true });
    }
    const { prix, okx, controle: [nom, controle], secours, soucis, departages, sansAvis } = await relever(etat.jlp, etat.jlp_sans_avis);
    etat.jlp_sans_avis = sansAvis;
    for (const s of soucis) this.souci(etat, s);
    if (prix.JLP) etat.jlp = prix.JLP;
    const actifs = Object.keys(prix);
    if (actifs.length) {
      this.sql.exec("INSERT OR IGNORE INTO minutes VALUES (?, ?, ?)", t, JSON.stringify(ACTIFS.map((a) => (a in prix ? fmt(prix[a]) : ""))),
        Object.keys(okx).length ? JSON.stringify(ACTIFS_OKX.map((a) => (a in okx ? fmt(okx[a]) : ""))) : null);
    }
    this.panne(actifs.length, t, etat);
    this.paliers(t, prix, etat);
    await this.candidatB(t, prix, etat);

    // Mouvements anormaux : une seule notification et un seul réveil par minute
    const vigie = new Vigie(etat.vigie, contexte), nouvelles = vigie.examiner(t, prix, controle, secours, nom, "Bitstamp", departages);
    etat.vigie = vigie.etat();
    const [texte, priorite] = message(nouvelles);
    if (texte) this.telephone(etat, texte, priorite);
    for (const a of nouvelles) this.noter(t, a.genre, a.actif, fmt(a.prix), a.texte);
    const aSignaler = nouvelles.filter((a) => a.genre !== "hausse_48h").map((a) => `${a.genre} ${a.actif}`);
    if (aSignaler.length) this.fil(etat, "Nouvelle alerte : " + aSignaler.join(", ") + " (voir donnees/alertes.csv)");
    if (nouvelles.length) etat.a_publier = "Alerte " + nouvelles.map((a) => `${a.genre} ${a.actif}`).join(", ");
    await this.envoyer(t, etat);

    // Marchés d'actions de Hyperliquid, jamais bloquants
    const actions = await hip3().catch(() => []);
    if (actions.length) this.sql.exec("INSERT OR IGNORE INTO hip3 VALUES (?, ?)", t, JSON.stringify(actions));

    if (t % 3600 === 0 || !etat.heure || t - etat.heure >= 3600) {
      etat.heure = Math.floor(t / 3600) * 3600;
      etat.a_publier = `Prix ${texteMinute(etat.heure)}`;
      etat.a_rattraper = this.trous(t).length > 0;
      if (new Date(t * 1000).getUTCHours() === 3) this.purger(t);
    }
  }

  /** Fin de l'essai (ou retour à l'essai) : ce que l'essai a noté n'est pas mêlé aux vraies alertes. */
  changerDeRole(etat) {
    Object.assign(etat, { envois: [], rattrapages: [], a_publier: null });
    this.sql.exec("DELETE FROM alertes");
    if (this.enService) this.telephone(etat, "La surveillance des prix tourne maintenant chez Cloudflare.", "default");
  }

  panne(lus, t, etat) {
    if (lus < ACTIFS.length / 2) {
      if (++etat.echecs >= 10 && !etat.aveugle) {
        etat.aveugle = true;
        this.telephone(etat, "Les sources de prix ne répondent plus depuis 10 min : surveillance aveugle.", "high");
        this.noter(t, "panne", "-", "", "sources muettes 10 min");
      }
      return;
    }
    if (etat.aveugle) this.telephone(etat, "Les sources de prix répondent de nouveau.", "default");
    etat.echecs = 0;
    etat.aveugle = false;
  }

  paliers(t, prix, etat) {
    let liste = [];
    try { liste = JSON.parse(this.env.PALIERS || "[]"); } catch { this.souci(etat, "Le réglage PALIERS est illisible."); }
    for (const p of liste) {
      const v = prix[p.actif], seuil = Number(p.prix);
      if (v === undefined) continue;
      const touche = p.sens === "<=" ? v <= seuil : v >= seuil, confirme = touche && etat.vu[p.id];   // 2 relevés de suite
      etat.vu[p.id] = touche;
      if (confirme && etat.arme[p.id] !== false) {
        etat.arme[p.id] = false;
        this.telephone(etat, `PALIER ${p.id} : ${p.actif} = ${fmt(v)} $ (${p.sens} ${fmt(seuil)} $). ${p.texte ?? ""}`, p.priorite ?? "urgent");
        this.noter(t, "palier", p.actif, fmt(v), p.id);
        this.fil(etat, `Nouvelle alerte : palier ${p.actif} (voir donnees/alertes.csv)`);
        etat.a_publier = `Alerte palier ${p.id}`;
      } else if (!touche && etat.arme[p.id] === false) {
        const marge = seuil * MARGE_REARMEMENT;
        if (p.sens === "<=" ? v > seuil + marge : v < seuil - marge) etat.arme[p.id] = true;
      }
    }
  }

  /** Candidat B du fil Trading : prix <= 80 % de la clôture de la veille (sans alerte téléphone). */
  async candidatB(t, prix, etat) {
    if (etat.jour !== jourDe(t)) {
      const clotures = await cloturesVeille(t), veille = this.sql.exec("SELECT prix FROM minutes WHERE t BETWEEN ? AND ? ORDER BY t DESC LIMIT 1",
        debutJour(t) - 600, debutJour(t) - 1).toArray()[0];
      const jup = veille && Number(JSON.parse(veille.prix)[ACTIFS.indexOf("JUP")]);      // JUP : notre dernier relevé de la veille
      if (jup) clotures.JUP = jup;
      Object.assign(etat, { jour: jourDe(t), clotures, signale_b: [] });
    }
    for (const [a, c] of Object.entries(etat.clotures)) {
      if (prix[a] <= 0.8 * c && !etat.signale_b.includes(a)) {
        etat.signale_b.push(a);
        this.noter(t, "trading_b", a, fmt(prix[a]), `${a} <= 80 % de la cloture de la veille (${fmt(c)} $)`);
        this.fil(etat, `Nouvelle alerte : trading_b ${a} (voir donnees/alertes.csv)`);
        etat.a_publier = `Info trading B ${a}`;
      }
    }
  }

  // --- envois : gardés en mémoire jusqu'à ce qu'ils soient partis --------------------------------------------

  telephone(etat, texte, priorite) { etat.envois.push({ vers: "telephone", texte, priorite, depuis: Date.now() }); }
  fil(etat, texte) { etat.envois.push({ vers: "fil", texte, depuis: Date.now() }); }
  noter(t, genre, actif, prix, detail) {
    this.sql.exec("INSERT INTO alertes (t, ligne) VALUES (?, ?)", t, JSON.stringify([texteMinute(t), genre, actif, prix, detail]));
  }

  async envoyer(t, etat) {
    const restants = [];
    for (const e of etat.envois) {
      if (!this.enService && !e.essai) { this.souci(etat, `Non envoyé (essai), ${e.vers} : ${e.texte.slice(0, 80)}`); continue; }
      try {
        const par = e.vers === "fil" ? await reveiller(this.env, e.texte) : await this.prevenir(e, Date.now() - e.depuis > 90000);
        etat.partis = [...(etat.partis ?? []), `${texteMinute(Date.now() / 1000)} ${e.vers} : ${par ?? "accepté"}`].slice(-10);
      } catch (err) {
        this.souci(etat, `Envoi impossible (${e.vers}) : ${err.message}`);
        if (Date.now() - e.depuis < 2 * 3600 * 1000) restants.push(e);
      }
    }
    etat.envois = restants;
  }

  /** ntfy directement, sinon par GitHub : ntfy refuse souvent les adresses partagées de Cloudflare (429, le 23/12/2026). */
  async prevenir(e, enRetard) {
    const texte = enRetard ? `(alerte de ${new Date(e.depuis).toLocaleTimeString("fr-FR", { timeZone: "Europe/Paris", hour: "2-digit", minute: "2-digit" })}) ${e.texte}` : e.texte;
    try {
      await this.ntfy(texte, e.priorite);
      return "accepté par ntfy";
    } catch (err) {
      await relayer(this.env, `${this.dossier}/telephone.txt`, { texte, priorite: e.priorite });
      return `confié à GitHub (${err.message})`;
    }
  }

  async ntfy(texte, priorite) {
    const r = await fetch(`https://ntfy.sh/${this.env.NTFY_TOPIC}`, {
      method: "POST", signal: AbortSignal.timeout(15000),
      body: texte,
      headers: { Authorization: `Bearer ${this.env.NTFY_TOKEN}`, Title: "Argent - Prix crypto", Priority: priorite },
    });
    const suite = await r.text();
    if (!r.ok) throw new Error(`ntfy répond ${r.status} ${suite.match(/"code":(\d+)/)?.[1] ?? ""}`.trim());
  }

  // --- minutes manquantes --------------------------------------------------------------------------------------

  trous(t) {
    const debut = Math.max(t - RATTRAPAGE_S, this.sql.exec("SELECT min(t) AS t FROM minutes").one().t ?? t), fin = t - 120;
    const presents = new Set(this.sql.exec("SELECT t FROM minutes WHERE t >= ?", debut).toArray().map((l) => l.t)), out = [];
    for (let m = debut; m <= fin; m += 60) if (!presents.has(m)) out.push(m);
    return out;
  }

  /** Complète les minutes absentes avec l'ouverture des bougies de Bitstamp (JLP : DefiLlama) ; rien n'est inventé. */
  async rattraper(t, etat) {
    const trous = this.trous(t);
    if (!trous.length) return;
    const bougies = {};
    for (const a of BITSTAMP) {
      try { bougies[a] = await bougiesMinute(a, trous[0] - 660); } catch (e) { this.souci(etat, `Rattrapage ${a} : ${e.message}`); }
    }
    let ajoutees = 0;
    for (const [i, m] of trous.entries()) {
      const v = {};
      for (const [a, b] of Object.entries(bougies)) {
        if (b[m]) v[a] = b[m][0];
        else for (let recul = 60; recul < 660; recul += 60) if (b[m - recul]) { v[a] = b[m - recul][1]; break; }
      }
      if (i < 30) {
        try {
          const c = (await lireJson(`https://coins.llama.fi/prices/historical/${m + 30}/${JLP}?searchWidth=150`)).coins?.[JLP];
          if (c && Math.abs(c.timestamp - m - 30) <= 150 && c.confidence >= 0.9) v.JLP = c.price;
        } catch { /* JLP reste vide pour cette minute */ }
      }
      if (Object.keys(v).length < ACTIFS.length / 2) continue;
      this.sql.exec("INSERT OR IGNORE INTO minutes VALUES (?, ?, NULL)", m, JSON.stringify(ACTIFS.map((a) => (a in v ? fmt(v[a]) : ""))));
      ajoutees++;
    }
    if (ajoutees) {
      this.souci(etat, `Rattrapage : ${ajoutees} minute(s) ajoutée(s).`);
      etat.rattrapages = [...(etat.rattrapages ?? []), [texteMinute(t), "minutes", texteMinute(trous[0]), texteMinute(trous[trous.length - 1]),
        ajoutees, "Bitstamp bougies 1 min (ouverture) ; JLP DefiLlama"]].slice(-20);
    }
  }

  // --- dépôt GitHub --------------------------------------------------------------------------------------------

  /** Fichiers du jour (et de la veille juste après minuit), prêts à être fusionnés avec ceux du dépôt. */
  fichiers(etat) {
    const out = [], t = etat.minute, jours = t - debutJour(t) < 7200 ? [debutJour(t) - 86400, debutJour(t)] : [debutJour(t)];
    const date = ["horodatage_utc"];
    for (const j of jours) {
      const jour = jourDe(j);
      const lignes = (requete) => this.sql.exec(requete, j, j + 86400).toArray();
      const m = lignes("SELECT t, prix, okx FROM minutes WHERE t >= ? AND t < ? ORDER BY t");
      out.push({ chemin: `${this.dossier}/minutes/${jour}.csv`, entete: [...date, ...ACTIFS], lignes: m.map((l) => [texteMinute(l.t), ...JSON.parse(l.prix)]) });
      out.push({ chemin: `${this.dossier}/okx/${jour}.csv`, entete: [...date, ...ACTIFS_OKX], lignes: m.filter((l) => l.okx).map((l) => [texteMinute(l.t), ...JSON.parse(l.okx)]) });
      out.push({
        chemin: `${this.dossier}/hip3/${jour}.csv`, entete: [...date, "marche", "achat", "taille_achat", "vente", "taille_vente"], colonnesCle: 2,
        lignes: lignes("SELECT t, lignes FROM hip3 WHERE t >= ? AND t < ? ORDER BY t").flatMap((l) => JSON.parse(l.lignes).map((x) => [texteMinute(l.t), ...x])),
      });
    }
    // relevé horaire : première minute de chaque heure des deux derniers jours
    const heures = this.sql.exec("SELECT min(t) AS t, prix FROM minutes WHERE t >= ? GROUP BY t / 3600 ORDER BY t", t - 2 * 86400).toArray();
    out.push({
      chemin: `${this.dossier}/prix_horaires.csv`, entete: [...date, ...ACTIFS],
      lignes: heures.filter((l) => l.t % 3600 <= 300).map((l) => [texteMinute(l.t).slice(0, 14) + "00", ...JSON.parse(l.prix)]),
    });
    out.push({
      chemin: `${this.dossier}/alertes.csv`, entete: [...date, "genre", "actif", "prix", "detail"], colonnesCle: 3,
      lignes: this.sql.exec("SELECT ligne FROM alertes WHERE t >= ? ORDER BY n", t - 2 * 86400).toArray().map((l) => JSON.parse(l.ligne)),
    });
    out.push({
      chemin: `${this.dossier}/rattrapages.csv`, entete: ["fait_le_utc", "fichier", "premier_trou_utc", "dernier_trou_utc", "lignes_ajoutees", "source"], colonnesCle: 2,
      lignes: etat.rattrapages ?? [],
    });
    return out;
  }

  async enregistrer(quoi, etat) {
    const compte = (table) => this.sql.exec(`SELECT count(*) AS n FROM ${table} WHERE t > ?`, etat.minute - 86400).one().n;
    const sante = {
      derniere_minute: texteMinute(etat.minute), minutes_24h: compte("minutes"), actions_24h: compte("hip3"), base_octets: this.sql.databaseSize,
      envois_en_attente: etat.envois.length, derniers_envois: etat.partis ?? [], en_service: this.enService, dernier_enregistrement: etat.publie ?? null, soucis: etat.soucis,
    };
    const n = await publier(this.env, this.fichiers(etat), quoi, { [`${this.dossier}/etat_veilleur.json`]: JSON.stringify(sante, null, 1) + "\n" });
    etat.publie = `${texteMinute(Date.now() / 1000)} ${quoi} (${n} fichiers)`;
  }

  purger(t) {
    for (const table of ["minutes", "hip3"]) this.sql.exec(`DELETE FROM ${table} WHERE t < ?`, t - GARDE_J * 86400);
  }
}

export default {
  async scheduled(_evenement, env) {
    await env.VEILLEUR.get(env.VEILLEUR.idFromName("principal"), { locationHint: "enam" }).veiller();
  },
};
