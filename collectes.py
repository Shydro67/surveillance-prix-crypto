"""Collectes de données de marché à la minute (ajoutées le 20/12/2026), sans alerte.

1. Carnets Hyperliquid : meilleur prix d'achat et de vente, avec les tailles, de 24 marchés
   -> donnees/hip3/AAAA-MM-JJ.csv
2. Fortes baisses sur Kraken : pour 40 paires, écart achat-vente et volume à la minute dès qu'une
   paire est nettement sous son ouverture du jour (00 h UTC), et pendant 72 h après une très forte baisse
   -> donnees/chutes/AAAA-MM-JJ.csv
3. Carnet d'ordres Kraken des paires en très forte baisse (profondeur en dollars)
   -> donnees/carnets/AAAA-MM-JJ.csv
4. Nouvelles cotations chez Kraken : chaque crypto ou paire qui apparaît, disparaît ou change d'état (dépôts, négociation)
   -> donnees/cotations_kraken.csv, une ligne par changement

Données publiques de marché uniquement. Une panne d'une collecte n'arrête jamais le relevé des prix.
"""
import csv
import gzip
import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

ICI = os.path.dirname(os.path.abspath(__file__))
D_HIP3 = os.path.join(ICI, "donnees", "hip3")
D_CHUTES = os.path.join(ICI, "donnees", "chutes")
D_CARNETS = os.path.join(ICI, "donnees", "carnets")
F_ETAT = os.path.join(ICI, "donnees", "etat_collectes.json")
F_COTATIONS = os.path.join(ICI, "donnees", "cotations_kraken.csv")
F_COTEES = os.path.join(ICI, "donnees", "etat_cotations.json")

TITRES = ["NVDA", "SNDK", "EWY", "AMD", "MU", "NBIS", "DRAM", "SOXL", "SKHX", "GOOGL"]
HIP3 = ([f"io:{t}" for t in TITRES] + ["para:IREN", "para:UNITREE"]
        + [f"xyz:{t}" for t in TITRES] + ["xyz:IREN", "xyz:UNITREE"])

# Paires Kraken suivies : nom demandé -> nom dans la réponse
PAIRES = {
    "XBTUSD": "XXBTZUSD", "ETHUSD": "XETHZUSD", "SOLUSD": "SOLUSD", "XRPUSD": "XXRPZUSD", "ADAUSD": "ADAUSD",
    "XDGUSD": "XDGUSD", "LTCUSD": "XLTCZUSD", "DOTUSD": "DOTUSD", "LINKUSD": "LINKUSD", "AVAXUSD": "AVAXUSD",
    "BCHUSD": "BCHUSD", "XLMUSD": "XXLMZUSD", "ATOMUSD": "ATOMUSD", "UNIUSD": "UNIUSD", "TRXUSD": "TRXUSD",
    "SUIUSD": "SUIUSD", "ZECUSD": "XZECZUSD", "XMRUSD": "XXMRZUSD", "ETCUSD": "XETCZUSD", "NEARUSD": "NEARUSD",
    "AAVEUSD": "AAVEUSD", "FILUSD": "FILUSD", "ALGOUSD": "ALGOUSD", "PEPEUSD": "PEPEUSD", "SHIBUSD": "SHIBUSD",
    "HYPEUSD": "HYPEUSD", "TONUSD": "TONUSD", "APTUSD": "APTUSD", "ARBUSD": "ARBUSD", "OPUSD": "OPUSD",
    "INJUSD": "INJUSD", "SEIUSD": "SEIUSD", "TAOUSD": "TAOUSD", "HBARUSD": "HBARUSD", "ONDOUSD": "ONDOUSD",
    "WIFUSD": "WIFUSD", "BONKUSD": "BONKUSD", "RENDERUSD": "RENDERUSD", "FETUSD": "FETUSD", "ENAUSD": "ENAUSD",
}
BAISSE_SUIVI = float(os.environ.get("BAISSE_SUIVI", "-10"))    # % sous l'ouverture : écart et volume notés
BAISSE_CARNET = float(os.environ.get("BAISSE_CARNET", "-15"))  # % sous l'ouverture : carnet d'ordres noté
BAISSE_FORTE = float(os.environ.get("BAISSE_FORTE", "-20"))    # % sous l'ouverture : suivi prolongé
SUIVI_APRES_H = 72
NIVEAU = 1 + BAISSE_FORTE / 100   # niveau de référence du carnet, en part de l'ouverture
CARNETS_MAX = 12                  # carnets lus par minute au plus (limite de Kraken)
GARDE_CSV_J = 30                  # au-delà, un fichier de donnees/hip3/ est compressé en .csv.gz

ENTETE_HIP3 = ["horodatage_utc", "marche", "achat", "taille_achat", "vente", "taille_vente"]
ENTETE_CHUTES = ["horodatage_utc", "paire", "dernier", "achat", "taille_achat", "vente", "taille_vente",
                 "ecart_pb", "volume_jour", "volume_minute", "ouverture", "bas_jour", "baisse_pct"]
ENTETE_CARNETS = ["horodatage_utc", "paire", "dernier", "niveau", "meilleur_achat", "meilleure_vente",
                  "achats_usd_au_dessus_du_niveau", "achats_usd_niveau_a_moins_1pct", "ventes_usd_a_plus_1pct",
                  "niveaux_lus", "carnet_complet"]
ENTETE_COTATIONS = ["horodatage_utc", "genre", "nom", "avant", "apres"]


def _json(url, corps=None, timeout=10):
    en_tetes = {"User-Agent": "lecteur/1.0", "Accept-Encoding": "gzip"}
    if corps is not None:
        en_tetes["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=json.dumps(corps).encode() if corps is not None else None,
                                 headers=en_tetes)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        brut = r.read()
        return json.loads((gzip.decompress(brut) if r.headers.get("Content-Encoding") == "gzip" else brut).decode())


def _ecrire(dossier, jour, entete, lignes):
    if not lignes:
        return
    os.makedirs(dossier, exist_ok=True)
    fichier = os.path.join(dossier, jour + ".csv")
    neuf = not os.path.exists(fichier)
    with open(fichier, "a", newline="") as f:
        w = csv.writer(f)
        if neuf:
            w.writerow(entete)
        w.writerows(lignes)


def _etat():
    try:
        with open(F_ETAT) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _carnet_hl(marche):
    d = _json("https://api.hyperliquid.xyz/info", {"type": "l2Book", "coin": marche})
    achats, ventes = d["levels"][0], d["levels"][1]
    a, v = (achats[0] if achats else {}), (ventes[0] if ventes else {})
    return [marche, a.get("px", ""), a.get("sz", ""), v.get("px", ""), v.get("sz", "")]


def hip3(horodatage):
    """Meilleur achat et meilleure vente des marchés suivis sur Hyperliquid. Renvoie le nombre de marchés lus."""
    def lire(marche):
        try:
            return _carnet_hl(marche)
        except Exception:
            return None
    with ThreadPoolExecutor(max_workers=8) as ex:
        lus = [x for x in ex.map(lire, HIP3) if x]
    _ecrire(D_HIP3, horodatage[:10], ENTETE_HIP3, [[horodatage] + x for x in lus])
    return len(lus)


def _carnet_kraken(paire, cle, dernier, niveau):
    d = _json(f"https://api.kraken.com/0/public/Depth?pair={paire}&count=500")
    c = d["result"].get(cle) or next(iter(d["result"].values()))
    achats = [(float(p), float(q)) for p, q, _ in c["bids"]]
    ventes = [(float(p), float(q)) for p, q, _ in c["asks"]]
    if not achats or not ventes:
        return None
    plancher = niveau * 0.99
    dessus = sum(p * q for p, q in achats if p >= niveau)
    autour = sum(p * q for p, q in achats if plancher <= p < niveau)
    offre = sum(p * q for p, q in ventes if p <= ventes[0][0] * 1.01)
    complet = achats[-1][0] <= plancher
    return [paire, dernier, f"{niveau:.8g}", achats[0][0], ventes[0][0], round(dessus), round(autour),
            round(offre), len(achats), "oui" if complet else "non"]


def chutes(horodatage):
    """Écart, volume et carnet des paires Kraken en forte baisse. Renvoie (paires suivies, carnets lus)."""
    etat = _etat()
    suivi = etat.get("suivi_jusqu", {})
    volumes = etat.get("volumes", {})
    maintenant = time.time()
    jour = horodatage[:10]
    d = _json("https://api.kraken.com/0/public/Ticker?pair=" + ",".join(PAIRES), timeout=15)
    res = d.get("result", {})
    lignes, a_sonder, change = [], [], False
    for paire, cle in PAIRES.items():
        t = res.get(cle) or res.get(paire)
        if not t:
            continue
        dernier, ouverture, bas = float(t["c"][0]), float(t["o"]), float(t["l"][0])
        if ouverture <= 0:
            continue
        baisse = (dernier / ouverture - 1) * 100
        if (bas / ouverture - 1) * 100 <= BAISSE_FORTE and suivi.get(paire, 0) < maintenant + (SUIVI_APRES_H - 1) * 3600:
            suivi[paire] = maintenant + SUIVI_APRES_H * 3600
            change = True
        suivie = baisse <= BAISSE_SUIVI or suivi.get(paire, 0) > maintenant
        vol_jour = float(t["v"][0])
        avant = volumes.get(paire)
        if suivie:
            vol_min = ""
            if avant and avant[0] == jour and vol_jour >= avant[1]:
                vol_min = f"{vol_jour - avant[1]:.8g}"
            achat, vente = float(t["b"][0]), float(t["a"][0])
            ecart = (vente - achat) / ((vente + achat) / 2) * 10000
            lignes.append([horodatage, paire, t["c"][0], t["b"][0], t["b"][2], t["a"][0], t["a"][2],
                           f"{ecart:.2f}", t["v"][0], vol_min, t["o"], t["l"][0], f"{baisse:.2f}"])
            volumes[paire] = [jour, vol_jour]
            change = True
        elif avant:
            del volumes[paire]
            change = True
        if baisse <= BAISSE_CARNET:
            a_sonder.append((baisse, paire, cle, t["c"][0], ouverture * NIVEAU))
    _ecrire(D_CHUTES, jour, ENTETE_CHUTES, lignes)
    carnets = []
    for _, paire, cle, dernier, niveau in sorted(a_sonder)[:CARNETS_MAX]:
        try:
            ligne = _carnet_kraken(paire, cle, dernier, niveau)
            if ligne:
                carnets.append([horodatage] + ligne)
        except Exception as e:
            print("Carnet Kraken en échec :", paire, e, flush=True)
        time.sleep(1)
    _ecrire(D_CARNETS, jour, ENTETE_CARNETS, carnets)
    for p in [p for p, fin in suivi.items() if fin <= maintenant]:
        del suivi[p]
        change = True
    if change:
        with open(F_ETAT, "w") as f:
            json.dump({"suivi_jusqu": suivi, "volumes": volumes}, f)
    return len(lignes), len(carnets)


def cotations():
    """Compare la liste des cryptos et des paires de Kraken à la dernière connue. Renvoie le nombre de changements notés."""
    lu = {genre: {v.get("wsname") or k: v.get("status", "") for k, v in _json("https://api.kraken.com/0/public/" + page)["result"].items()}
          for genre, page in (("crypto", "Assets"), ("paire", "AssetPairs"))}
    quand = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(F_COTEES) as f:
            connu = json.load(f)
    except (FileNotFoundError, ValueError):
        connu = None                                   # premier passage : on part de la liste du jour
    lignes = []
    for genre, etats in lu.items() if connu else ():
        avant = connu[genre]
        if len(etats) < 0.8 * len(avant):              # réponse incomplète : rien n'est comparé
            return 0
        lignes += [[quand, genre, n, avant.get(n, "absente"), etats.get(n, "absente")]
                   for n in sorted(avant.keys() | etats.keys()) if avant.get(n) != etats.get(n)]
    if lignes:
        neuf = not os.path.exists(F_COTATIONS)
        with open(F_COTATIONS, "a", newline="") as f:
            csv.writer(f).writerows([ENTETE_COTATIONS] * neuf + lignes)
    if lignes or not connu:
        with open(F_COTEES, "w") as f:
            json.dump(lu, f, sort_keys=True)
    return len(lignes)


def compresser(jours=GARDE_CSV_J):
    """Compresse les vieux fichiers de carnets Hyperliquid (AAAA-MM-JJ.csv -> .csv.gz) ; rien n'est perdu."""
    if not os.path.isdir(D_HIP3):
        return 0
    limite = datetime.fromtimestamp(time.time() - jours * 86400, timezone.utc).strftime("%Y-%m-%d")
    n = 0
    for nom in sorted(os.listdir(D_HIP3)):
        if not nom.endswith(".csv") or nom[:10] >= limite:
            continue
        fichier = os.path.join(D_HIP3, nom)
        try:
            with open(fichier, "rb") as f:
                brut = f.read()
            with open(fichier + ".gz", "wb") as f, gzip.GzipFile(filename="", fileobj=f, mode="wb", mtime=0) as g:
                g.write(brut)
            with gzip.open(fichier + ".gz", "rb") as g:
                if g.read() != brut:
                    raise ValueError("relecture différente")
            os.remove(fichier)
            n += 1
        except Exception as e:
            print("Compression en échec :", nom, e, flush=True)
    if n:
        print(f"Carnets Hyperliquid : {n} fichier(s) de plus de {jours} jours compressé(s).", flush=True)
    return n


def tout(horodatage=None):
    """Lance les collectes ; chaque panne est notée sans rien arrêter. Renvoie un court texte de suivi."""
    horodatage = horodatage or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    morceaux = []
    try:
        morceaux.append(f"hip3={hip3(horodatage)}")
    except Exception as e:
        print("Collecte Hyperliquid en échec :", e, flush=True)
    try:
        n, c = chutes(horodatage)
        if n or c:
            morceaux.append(f"baisses={n} carnets={c}")
    except Exception as e:
        print("Collecte des baisses en échec :", e, flush=True)
    try:
        n = cotations()
        if n:
            morceaux.append(f"cotations={n}")
    except Exception as e:
        print("Collecte des cotations en échec :", e, flush=True)
    return " ".join(morceaux)


if __name__ == "__main__":
    print(tout())
