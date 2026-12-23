// Enregistrement dans le dépôt GitHub par son interface publique : un seul commit pour tous les fichiers de l'heure.
// Les fichiers gardent leur forme (CSV, fins de ligne \r\n) ; une ligne déjà présente n'est jamais remplacée.

const API = "https://api.github.com/repos/";

export async function appel(env, chemin, { methode = "GET", corps, brut = false } = {}) {
  const r = await fetch(API + env.DEPOT + chemin, {
    method: methode,
    headers: {
      Authorization: `Bearer ${env.JETON_GITHUB}`, "User-Agent": "lecteur/1.0", "X-GitHub-Api-Version": "2022-11-28",
      Accept: brut ? "application/vnd.github.raw+json" : "application/vnd.github+json",
    },
    body: corps === undefined ? undefined : JSON.stringify(corps),
    signal: AbortSignal.timeout(30000),
  });
  if (brut && r.status === 404) {
    await r.body?.cancel();
    return "";
  }
  if (!r.ok) {
    const e = new Error(`GitHub ${methode} ${chemin.split("?")[0]} : ${r.status} ${(await r.text()).slice(0, 200)}`);
    e.statut = r.status;
    throw e;
  }
  return brut ? r.text() : r.json();
}

const champ = (x) => (/[",\r\n]/.test(x) ? `"${x.replaceAll('"', '""')}"` : x);
export const ligneCsv = (champs) => champs.map((x) => champ(String(x))).join(",");
/** Les `n` premières colonnes (date, puis marché ou genre) : elles ne contiennent jamais de virgule. */
const cle = (ligne, n) => ligne.split(",", n).join(",");

/** Ajoute `lignes` au texte d'un fichier CSV, triées par date ; à clé égale, la ligne déjà écrite est gardée. */
export function fusionner(texte, entete, lignes, colonnesCle = 1) {
  const [tete, ...reste] = texte ? texte.split(/\r?\n/).filter(Boolean) : [ligneCsv(entete)];
  const connues = new Set(reste.map((l) => cle(l, colonnesCle))), ajouts = [];
  for (const champs of lignes) {
    const l = ligneCsv(champs), k = cle(l, colonnesCle);
    if (!connues.has(k)) { connues.add(k); ajouts.push(l); }
  }
  if (!ajouts.length) return null;
  const tout = [...reste, ...ajouts].map((l, i) => [l.slice(0, 16), i, l]);        // tri stable sur la date seule
  tout.sort((x, y) => (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : x[1] - y[1]));
  return [tete, ...tout.map((x) => x[2])].join("\r\n") + "\r\n";
}

/** `fichiers` : [{ chemin, entete, lignes, colonnesCle }], fusionnés avec le dépôt ; `entiers` : { chemin: texte }, remplacés
 *  en même temps. Rend le nombre de fichiers de données changés ; sans aucun changement, rien n'est enregistré. */
export async function publier(env, fichiers, message, entiers = {}) {
  for (let essai = 1; ; essai++) {
    const tete = (await appel(env, "/git/ref/heads/main")).object.sha;
    const arbre = [];
    for (const f of fichiers.filter((x) => x.lignes.length)) {
      const contenu = fusionner(await appel(env, `/contents/${f.chemin}?ref=${tete}`, { brut: true }), f.entete, f.lignes, f.colonnesCle);
      if (contenu !== null) arbre.push({ path: f.chemin, mode: "100644", type: "blob", content: contenu });
    }
    const n = arbre.length;
    if (!n) return 0;
    for (const [path, content] of Object.entries(entiers)) arbre.push({ path, mode: "100644", type: "blob", content });
    const base = (await appel(env, `/git/commits/${tete}`)).tree.sha;
    const nouvel = await appel(env, "/git/trees", { methode: "POST", corps: { base_tree: base, tree: arbre } });
    const commit = await appel(env, "/git/commits", {
      methode: "POST", corps: { message, tree: nouvel.sha, parents: [tete], author: { name: "surveillance-prix", email: "41898282+github-actions[bot]@users.noreply.github.com" } },
    });
    try {
      await appel(env, "/git/refs/heads/main", { methode: "PATCH", corps: { sha: commit.sha, force: false } });
      return n;
    } catch (e) {
      if (essai >= 3 || ![409, 422].includes(e.statut)) throw e;                    // quelqu'un d'autre a enregistré entre-temps
    }
  }
}

/** Notification confiée à GitHub quand ntfy refuse Cloudflare : le fichier chiffré déclenche .github/workflows/relais.yml.
 *  Le texte est chiffré avec une clé tirée du jeton ntfy, car il peut contenir un palier et le dépôt est public. */
export async function relayer(env, chemin, message) {
  const cle = await crypto.subtle.importKey("raw", await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`relais ${env.NTFY_TOKEN}`)), "AES-GCM", false, ["encrypt"]);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const secret = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, cle, new TextEncoder().encode(JSON.stringify(message))));
  const colis = btoa(String.fromCharCode(...iv, ...secret));
  let sha;
  try { sha = (await appel(env, `/contents/${chemin}?ref=main`)).sha; } catch (e) { if (e.statut !== 404) throw e; }
  await appel(env, `/contents/${chemin}`, { methode: "PUT", corps: { message: "Notification à relayer", content: btoa(colis), branch: "main", ...(sha ? { sha } : {}) } });
}

/** Commentaire sur la boîte aux lettres (pull request) : réveille le fil Claude abonné. */
export async function reveiller(env, texte) {
  if (env.JETON_GITHUB && env.BOITE_PR) await appel(env, `/issues/${env.BOITE_PR}/comments`, { methode: "POST", corps: { body: texte } });
}
