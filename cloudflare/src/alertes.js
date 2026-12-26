// Moteur d'alertes, copie fidèle de ../../alertes.py (les règles y sont expliquées) pour tourner sur Cloudflare.
// Toute règle changée là-bas doit l'être ici : tests/test_parite.py rejoue les deux sur les mêmes prix et compare.

export const SEUIL_1H = { BTC: 4, ETH: 5, SOL: 6, BNB: 5, XRP: 6, HYPE: 7, JUP: 8 };
export const SEUIL_15M = Object.fromEntries(Object.entries(SEUIL_1H).map(([a, v]) => [a, Math.round(v * 6) / 10]));
export const NIVEAUX_48H = {
  BTC: [8, 12, 18], ETH: [12, 18, 25], SOL: [14, 20, 30], BNB: [8, 12, 18], XRP: [14, 20, 30], HYPE: [15, 22, 30],
};
const FENETRE_48H = 48 * 3600;
export const STABLES = ["USDC", "USDT"];
const ECART_STABLE = 0.5;
const ECART_SOURCES = 1.5;
export const ECART_CONFIRMATION = 1.0;
const PAUSE_ALERTE_S = 3600;
const PAUSE_ECART_S = 6 * 3600;
const VAGUE_S = 2 * 3600;
const NUIT = [23, 7];
const SONORES = ["BTC", "BNB"];
export const REGLAGES = {
  SEUIL_1H, SEUIL_15M, NIVEAUX_48H, FENETRE_48H, STABLES, ECART_STABLE, ECART_SOURCES, ECART_CONFIRMATION,
  PAUSE_ALERTE_S, PAUSE_ECART_S, VAGUE_S, NUIT, SONORES,
};

export function fmt(p) {
  return p < 10 ? p.toFixed(4).replace(/0+$/, "").replace(/\.$/, "") : p.toFixed(2);
}

/** Nombre à la française : 8,1 ou +4,2. */
export function fr(x, n = 1, signe = false) {
  const s = x.toFixed(n);
  return (signe && !s.startsWith("-") ? "+" + s : s).replace(".", ",").replace("-", "−");
}

const HEURE_PARIS = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Paris", hour: "2-digit", hourCycle: "h23" });
function nuit(t) {
  const h = Number(HEURE_PARIS.format(new Date(t * 1000)));
  return h >= NUIT[0] || h < NUIT[1];
}

/** Rang du premier élément >= x dans un tableau trié. */
function rang(tab, x) {
  let a = 0, b = tab.length;
  while (a < b) {
    const m = (a + b) >> 1;
    if (tab[m] < x) a = m + 1;
    else b = m;
  }
  return a;
}

/** Prix récents d'un actif : variation sur une durée, plus haut et plus bas de 48 h confirmés. */
export class Serie {
  constructor(d = {}) {
    this.gardeS = 90 * 60;
    this.t = d.t ?? [];
    this.p = d.p ?? [];
    this.hauts = d.hauts ?? [];
    this.bas = d.bas ?? [];
  }

  ajouter(t, p) {
    const n = this.t.length;
    if (n && t <= this.t[n - 1]) return;
    // un sommet (ou un creux) ne compte que s'il tient deux relevés de suite
    if (n && t - this.t[n - 1] <= 600) {
      const h = Math.min(p, this.p[n - 1]), b = Math.max(p, this.p[n - 1]);
      while (this.hauts.length && this.hauts[this.hauts.length - 1][1] <= h) this.hauts.pop();
      this.hauts.push([t, h]);
      while (this.bas.length && this.bas[this.bas.length - 1][1] >= b) this.bas.pop();
      this.bas.push([t, b]);
    }
    for (const f of [this.hauts, this.bas]) while (f.length && f[0][0] < t - FENETRE_48H) f.shift();
    this.t.push(t);
    this.p.push(p);
    if (this.t.length > 400) this.elaguer(t);
  }

  elaguer(t) {
    const i = rang(this.t, t - this.gardeS);
    this.t.splice(0, i);
    this.p.splice(0, i);
  }

  ilYA(t, dureeS) {
    const i = rang(this.t, t - dureeS);
    if (i < this.t.length && this.t[i] <= t - 0.8 * dureeS) return this.p[i];
    if (i > 0 && this.t[i - 1] >= t - 1.5 * dureeS) return this.p[i - 1];
    return null;
  }
}

export class Vigie {
  constructor(etat = {}, contexte = {}) {
    this.series = Object.fromEntries(Object.entries(etat.series ?? {}).map(([a, d]) => [a, new Serie(d)]));
    this.vus = new Set(etat.vus ?? []);
    this.derniere = { ...etat.derniere };
    this.declenches = new Set(etat.declenches ?? []); // « genre|actif|niveau » déjà signalés
    this.vague = { ...etat.vague };                   // sens -> instant de la dernière sonnerie
    this.contexte = contexte ?? {};
  }

  /** Mémoire complète, prix récents compris : une ligne suffit pour repartir après un arrêt. */
  etat() {
    const series = {};
    for (const [a, s] of Object.entries(this.series)) {
      if (s.t.length) s.elaguer(s.t[s.t.length - 1]);
      series[a] = { t: s.t, p: s.p, hauts: s.hauts, bas: s.bas };
    }
    return { series, vus: [...this.vus], derniere: this.derniere, declenches: [...this.declenches], vague: this.vague };
  }

  charger(t, prix, prixOkx = {}, deSecours = [], departages = {}) {
    for (const [a, p] of Object.entries(prix)) {
      const s = (this.series[a] ??= new Serie());
      if (a in departages) s.ajouter(t, departages[a]);
      else if (Vigie.deuxSources(a, p, prixOkx, deSecours)) s.ajouter(t, p);
    }
  }

  static deuxSources(a, v, prixOkx, deSecours) {
    const o = prixOkx[a];
    return deSecours.includes(a) || !o || Math.abs(v / o - 1) * 100 <= ECART_CONFIRMATION;
  }

  volatilite(t, a, v) {
    for (const [duree, seuils] of [[3600, SEUIL_1H], [900, SEUIL_15M]]) {
      if (!(a in seuils)) continue;
      const avant = this.series[a].ilYA(t, duree);
      if (avant && Math.abs(v / avant - 1) * 100 >= seuils[a]) {
        const variation = (v / avant - 1) * 100;
        return {
          genre: "volatilite", actif: a, prix: v, sens: variation > 0 ? "hausse" : "baisse", telephone: true, urgence: false,
          niveau: null, sonore: false, texte: `${a} ${fr(variation, 1, true)} % en ${duree / 60} min (${fmt(avant)} -> ${fmt(v)} $)`,
        };
      }
    }
    return null;
  }

  extremes48h(a, v) {
    const s = this.series[a], out = [];
    for (const [genre, file, signe] of [["chute_48h", s.hauts, -1], ["hausse_48h", s.bas, 1]]) {
      if (!file.length) continue;
      const ref = file[0][1];
      const ecart = (v / ref - 1) * 100 * signe; // positif quand le prix s'éloigne de la référence
      const atteints = [];
      for (const q of NIVEAUX_48H[a]) {
        const cle = `${genre}|${a}|${q}`;
        if (ecart >= q && !this.declenches.has(cle)) atteints.push(q);
        else if (ecart < q / 2 && this.declenches.has(cle)) this.declenches.delete(cle);
      }
      if (atteints.length) out.push({ genre, niveau: Math.max(...atteints), ecart: ecart * signe, ref, atteints });
    }
    return out;
  }

  suite(genre, a, niveauOuSens) {
    const c = this.contexte[genre]?.[a]?.[String(niveauOuSens)];
    if (!c || (c.cas ?? 0) < 15) return "";
    return ` Depuis 2022, ${c.cas} cas semblables : 24 h après, prix plus haut dans ${c.plus_haut_24h_pct} % des cas, `
      + `mais encore 5 % de baisse en route dans ${c.encore_5pct_plus_bas_24h_pct} % des cas.`;
  }

  /** Prix d'une minute (`t` en secondes) -> alertes de cette minute. `prixOkx` : deuxième source, appelée `nom` dans le texte.
   *  `departages` : { actif: prix du milieu de trois sources }, quand les deux premières se contredisent. */
  examiner(t, prix, prixOkx = {}, deSecours = [], nom = "OKX", principale = "Kraken", departages = {}) {
    this.charger(t, prix, prixOkx, deSecours, departages);
    const alertes = [], vus = new Set();
    const confirme = (cle) => { vus.add(cle); return this.vus.has(cle); };
    const deux = (a, v) => a in departages || Vigie.deuxSources(a, v, prixOkx, deSecours);
    const repos = (cle, pause) => t - (this.derniere[cle] ?? 0) >= pause;

    for (const [a, lu] of Object.entries(prix)) {
      const v = departages[a] ?? lu;
      if (STABLES.includes(a)) {
        const ecart = (v - 1) * 100, cle = `decrochage|${a}`;
        if (Math.abs(ecart) >= ECART_STABLE && confirme(cle) && repos(cle, PAUSE_ALERTE_S)) {
          this.derniere[cle] = t;
          alertes.push({
            genre: "decrochage", actif: a, prix: v, sens: "decrochage", telephone: true, urgence: false, niveau: null,
            sonore: false, texte: `${a} à ${v.toFixed(4)} $ (${fr(ecart, 2, true)} % du dollar)`,
          });
        }
        continue;
      }
      const al = this.volatilite(t, a, v), cleVol = `volatilite|${a}`;
      if (al && confirme(cleVol) && repos(cleVol, PAUSE_ALERTE_S) && deux(a, v)) {
        this.derniere[cleVol] = t;
        al.texte += "." + this.suite("volatilite", a, al.sens);
        alertes.push(al);
      }
      if (a in NIVEAUX_48H) {
        for (const { genre, niveau, ecart, ref, atteints } of this.extremes48h(a, v)) {
          if (!confirme(`${genre}|${a}`) || !deux(a, v)) continue;
          for (const q of atteints) this.declenches.add(`${genre}|${a}|${q}`);
          const baisse = genre === "chute_48h";
          const debut = baisse ? `${a} a perdu ${fr(Math.abs(ecart))} % depuis son plus haut de 48 h`
            : `${a} a gagné ${fr(ecart)} % depuis son plus bas de 48 h`;
          alertes.push({
            genre, actif: a, prix: v, sens: baisse ? "baisse" : "hausse", telephone: baisse,
            urgence: baisse && niveau > NIVEAUX_48H[a][0], niveau, sonore: false,
            texte: `${debut} (${fmt(ref)} -> ${fmt(v)} $).` + (baisse ? this.suite(genre, a, niveau) : ""),
          });
        }
      }
      if (prixOkx[a] && !deSecours.includes(a)) {
        const ecart = (lu / prixOkx[a] - 1) * 100, cle = `ecart_sources|${a}`;
        if (Math.abs(ecart) >= ECART_SOURCES && confirme(cle) && repos(cle, PAUSE_ECART_S)) {
          this.derniere[cle] = t;
          alertes.push({
            genre: "ecart_sources", actif: a, prix: lu, sens: "", telephone: false, urgence: false, niveau: null, sonore: false,
            texte: `${a} : ${principale} ${fmt(lu)} $ et ${nom} ${fmt(prixOkx[a])} $ (${fr(ecart, 1, true)} %)`,
          });
        }
      }
    }
    this.vus = vus;

    // Une vague = une sonnerie
    for (const sens of ["baisse", "decrochage"]) {
      const groupe = alertes.filter((c) => c.telephone && c.sens === sens);
      const appelle = groupe.some((c) => STABLES.includes(c.actif) || (SONORES.includes(c.actif) && !nuit(t)));
      if (groupe.some((c) => c.urgence) || (appelle && t - (this.vague[sens] ?? 0) >= VAGUE_S)) {
        this.vague[sens] = t;
        for (const c of groupe) c.sonore = true;
      }
    }
    return alertes;
  }
}

/** Texte et priorité d'une seule notification pour toutes les alertes téléphone d'une même minute. */
export function message(alertes) {
  const tel = alertes.filter((a) => a.telephone);
  if (!tel.length) return [null, null];
  const ordre = (a) => (a.urgence ? 0 : 2) + (a.genre === "chute_48h" ? 0 : 1);
  tel.sort((x, y) => ordre(x) - ordre(y));
  const lignes = [tel[0].texte, ...tel.slice(1).map((a) => a.texte.split(" Depuis 2022")[0])];
  return [lignes.join("\n"), tel.some((a) => a.sonore) ? "high" : "low"];
}
