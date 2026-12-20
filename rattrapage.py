"""Rattrapage automatique des trous dans les relevés (ajouté le 20/12/2026).

- Minutes : les minutes absentes des 12 dernières heures de donnees/minutes/ sont complétées avec la
  l'ouverture de la bougie 1 minute de Kraken (JLP : DefiLlama, à 2 min 30 près, sinon vide).
- Heures : les heures absentes des 29 derniers jours de donnees/prix_horaires.csv sont complétées avec
  l'archive à la minute si elle existe, sinon l'ouverture de la bougie 1 heure de Kraken (JLP : DefiLlama).
Une heure écrite deux fois est ramenée à sa première valeur (nombre négatif dans le journal).
Chaque rattrapage est noté dans donnees/rattrapages.csv (quand, quoi, combien de lignes, source).
Aucun prix n'est inventé : une valeur introuvable reste vide.
"""
import csv
import json
import os
import time
import urllib.request
from datetime import datetime, timezone

ICI = os.path.dirname(os.path.abspath(__file__))
D_MINUTES = os.path.join(ICI, "donnees", "minutes")
F_PRIX = os.path.join(ICI, "donnees", "prix_horaires.csv")
F_JOURNAL = os.path.join(ICI, "donnees", "rattrapages.csv")
JLP = "solana:27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4"
JLP_MAX = 90  # appels DefiLlama au plus par rattrapage
FORMAT = "%Y-%m-%d %H:%M"


def _json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "surveillance-prix/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _fmt(p):
    return f"{p:.4f}".rstrip("0").rstrip(".") if p < 10 else f"{p:.2f}"


def _ts(texte):
    return int(datetime.strptime(texte, FORMAT).replace(tzinfo=timezone.utc).timestamp())


def _texte(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime(FORMAT)


def _lire(fichier):
    if not os.path.exists(fichier):
        return None, {}
    with open(fichier, newline="") as f:
        lignes = list(csv.reader(f))
    if not lignes:
        return None, {}
    out = {}
    for l in lignes[1:]:
        if l:
            out.setdefault(_ts(l[0]), l)   # une heure ou une minute écrite deux fois : la première valeur est gardée
    return lignes[0], out


def _doublons(fichier):
    if not os.path.exists(fichier):
        return 0
    with open(fichier, newline="") as f:
        dates = [l[0] for l in list(csv.reader(f))[1:] if l]
    return len(dates) - len(set(dates))


def _ecrire(fichier, entete, lignes):
    os.makedirs(os.path.dirname(fichier), exist_ok=True)
    tmp = fichier + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(entete)
        for ts in sorted(lignes):
            w.writerow(lignes[ts])
    os.replace(tmp, fichier)


def _bougies(paire, intervalle, depuis):
    """{début de bougie: (ouverture, clôture)} ; la bougie en cours est écartée."""
    d = _json(f"https://api.kraken.com/0/public/OHLC?pair={paire}&interval={intervalle}&since={depuis}")
    fin = d.get("result", {}).get("last", 0)
    out = {}
    for k, v in d.get("result", {}).items():
        if k != "last":
            for b in v:
                if int(b[0]) <= int(fin):
                    out[int(b[0])] = (float(b[1]), float(b[4]))
    return out


def _jlp(ts, largeur):
    try:
        d = _json(f"https://coins.llama.fi/prices/historical/{ts}/{JLP}?searchWidth={largeur}")
        c = d.get("coins", {}).get(JLP)
        if c and abs(int(c["timestamp"]) - ts) <= largeur and c.get("confidence", 0) >= 0.9:
            return float(c["price"])
    except Exception as e:
        print("DefiLlama en échec :", e, flush=True)
    return None


def _noter(quoi, debut, fin, nombre, source):
    neuf = not os.path.exists(F_JOURNAL)
    with open(F_JOURNAL, "a", newline="") as f:
        w = csv.writer(f)
        if neuf:
            w.writerow(["fait_le_utc", "fichier", "premier_trou_utc", "dernier_trou_utc", "lignes_ajoutees", "source"])
        w.writerow([datetime.now(timezone.utc).strftime(FORMAT), quoi, _texte(debut), _texte(fin), nombre, source])


def minutes(actifs, kraken, heures=12):
    """Complète les minutes absentes des dernières heures. Renvoie le nombre de lignes ajoutées."""
    fin = int(time.time() // 60) * 60 - 120          # les 2 dernières minutes sont laissées au relevé
    debut = fin - int(heures * 3600) + 600           # Kraken garde 720 bougies de 1 minute
    jours = sorted({_texte(t)[:10] for t in (debut, fin)})
    fichiers = {j: _lire(os.path.join(D_MINUTES, j + ".csv")) for j in jours}
    presents = set()
    for _, lignes in fichiers.values():
        presents.update(lignes)
    if not presents:
        return 0
    debut = max(debut, min(presents))                 # rien avant le tout premier relevé connu
    trous = [t for t in range(debut, fin + 1, 60) if t not in presents]
    if not trous:
        return 0
    bougies = {}
    for actif, (paire, _) in kraken.items():
        try:
            bougies[actif] = _bougies(paire, 1, trous[0] - 660)
        except Exception as e:
            print("Rattrapage : bougies indisponibles pour", actif, e, flush=True)
        time.sleep(1)
    ajoutees, appels = 0, 0
    for t in trous:
        valeurs = {}
        for actif, b in bougies.items():
            # le relevé d'une minute se fait à son début : ouverture de la bougie ; sans échange à cette
            # minute, dernière clôture connue (10 min au plus)
            if t in b:
                valeurs[actif] = b[t][0]
            else:
                for recul in range(60, 660, 60):
                    if t - recul in b:
                        valeurs[actif] = b[t - recul][1]
                        break
        if "JLP" in actifs and appels < JLP_MAX:
            appels += 1
            v = _jlp(t + 30, 150)
            if v:
                valeurs["JLP"] = v
            time.sleep(0.2)
        if len(valeurs) < len(actifs) // 2:
            continue
        jour = _texte(t)[:10]
        entete, lignes = fichiers.get(jour) or (None, {})
        if entete is None:
            entete, lignes = ["horodatage_utc"] + actifs, {}
            fichiers[jour] = (entete, lignes)
        lignes[t] = [_texte(t)] + [_fmt(valeurs[a]) if a in valeurs else "" for a in entete[1:]]
        ajoutees += 1
    if ajoutees:
        for jour, (entete, lignes) in fichiers.items():
            if entete:
                _ecrire(os.path.join(D_MINUTES, jour + ".csv"), entete, lignes)
        _noter("minutes", trous[0], trous[-1], ajoutees, "Kraken bougies 1 min (ouverture) ; JLP DefiLlama")
    return ajoutees


def heures(actifs, kraken, jours=29):
    """Complète les heures absentes du relevé horaire. Renvoie le nombre de lignes ajoutées."""
    entete, lignes = _lire(F_PRIX)
    if not lignes:
        return 0
    doubles = _doublons(F_PRIX)
    if doubles:
        _ecrire(F_PRIX, entete, lignes)
        _noter("prix_horaires.csv", min(lignes), max(lignes), -doubles, "doublons retirés (première valeur gardée)")
        print(f"Relevé horaire : {doubles} ligne(s) en double retirée(s).", flush=True)
    fin = max(lignes)
    debut = max(min(lignes), fin - jours * 86400)
    trous = [t for t in range(debut - debut % 3600, fin, 3600) if t >= debut and t not in lignes]
    if not trous:
        return 0
    bougies, archive, ajoutees, sources = None, {}, 0, set()
    for t in trous:
        jour = _texte(t)[:10]
        if jour not in archive:
            archive[jour] = _lire(os.path.join(D_MINUTES, jour + ".csv"))
        e, l = archive[jour]
        valeurs = {}
        for decalage in (0, 60, 120):                 # le relevé horaire est celui de la première minute de l'heure
            if e and t + decalage in l:
                valeurs = {a: float(v) for a, v in zip(e[1:], l[t + decalage][1:]) if v}
                sources.add("archive à la minute")
                break
        if not valeurs:
            if bougies is None:
                bougies = {}
                for actif, (paire, _) in kraken.items():
                    try:
                        bougies[actif] = _bougies(paire, 60, trous[0] - 3600)
                    except Exception as ex:
                        print("Rattrapage : bougies horaires indisponibles pour", actif, ex, flush=True)
                    time.sleep(1)
            valeurs = {a: b[t][0] for a, b in bougies.items() if t in b}
            if "JLP" in actifs:
                v = _jlp(t, 600)
                if v:
                    valeurs["JLP"] = v
            sources.add("Kraken bougies 1 h (ouverture) ; JLP DefiLlama")
        if len(valeurs) < len(actifs) // 2:
            continue
        lignes[t] = [_texte(t)] + [_fmt(valeurs[a]) if a in valeurs else "" for a in entete[1:]]
        ajoutees += 1
    if ajoutees:
        _ecrire(F_PRIX, entete, lignes)
        _noter("prix_horaires.csv", trous[0], trous[-1], ajoutees, " / ".join(sorted(sources)))
    return ajoutees


def tout(actifs, kraken):
    total = 0
    for nom, f in (("minutes", minutes), ("heures", heures)):
        try:
            n = f(actifs, kraken)
            if n:
                print(f"Rattrapage des {nom} : {n} ligne(s) ajoutée(s).", flush=True)
            total += n
        except Exception as e:
            print(f"Rattrapage des {nom} en échec :", e, flush=True)
    return total
