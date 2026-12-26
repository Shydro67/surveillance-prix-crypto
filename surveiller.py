#!/usr/bin/env python3
"""Surveillance des prix crypto, sans IA (relevé chaque minute).

Toutes les minutes : relève les prix, alerte sur le téléphone (ntfy) si un palier
est touché ou si un prix bouge anormalement vite.
Toutes les heures : note les prix dans donnees/prix_horaires.csv et pousse le dépôt.
Toutes les minutes aussi : archive des prix dans donnees/minutes/AAAA-MM-JJ.csv (un fichier par jour UTC).
Depuis le 20/12/2026 :
- deuxième source (OKX) relevée chaque minute : secours si Kraken ne répond pas, contrôle croisé avant
  une alerte de mouvement anormal, archive dans donnees/okx/AAAA-MM-JJ.csv ;
- rattrapage automatique des trous (minutes des 12 dernières heures, heures des 29 derniers jours)
  au démarrage de chaque tour et avant chaque relevé horaire, noté dans donnees/rattrapages.csv.
Depuis le 22/12/2026 :
- relevé calé sur l'horloge (3 s après chaque minute pleine) : plus de minute sautée ni écrite deux fois ;
- alertes dans alertes.py : chutes lentes sur 48 h, une seule notification par vague, contexte chiffré ;
- arrêt propre : un tour interrompu enregistre ses données avant de s'arrêter.
Depuis le 26/12/2026, pour qu'aucune panne ne fasse perdre une alerte (essais : tests/test_pannes.py) :
- un message que ntfy refuse est retenté à chaque minute, puis au tour suivant ;
- Kraken et OKX en désaccord : Binance départage, et le prix du milieu des trois sert aux alertes ;
- une erreur d'écriture ou un réseau bloqué n'arrête plus les alertes, et une erreur qui dure prévient le téléphone ;
- une source muette depuis une heure réveille le fil ; la mémoire du tour est enregistrée chaque heure.

Réglages secrets (GitHub Secrets, jamais dans ce fichier) :
  NTFY_TOKEN  jeton ntfy
  NTFY_TOPIC  nom du canal ntfy
  PALIERS     liste JSON des paliers, par ex.
              [{"id":"P1","actif":"JLP","sens":"<=","prix":3.05,"texte":"..."}]
"""
import csv
import glob
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import alertes
import boite_noire
import collectes
import krach
import rattrapage
from alertes import fmt

ACTIFS = ["BTC", "ETH", "SOL", "BNB", "XRP", "HYPE", "JUP", "JLP", "USDC", "USDT"]

# Paires Kraken : nom demandé -> noms possibles dans la réponse
KRAKEN = {
    "BTC": ("XBTUSD", ["XXBTZUSD", "XBTUSD"]),
    "ETH": ("ETHUSD", ["XETHZUSD", "ETHUSD"]),
    "SOL": ("SOLUSD", ["SOLUSD"]),
    "BNB": ("BNBUSD", ["BNBUSD"]),
    "XRP": ("XRPUSD", ["XXRPZUSD", "XRPUSD"]),
    "HYPE": ("HYPEUSD", ["HYPEUSD"]),
    "JUP": ("JUPUSD", ["JUPUSD"]),
    "USDC": ("USDCUSD", ["USDCUSD"]),
    "USDT": ("USDTZUSD", ["USDTZUSD", "USDTUSD"]),
}
# Deuxième source : OKX (paires en USDT, ramenées en dollars avec le prix de l'USDT)
OKX = {"BTC": "BTC-USDT", "ETH": "ETH-USDT", "SOL": "SOL-USDT", "BNB": "BNB-USDT", "XRP": "XRP-USDT",
       "HYPE": "HYPE-USDT", "JUP": "JUP-USDT", "USDC": "USDC-USDT", "USDT": "USDT-USD"}
ACTIFS_OKX = list(OKX)
# Troisième source, lue seulement quand les deux premières se contredisent : Binance (paires en USDT)
BINANCE = ("BTC", "ETH", "SOL", "BNB", "XRP", "HYPE", "JUP")
JLP_MINT = "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4"
COINGECKO = {"JLP": "jupiter-perpetuals-liquidity-provider-token", "BNB": "binancecoin",
             "HYPE": "hyperliquid", "JUP": "jupiter-exchange-solana"}

MARGE_REARMEMENT = 0.005  # un palier se réarme quand le prix repasse 0,5 % de l'autre côté

INTERVALLE_S = 60
DECALAGE_S = 3     # le relevé d'une minute part 3 s après la minute pleine
ARRET = threading.Event()
DERNIER_JLP = None
JLP_SANS_AVIS = 0      # relevés de suite où le JLP saute de plus de 2 % sans que CoinGecko réponde
JLP_SANS_AVIS_MAX = 5  # au cinquième, le prix de Jupiter est cru : un krach du JLP ne doit pas passer pour une erreur de relevé
DUREE_MAX_MIN = int(os.environ.get("DUREE_MAX_MIN", "340"))
# Enregistre dans le dépôt sur GitHub Actions, ou sur une machine allumée 24 h/24 (ENREGISTRER=1) ; pas pendant un essai.
EN_SERVICE = os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("ENREGISTRER") == "1"
ICI = os.path.dirname(os.path.abspath(__file__))
F_PRIX = os.path.join(ICI, "donnees", "prix_horaires.csv")
F_ALERTES = os.path.join(ICI, "donnees", "alertes.csv")
D_MINUTES = os.path.join(ICI, "donnees", "minutes")  # archive : un fichier par jour UTC (AAAA-MM-JJ.csv)
D_OKX = os.path.join(ICI, "donnees", "okx")  # archive de la deuxième source, même forme que minutes/
F_RATTRAPAGES = os.path.join(ICI, "donnees", "rattrapages.csv")
F_RELAIS = os.path.join(ICI, "donnees", "etat_relais.json")
F_CONTEXTE = os.path.join(ICI, "contexte_alertes.json")
RELAIS_MAX_H = 24   # mémoire des alertes reprise si le tour précédent s'est arrêté il y a moins de 24 h
A_RENVOYER = []            # messages que ntfy a refusés, retentés à chaque minute : t, texte, priorite, palier
RENVOI_MAX_S = 6 * 3600    # au-delà, un message en retard n'apprend plus rien
PRIORITES = ("min", "low", "default", "high", "urgent")
MUETTE_MIN = 60            # une source muette depuis une heure réveille le fil, sans téléphone
ERREURS_MAX = 5            # erreurs de suite dans la boucle avant de prévenir le téléphone
PROLONGATION_S = 10 * 60   # un tour ne s'arrête pas au milieu des dix minutes de la boîte noire ; GitHub coupe à six heures
GIT_MAX_S = 120            # une commande git bloquée par le réseau ne doit pas arrêter la surveillance


def maintenant():
    return datetime.now(timezone.utc)


def get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "lecteur/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


PRIX_OKX = {}     # dernier relevé OKX (en dollars), vide si OKX n'a pas répondu
DE_SECOURS = set()  # actifs dont le prix principal vient d'OKX à ce relevé
MUETTES = set()     # sources qui n'ont pas répondu à ce relevé


def relever_okx(usdt_kraken=None):
    """Prix OKX en dollars. Un seul appel pour toutes les paires."""
    d = get_json("https://www.okx.com/api/v5/market/tickers?instType=SPOT")
    m = {x["instId"]: x for x in d.get("data", [])}
    out = {}
    if "USDT-USD" in m:
        out["USDT"] = float(m["USDT-USD"]["last"])
    usdt = usdt_kraken or out.get("USDT") or 1.0
    for actif, paire in OKX.items():
        if actif != "USDT" and paire in m and float(m[paire]["last"]) > 0:
            out[actif] = float(m[paire]["last"]) * usdt
    return out


def prix_kraken(t):
    """Dernier prix échangé, ramené entre le meilleur achat et la meilleure vente du moment : sur un marché peu
    actif (BNB, JUP), le dernier échange peut dater de plusieurs minutes et ne plus être le prix actuel."""
    dernier, achat, vente = float(t["c"][0]), float(t["b"][0]), float(t["a"][0])
    return min(max(dernier, achat), vente) if 0 < achat <= vente else dernier


def relever():
    global PRIX_OKX, DE_SECOURS
    prix = {}
    PRIX_OKX, DE_SECOURS = {}, set()
    MUETTES.clear()
    try:
        pairs = ",".join(p for p, _ in KRAKEN.values())
        d = get_json(f"https://api.kraken.com/0/public/Ticker?pair={pairs}")
        res = d.get("result", {})
        for actif, (_, noms) in KRAKEN.items():
            for n in noms:
                if n in res:
                    prix[actif] = prix_kraken(res[n])
                    break
    except Exception as e:
        print("Kraken en panne :", e, flush=True)
    if any(a not in prix for a in KRAKEN):
        MUETTES.add("Kraken")
    try:
        PRIX_OKX = relever_okx(prix.get("USDT"))
        for a, v in PRIX_OKX.items():
            if a not in prix:  # Kraken muet pour cet actif : OKX prend le relais
                prix[a] = v
                DE_SECOURS.add(a)
        if DE_SECOURS:
            print("Prix de secours OKX :", " ".join(sorted(DE_SECOURS)), flush=True)
    except Exception as e:
        print("OKX en panne :", e, flush=True)
    if not PRIX_OKX:
        MUETTES.add("OKX")
    try:
        d = get_json(f"https://lite-api.jup.ag/price/v3?ids={JLP_MINT}")
        prix["JLP"] = float(d[JLP_MINT]["usdPrice"])
    except Exception as e:
        print("Jupiter en panne :", e, flush=True)
        MUETTES.add("Jupiter")
    # Contrôle croisé : un prix Jupiter aberrant (relevé isolé faux) est écarté
    global DERNIER_JLP, JLP_SANS_AVIS
    if "JLP" in prix and DERNIER_JLP and abs(prix["JLP"] / DERNIER_JLP - 1) > 0.02:
        try:
            cg = float(get_json("https://api.coingecko.com/api/v3/simple/price?ids="
                                + COINGECKO["JLP"] + "&vs_currencies=usd")[COINGECKO["JLP"]]["usd"])
            JLP_SANS_AVIS = 0
            if abs(prix["JLP"] / cg - 1) > 0.02:
                print("JLP Jupiter écarté (désaccord avec CoinGecko)", flush=True)
                del prix["JLP"]
        except Exception as e:
            JLP_SANS_AVIS += 1
            if JLP_SANS_AVIS < JLP_SANS_AVIS_MAX:
                print("Contrôle JLP impossible, relevé écarté :", e, flush=True)
                del prix["JLP"]
    if "JLP" in prix:
        DERNIER_JLP, JLP_SANS_AVIS = prix["JLP"], 0
    manquants = [a for a in COINGECKO if a not in prix]
    if manquants:
        try:
            ids = ",".join(COINGECKO[a] for a in manquants)
            d = get_json(f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=usd")
            for a in manquants:
                if COINGECKO[a] in d:
                    prix[a] = float(d[COINGECKO[a]]["usd"])
        except Exception as e:
            print("CoinGecko en panne :", e, flush=True)
    return prix


def departager(prix):
    """{actif: prix du milieu de Kraken, OKX et Binance} pour les actifs où les deux premiers diffèrent de plus de 1 %.

    Une plateforme peut se figer en plein krach : sans troisième avis, son désaccord avec l'autre bloquerait l'alerte."""
    douteux = [a for a in BINANCE if a in prix and a not in DE_SECOURS and PRIX_OKX.get(a)
               and abs(prix[a] / PRIX_OKX[a] - 1) * 100 > alertes.ECART_CONFIRMATION]
    if not douteux:
        return {}
    try:
        noms = urllib.parse.quote(json.dumps([a + "USDT" for a in douteux], separators=(",", ":")))
        lus = get_json(f"https://data-api.binance.vision/api/v3/ticker/price?symbols={noms}", timeout=10)
        usdt = prix.get("USDT") or 1.0
        out = {x["symbol"][:-4]: sorted((prix[x["symbol"][:-4]], PRIX_OKX[x["symbol"][:-4]], float(x["price"]) * usdt))[1]
               for x in lus if float(x["price"]) > 0}
        print("Kraken et OKX en désaccord, départagés par Binance :", " ".join(sorted(out)), flush=True)
        return out
    except Exception as e:
        print("Kraken et OKX en désaccord, Binance en panne :", e, flush=True)
        return {}


def clotures_veille():
    """Clôture de la veille (journée UTC) sur Kraken, pour le candidat B du fil Trading."""
    out = {}
    hier = int(time.time() // 86400 - 1) * 86400
    for actif, (paire, _) in KRAKEN.items():
        if actif in ("USDC", "USDT"):
            continue
        try:
            d = get_json(f"https://api.kraken.com/0/public/OHLC?pair={paire}&interval=1440&since={hier - 86400}")
            for k, v in d.get("result", {}).items():
                if k != "last":
                    for bougie in v:
                        if int(bougie[0]) == hier:
                            out[actif] = float(bougie[4])
        except Exception as e:
            print("Clôture veille en échec :", actif, e, flush=True)
        time.sleep(1)
    return out


def poster(message, priorite, titre="Argent - Prix crypto"):
    """Un envoi vers le téléphone ; une erreur si ntfy le refuse."""
    req = urllib.request.Request(
        f"https://ntfy.sh/{os.environ['NTFY_TOPIC']}", data=message.encode(), method="POST",
        headers={"Authorization": f"Bearer {os.environ['NTFY_TOKEN']}", "Title": titre, "Priority": priorite})
    urllib.request.urlopen(req, timeout=15).read()


def ntfy(message, priorite="high", palier=None):
    """Prévient le téléphone : trois essais tout de suite, puis un à chaque minute (renvoyer).

    `palier` : le texte d'un palier est privé, il n'est jamais écrit dans le dépôt en attendant l'envoi."""
    print("Alerte envoyée (texte non affiché : le journal est public).", flush=True)
    if not os.environ.get("NTFY_TOKEN") or not os.environ.get("NTFY_TOPIC"):
        print("(ntfy non configuré)", flush=True)
        return
    erreur = None
    for i in range(1 if A_RENVOYER else 3):        # déjà en panne : un seul essai, la file fera le reste
        if i:
            time.sleep(5)
        try:
            poster(message, priorite)
            return
        except Exception as e:
            erreur = e
            print("ntfy en échec :", e, flush=True)
    A_RENVOYER.append({"t": time.time(), "texte": message, "priorite": priorite, "palier": palier})
    signaler_ntfy(f"envoi refusé ({erreur}). Le message n'est pas sur le téléphone : il sera retenté à chaque minute.")


def renvoyer():
    """Retente, en une seule notification, tout ce que ntfy a refusé."""
    A_RENVOYER[:] = [m for m in A_RENVOYER if time.time() - m["t"] < RENVOI_MAX_S]
    if not A_RENVOYER:
        return
    textes = [f"(En retard, ntfy était en panne. Prévu à {datetime.fromtimestamp(m['t'], alertes.PARIS):%H h %M}.) {m['texte']}"
              for m in A_RENVOYER]
    try:
        poster("\n".join(textes), max((m["priorite"] for m in A_RENVOYER), key=PRIORITES.index))
        print(f"ntfy de retour : {len(textes)} message(s) en retard envoyé(s).", flush=True)
        A_RENVOYER.clear()
    except Exception as e:
        print("ntfy toujours en échec :", e, flush=True)


DERNIER_SIGNAL_NTFY = 0


def signaler_ntfy(texte):
    """ntfy ne marche plus : réveille Claude (boîte aux lettres), au plus une fois par heure."""
    global DERNIER_SIGNAL_NTFY
    if time.time() - DERNIER_SIGNAL_NTFY < 3600:
        return
    DERNIER_SIGNAL_NTFY = time.time()
    reveiller("Problème ntfy : " + texte)


def verifier_jeton_ntfy():
    """Vérifie le jeton sans envoyer de notification (au démarrage de chaque tour)."""
    jeton = os.environ.get("NTFY_TOKEN")
    if not jeton:
        return
    req = urllib.request.Request("https://ntfy.sh/v1/account",
                                 headers={"Authorization": f"Bearer {jeton}"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
        print("Jeton ntfy valide.", flush=True)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            signaler_ntfy(f"le jeton est refusé par ntfy (code {e.code}) : les alertes n'arrivent plus.")
        else:
            print("Contrôle du jeton ntfy impossible :", e, flush=True)
    except Exception as e:
        print("Contrôle du jeton ntfy impossible :", e, flush=True)


def ajouter_ligne(fichier, entete, ligne):
    neuf = not os.path.exists(fichier)
    with open(fichier, "a", newline="") as f:
        w = csv.writer(f)
        if neuf:
            w.writerow(entete)
        w.writerow(ligne)


def noter_alerte(genre, actif, prix, detail, reveil=True):
    ajouter_ligne(F_ALERTES, ["horodatage_utc", "genre", "actif", "prix", "detail"],
                  [maintenant().strftime("%Y-%m-%d %H:%M"), genre, actif, prix, detail])
    if reveil:
        reveiller(f"Nouvelle alerte : {genre} {actif} (voir donnees/alertes.csv)")


def reveiller(texte):
    """Commentaire sur la boîte aux lettres (pull request) : réveille le fil Claude abonné."""
    jeton, depot, pr = (os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY"),
                        os.environ.get("BOITE_PR"))
    if not (jeton and depot and pr):
        return
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{depot}/issues/{pr}/comments",
            data=json.dumps({"body": texte}).encode(), method="POST",
            headers={"Authorization": f"Bearer {jeton}", "Accept": "application/vnd.github+json"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        print("Réveil en échec :", e, flush=True)


def sauver_relais(etat, arme, vigie, fin=False):
    """Mémoire transmise au tour suivant, pour ne pas repartir à zéro toutes les 5 h 40.
    Les prix récents n'y sont pas : ils sont relus dans l'archive à la minute.
    Un palier dont le message attend encore est réarmé (il repartira au tour suivant) : son texte est privé."""
    try:
        en_attente = {m["palier"] for m in A_RENVOYER}
        with open(F_RELAIS, "w") as f:
            json.dump({"t": time.time(), "arme": {k: v or k in en_attente for k, v in arme.items()},
                       "a_renvoyer": [m for m in A_RENVOYER if not m["palier"]], "muettes": etat.get("muettes", {}),
                       "vu": etat.get("vu", {}), "vigie": vigie.etat(),
                       "krach": etat["krach"].etat(avec_prix=fin) if "krach" in etat else {},
                       "boite": etat["boite"].etat() if "boite" in etat else {},
                       "jour": etat["jour"], "clotures": etat["clotures"],
                       "signale_b": sorted(etat["signale_b"]), "heure": etat["heure"]}, f)
    except Exception as e:
        print("Mémoire non sauvée :", e, flush=True)


def lire_json(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def lire_archive(fichier):
    """{instant: {actif: prix}} d'un fichier de l'archive à la minute ; {} s'il n'existe pas."""
    out = {}
    if os.path.exists(fichier):
        with open(fichier, newline="") as f:
            for l in csv.DictReader(f):
                t = datetime.strptime(l.pop("horodatage_utc"), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
                out.setdefault(t.timestamp(), {a: float(v) for a, v in l.items() if v})
    return out


def reprendre_relais(etat, arme):
    """Reprend la mémoire du tour précédent et rend la vigie, avec les prix des 50 dernières heures."""
    r = lire_json(F_RELAIS)
    recent = time.time() - r.get("t", 0) <= RELAIS_MAX_H * 3600
    if recent:
        arme.update({k: v for k, v in r.get("arme", {}).items() if k in arme})
        etat.update(vu=r.get("vu", {}), jour=r.get("jour"), clotures=r.get("clotures", {}), heure=r.get("heure"),
                    signale_b=set(r.get("signale_b", [])), muettes=r.get("muettes", {}))
        A_RENVOYER[:] = r.get("a_renvoyer", [])
    etat["krach"] = krach.Marche(r.get("krach") if recent else None)
    etat["boite"] = boite_noire.Boite(etat["krach"], r.get("boite"), reveiller)
    vigie = alertes.Vigie(r.get("vigie") if recent else None, lire_json(F_CONTEXTE))
    limite, n = time.time() - 50 * 3600, 0
    for jours in (3, 2, 1, 0):
        nom = (maintenant() - timedelta(days=jours)).strftime("%Y-%m-%d") + ".csv"
        okx = lire_archive(os.path.join(D_OKX, nom))
        for t, p in sorted(lire_archive(os.path.join(D_MINUTES, nom)).items()):
            if t >= limite:
                vigie.charger(t, p, okx.get(t))
                n += 1
    print(f"Mémoire du tour précédent {'reprise' if recent else 'absente'}, {n} minutes de prix relues.", flush=True)
    return vigie


def git(*ordre):
    """Code de sortie d'une commande git. Un réseau bloqué est coupé au bout de 30 s, la commande au bout de GIT_MAX_S."""
    try:
        return subprocess.run(["git", "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=30", *ordre],
                              cwd=ICI, timeout=GIT_MAX_S).returncode
    except subprocess.TimeoutExpired:
        verrou = os.path.join(ICI, ".git", "index.lock")       # laissé par la commande coupée, il bloquerait les suivantes
        if os.path.exists(verrou):
            os.remove(verrou)
        if ordre[0] == "pull":       # coupé au milieu : revenir sur la branche, sinon l'enregistrement suivant serait perdu
            subprocess.run(["git", "rebase", "--abort"], cwd=ICI, timeout=GIT_MAX_S)
        raise


def pousser(message):
    if not EN_SERVICE:
        return
    try:
        if git("add", "donnees"):
            raise RuntimeError("git add refusé")
        if git("diff", "--cached", "--quiet") == 0:
            return
        if git("commit", "-q", "-m", message):
            raise RuntimeError("git commit refusé")
        debut = time.time()
        for _ in range(3):
            if git("pull", "-q", "--rebase"):
                git("rebase", "--abort")
            if git("push", "-q") == 0:
                return
            if time.time() - debut > 60:       # dépôt injoignable : l'heure suivante enverra tout, les alertes passent avant
                break
            time.sleep(10)
        print("Enregistrement remis au prochain passage.", flush=True)
    except Exception as e:
        print("git en échec :", e, flush=True)


def empreinte_code():
    """Empreinte des scripts et du réglage des alertes, pour repérer une nouvelle version arrivée du dépôt."""
    h = hashlib.md5()
    for chemin in sorted(glob.glob(os.path.join(ICI, "*.py"))) + [os.path.join(ICI, "contexte_alertes.json")]:
        with open(chemin, "rb") as f:
            h.update(f.read())
    return h.hexdigest()


CODE = empreinte_code()                        # la version en marche


def derniere_heure_ecrite():
    """Dernière heure déjà notée dans le relevé horaire (pour ne pas l'écrire deux fois après un relais)."""
    try:
        with open(F_PRIX) as f:
            lignes = f.read().splitlines()
        return lignes[-1].split(",")[0] if len(lignes) > 1 else None
    except FileNotFoundError:
        return None


def main():
    os.makedirs(os.path.dirname(F_PRIX), exist_ok=True)
    if EN_SERVICE and not (os.environ.get("NTFY_TOKEN") and os.environ.get("NTFY_TOPIC")):
        print("Secrets NTFY_TOKEN / NTFY_TOPIC absents : arrêt.", flush=True)
        return 1
    verifier_jeton_ntfy()
    if os.environ.get("GITHUB_EVENT_NAME") == "push":
        ntfy("Surveillance des prix mise à jour et redémarrée : relevé chaque minute.", priorite="low")
    try:
        paliers = json.loads(os.environ.get("PALIERS") or "[]")
    except json.JSONDecodeError:
        paliers = []
        ntfy("Le réglage PALIERS est illisible : les paliers ne sont pas surveillés.")
    arme = {p["id"]: True for p in paliers}
    etat = {"echecs": 0, "aveugle": False, "heure": None, "jour": None, "clotures": {}, "signale_b": set()}
    rattrapage.tout(ACTIFS, KRAKEN, OKX, demarrage=True)
    collectes.compresser()
    pousser("Rattrapage des trous du relevé")  # sans effet s'il n'y avait rien à rattraper
    vigie = reprendre_relais(etat, arme)
    boite = etat["boite"]
    boite.start()
    etat["heure"] = derniere_heure_ecrite() or etat["heure"]  # jamais deux lignes pour la même heure
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: ARRET.set())
    fin = time.time() + DUREE_MAX_MIN * 60
    une_fois = bool(os.environ.get("UNE_FOIS"))
    # première minute pas encore relevée (le tour précédent a pu écrire la minute en cours)
    minute = time.time() // INTERVALLE_S * INTERVALLE_S + (0 if une_fois else INTERVALLE_S)
    erreurs = 0

    while (minute < fin or boite.occupee() and minute < fin + PROLONGATION_S) and not ARRET.is_set():
        if ARRET.wait(max(0, minute + DECALAGE_S - time.time())):
            break
        try:
            tour(minute, paliers, arme, vigie, etat)
            erreurs = 0
        except Exception as e:
            erreurs += 1
            print("Erreur dans un tour :", type(e).__name__, e, flush=True)
            if erreurs == ERREURS_MAX:
                ntfy(f"La surveillance des prix échoue depuis {ERREURS_MAX} minutes ({type(e).__name__}). Les alertes ne "
                     "partent peut-être plus, le fil est prévenu.")
                reveiller(f"Erreur à chaque minute dans surveiller.py : {type(e).__name__} (voir le journal du passage).")
        if une_fois:
            break
        suivante = max(minute + INTERVALLE_S, time.time() // INTERVALLE_S * INTERVALLE_S)
        if suivante > minute + INTERVALLE_S:
            print(f"Tour trop long : {int((suivante - minute) // INTERVALLE_S) - 1} minute(s) sautée(s).", flush=True)
        minute = suivante
    if ARRET.is_set():
        print("Arrêt demandé : enregistrement avant de quitter.", flush=True)
    renvoyer()
    boite.fermer()
    sauver_relais(etat, arme, vigie, fin=True)
    pousser("Mémoire pour le tour suivant")
    return 0


def archiver(horodatage, prix):
    """Archive à la minute (14/12/2026) : plus hauts et plus bas exacts, prix à la minute pour la comptabilité.
    Enregistrée avec le relevé horaire (pas de poussée en plus). Une erreur ici ne doit pas empêcher les alertes."""
    try:
        for dossier, actifs, lus in ((D_MINUTES, ACTIFS, prix), (D_OKX, ACTIFS_OKX, PRIX_OKX)):
            if lus:
                os.makedirs(dossier, exist_ok=True)
                ajouter_ligne(os.path.join(dossier, horodatage[:10] + ".csv"), ["horodatage_utc"] + actifs,
                              [horodatage] + [fmt(lus[a]) if a in lus else "" for a in actifs])
    except Exception as e:
        print("Archive en échec :", type(e).__name__, e, flush=True)


def compter_muettes(etat):
    """Une source qui ne répond plus depuis une heure (paire renommée, adresse fermée) : l'autre fait le travail, mais le
    fil doit le savoir."""
    muettes = etat.setdefault("muettes", {})
    for source in ("Kraken", "OKX", "Jupiter"):
        muettes[source] = muettes.get(source, 0) + 1 if source in MUETTES else 0
        if muettes[source] == MUETTE_MIN:
            reveiller(f"{source} ne répond plus, au moins pour un actif, depuis {MUETTE_MIN} minutes : la surveillance "
                      "continue avec les autres sources (voir le journal).")


def effondrement(marche, t, prix, etat):
    """Tout le marché tombe-t-il d'un coup (krach.py) ? `marche` : lecture lancée en même temps que celle des prix. Jamais bloquant."""
    try:
        return etat.setdefault("krach", krach.Marche()).examiner(t, marche.result(timeout=3), prix)
    except Exception as e:
        print("Marché entier en échec :", type(e).__name__, e, flush=True)
        return []


def tour(t, paliers, arme, vigie, etat):
    """Relevé et contrôles d'une minute ; `t` est la minute pleine, qui date tout ce qui est écrit."""
    marche = krach.demander()
    prix = relever()
    quand = datetime.fromtimestamp(t, timezone.utc)
    horodatage, jour = quand.strftime("%Y-%m-%d %H:%M"), quand.strftime("%Y-%m-%d")

    archiver(horodatage, prix)      # avant tout le reste

    # Panne des sources
    if len(prix) < len(ACTIFS) // 2:
        etat["echecs"] += 1
        if etat["echecs"] >= 10 and not etat["aveugle"]:
            etat["aveugle"] = True
            ntfy("Les sources de prix ne répondent plus depuis 10 min : surveillance aveugle.")
            noter_alerte("panne", "-", "", "sources muettes 10 min")
    else:
        if etat["aveugle"]:
            ntfy("Les sources de prix répondent de nouveau.", priorite="default")
        etat["echecs"], etat["aveugle"] = 0, False
    compter_muettes(etat)

    # Paliers
    for p in paliers:
        a, sens, seuil = p["actif"], p["sens"], float(p["prix"])
        if a not in prix:
            continue
        v = prix[a]
        touche = v <= seuil if sens == "<=" else v >= seuil
        vu = etat.setdefault("vu", {})
        confirme = touche and vu.get(p["id"], False)  # 2 relevés de suite
        vu[p["id"]] = touche
        if confirme and arme[p["id"]]:
            arme[p["id"]] = False
            texte = p.get("texte", "")
            ntfy(f"PALIER {p['id']} : {a} = {fmt(v)} $ ({sens} {fmt(seuil)} $). {texte}",
                 priorite=p.get("priorite", "urgent"), palier=p["id"])
            noter_alerte("palier", a, fmt(v), p["id"])
            pousser(f"Alerte palier {p['id']}")
        elif not touche and not arme[p["id"]]:
            marge = seuil * MARGE_REARMEMENT
            if (sens == "<=" and v > seuil + marge) or (sens == ">=" and v < seuil - marge):
                arme[p["id"]] = True

    # Candidat B du fil Trading : prix <= 80 % de la clôture de la veille (sans alerte téléphone)
    if jour != etat["jour"]:
        etat["jour"], etat["clotures"], etat["signale_b"] = jour, clotures_veille(), set()
    for a, c in etat["clotures"].items():
        if a in prix and a not in etat["signale_b"] and prix[a] <= 0.8 * c:
            etat["signale_b"].add(a)
            noter_alerte("trading_b", a, fmt(prix[a]), f"{a} <= 80 % de la cloture de la veille ({fmt(c)} $)")
            pousser(f"Info trading B {a}")

    # Mouvements anormaux (alertes.py) : une seule notification et un seul réveil par minute
    nouvelles = effondrement(marche, t, prix, etat) + vigie.examiner(t, prix, PRIX_OKX, DE_SECOURS, departager(prix))
    if nouvelles:
        texte, priorite = alertes.message(nouvelles)
        if texte:
            ntfy(texte, priorite=priorite)
        for a in nouvelles:
            noter_alerte(a.genre, a.actif, fmt(a.prix) if a.prix else "", a.texte, reveil=False)
        a_signaler = [f"{a.genre} {a.actif}" for a in nouvelles if a.genre != "hausse_48h"]
        if a_signaler:
            reveiller("Nouvelle alerte : " + ", ".join(a_signaler) + " (voir donnees/alertes.csv)")
        pousser("Alerte " + ", ".join(f"{a.genre} {a.actif}" for a in nouvelles))
    renvoyer()
    if "boite" in etat and etat["boite"].a_publier:
        etat["boite"].a_publier = False
        sauver_relais(etat, arme, vigie)       # avec la revente à enregistrer dans 48 heures
        pousser("Boîte noire d'un effondrement (boite_noire.py)")

    # Collectes de marché (carnets Hyperliquid, fortes baisses Kraken) : jamais bloquantes
    suivi = ""
    try:
        suivi = collectes.tout(horodatage)
    except Exception as e:
        print("Collectes en échec :", e, flush=True)

    # Relevé horaire
    heure = quand.strftime("%Y-%m-%d %H:00")
    if heure != etat["heure"] and prix:
        etat["heure"] = heure
        ajouter_ligne(F_PRIX, ["horodatage_utc"] + ACTIFS,
                      [heure] + [fmt(prix[a]) if a in prix else "" for a in ACTIFS])
        rattrapage.tout(ACTIFS, KRAKEN, OKX)
        sauver_relais(etat, arme, vigie)       # si la machine est perdue, le tour suivant repart d'ici
        pousser(f"Prix {heure}")
        if empreinte_code() != CODE and not ("boite" in etat and etat["boite"].occupee()):     # l'enregistrement a ramené une nouvelle version du script
            print("Nouvelle version du script : place au tour suivant.", flush=True)
            ARRET.set()

    print(horodatage[11:], " ".join(f"{a}={fmt(prix[a])}" for a in ACTIFS if a in prix),
          f"| okx={len(PRIX_OKX)}", suivi, f"| {time.time() - t:.0f} s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
