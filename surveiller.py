#!/usr/bin/env python3
"""Surveillance des prix crypto, sans IA (relevé chaque minute).

Toutes les minutes : relève les prix, alerte sur le téléphone (ntfy) si un palier
est touché ou si un prix bouge anormalement vite.
Toutes les heures : note les prix dans donnees/prix_horaires.csv et pousse le dépôt.
Toutes les minutes aussi : archive des prix dans donnees/minutes/AAAA-MM-JJ.csv (un fichier par jour UTC).

Réglages secrets (GitHub Secrets, jamais dans ce fichier) :
  NTFY_TOKEN  jeton ntfy
  NTFY_TOPIC  nom du canal ntfy
  PALIERS     liste JSON des paliers, par ex.
              [{"id":"P1","actif":"JLP","sens":"<=","prix":3.05,"texte":"..."}]
"""
import csv
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone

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
JLP_MINT = "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4"
COINGECKO = {"JLP": "jupiter-perpetuals-liquidity-provider-token", "BNB": "binancecoin",
             "HYPE": "hyperliquid", "JUP": "jupiter-exchange-solana"}

# Volatilité anormale : variation en % sur 1 h et sur 15 min
SEUIL_1H = {"BTC": 4, "ETH": 5, "SOL": 6, "BNB": 5, "XRP": 6, "HYPE": 7, "JUP": 8}  # JLP retiré le 17/12/2026 (relevé seulement) ; remettre "JLP": 3 au besoin
SEUIL_15M = {k: round(v * 0.6, 1) for k, v in SEUIL_1H.items()}
# Baisse rapide sur 4 h (ajoutée le 14/12) : une chute de -9 % en 8 h a déjà eu lieu.
SEUIL_4H = {}  # désactivée le 15/12/2026 (plus de position concernée) ; remettre {"JLP": 4} au besoin
HISTO_MIN = 250  # minutes de prix gardées en mémoire (4 h + marge)
ECART_STABLE = 0.5  # % d'écart à 1 $ pour USDC / USDT
PAUSE_ALERTE_MIN = 60  # pas deux alertes du même genre sur le même actif en moins d'1 h
MARGE_REARMEMENT = 0.005  # un palier se réarme quand le prix repasse 0,5 % de l'autre côté

INTERVALLE_S = 60
DERNIER_JLP = None
DUREE_MAX_MIN = int(os.environ.get("DUREE_MAX_MIN", "340"))
ICI = os.path.dirname(os.path.abspath(__file__))
F_PRIX = os.path.join(ICI, "donnees", "prix_horaires.csv")
F_ALERTES = os.path.join(ICI, "donnees", "alertes.csv")
D_MINUTES = os.path.join(ICI, "donnees", "minutes")  # archive : un fichier par jour UTC (AAAA-MM-JJ.csv)
F_RELAIS = os.path.join(ICI, "donnees", "etat_relais.json")
RELAIS_MAX_MIN = 30  # mémoire reprise si le tour précédent s'est arrêté il y a moins de 30 min


def maintenant():
    return datetime.now(timezone.utc)


def get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "surveillance-prix/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def relever():
    prix = {}
    try:
        pairs = ",".join(p for p, _ in KRAKEN.values())
        d = get_json(f"https://api.kraken.com/0/public/Ticker?pair={pairs}")
        res = d.get("result", {})
        for actif, (_, noms) in KRAKEN.items():
            for n in noms:
                if n in res:
                    prix[actif] = float(res[n]["c"][0])
                    break
    except Exception as e:
        print("Kraken en panne :", e, flush=True)
    try:
        d = get_json(f"https://lite-api.jup.ag/price/v3?ids={JLP_MINT}")
        prix["JLP"] = float(d[JLP_MINT]["usdPrice"])
    except Exception as e:
        print("Jupiter en panne :", e, flush=True)
    # Contrôle croisé : un prix Jupiter aberrant (relevé isolé faux) est écarté
    global DERNIER_JLP
    if "JLP" in prix and DERNIER_JLP and abs(prix["JLP"] / DERNIER_JLP - 1) > 0.02:
        try:
            cg = float(get_json("https://api.coingecko.com/api/v3/simple/price?ids="
                                + COINGECKO["JLP"] + "&vs_currencies=usd")[COINGECKO["JLP"]]["usd"])
            if abs(prix["JLP"] / cg - 1) > 0.02:
                print("JLP Jupiter écarté (désaccord avec CoinGecko)", flush=True)
                del prix["JLP"]
        except Exception as e:
            print("Contrôle JLP impossible, relevé écarté :", e, flush=True)
            del prix["JLP"]
    if "JLP" in prix:
        DERNIER_JLP = prix["JLP"]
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


def ntfy(message, priorite="high", titre="Argent - Prix crypto"):
    jeton, canal = os.environ.get("NTFY_TOKEN"), os.environ.get("NTFY_TOPIC")
    print("Alerte envoyée (texte non affiché : le journal est public).", flush=True)
    if not jeton or not canal:
        print("(ntfy non configuré)", flush=True)
        return
    req = urllib.request.Request(
        f"https://ntfy.sh/{canal}", data=message.encode(), method="POST",
        headers={"Authorization": f"Bearer {jeton}", "Title": titre, "Priority": priorite})
    erreur = None
    for _ in range(3):
        try:
            urllib.request.urlopen(req, timeout=15).read()
            return
        except Exception as e:
            erreur = e
            print("ntfy en échec :", e, flush=True)
            time.sleep(5)
    signaler_ntfy(f"Envoi ntfy en échec après 3 essais ({erreur}). Message non reçu sur le téléphone.")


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


def noter_alerte(genre, actif, prix, detail):
    ajouter_ligne(F_ALERTES, ["horodatage_utc", "genre", "actif", "prix", "detail"],
                  [maintenant().strftime("%Y-%m-%d %H:%M"), genre, actif, prix, detail])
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


def sauver_relais(etat, arme, derniere_alerte, histo):
    """Mémoire transmise au tour suivant, pour ne pas repartir à zéro toutes les 5 h 40."""
    try:
        with open(F_RELAIS, "w") as f:
            json.dump({"t": time.time(), "histo": list(histo), "arme": arme,
                       "vu": etat.get("vu", {}), "anormaux": [list(x) for x in etat.get("anormaux", set())],
                       "derniere_alerte": {f"{a}|{g}": t for (a, g), t in derniere_alerte.items()},
                       "jour": etat["jour"], "clotures": etat["clotures"],
                       "signale_b": sorted(etat["signale_b"]), "heure": etat["heure"]}, f)
    except Exception as e:
        print("Mémoire non sauvée :", e, flush=True)


def reprendre_relais(etat, arme, derniere_alerte, histo):
    try:
        with open(F_RELAIS) as f:
            r = json.load(f)
    except (FileNotFoundError, ValueError):
        return
    if time.time() - r.get("t", 0) > RELAIS_MAX_MIN * 60:
        return
    for ts, pr in r.get("histo", []):
        histo.append((ts, pr))
    for k, v in r.get("arme", {}).items():
        if k in arme:
            arme[k] = v
    etat["vu"] = r.get("vu", {})
    etat["anormaux"] = {tuple(x) for x in r.get("anormaux", [])}
    for k, t in r.get("derniere_alerte", {}).items():
        a, g = k.split("|", 1)
        derniere_alerte[(a, g)] = t
    etat.update(jour=r.get("jour"), clotures=r.get("clotures", {}), heure=r.get("heure"),
                signale_b=set(r.get("signale_b", [])))
    print(f"Mémoire du tour précédent reprise ({len(histo)} relevés).", flush=True)


def pousser(message):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(["git", "add", "donnees"], cwd=ICI, check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ICI).returncode == 0:
            return
        subprocess.run(["git", "commit", "-q", "-m", message], cwd=ICI, check=True)
        for _ in range(3):
            if subprocess.run(["git", "pull", "-q", "--rebase"], cwd=ICI).returncode != 0:
                subprocess.run(["git", "rebase", "--abort"], cwd=ICI)
            if subprocess.run(["git", "push", "-q"], cwd=ICI).returncode == 0:
                return
            time.sleep(10)
    except Exception as e:
        print("git en échec :", e, flush=True)


def fmt(p):
    return f"{p:.4f}".rstrip("0").rstrip(".") if p < 10 else f"{p:.2f}"


def prix_il_y_a(histo, minutes, actif, t):
    """Prix le plus proche d'il y a `minutes` (au moins 80 % de la durée écoulée)."""
    cible = t - minutes * 60
    meilleur = None
    for ts, pr in histo:
        if ts > t - minutes * 60 * 0.8:
            break
        if actif in pr:
            meilleur = (ts, pr[actif])
            if ts >= cible:
                break
    return meilleur[1] if meilleur else None


def main():
    os.makedirs(os.path.dirname(F_PRIX), exist_ok=True)
    if os.environ.get("GITHUB_ACTIONS") == "true" and not (os.environ.get("NTFY_TOKEN") and os.environ.get("NTFY_TOPIC")):
        print("Secrets NTFY_TOKEN / NTFY_TOPIC absents : arrêt.", flush=True)
        return 1
    verifier_jeton_ntfy()
    if os.environ.get("GITHUB_EVENT_NAME") == "push":
        ntfy("Surveillance des prix (re)démarrée : relevé chaque minute.", priorite="default")
    try:
        paliers = json.loads(os.environ.get("PALIERS") or "[]")
    except json.JSONDecodeError:
        paliers = []
        ntfy("Le réglage PALIERS est illisible : les paliers ne sont pas surveillés.")
    arme = {p["id"]: True for p in paliers}
    derniere_alerte = {}
    histo = deque()
    etat = {"echecs": 0, "aveugle": False, "heure": None, "jour": None, "clotures": {}, "signale_b": set()}
    reprendre_relais(etat, arme, derniere_alerte, histo)
    debut = time.time()

    while time.time() - debut < DUREE_MAX_MIN * 60:
        t = time.time()
        try:
            tour(t, paliers, arme, derniere_alerte, histo, etat)
        except Exception as e:
            print("Erreur dans un tour :", e, flush=True)
        if os.environ.get("UNE_FOIS"):
            break
        time.sleep(max(1, INTERVALLE_S - (time.time() - t)))
    sauver_relais(etat, arme, derniere_alerte, histo)
    pousser("Mémoire pour le tour suivant")
    return 0


def tour(t, paliers, arme, derniere_alerte, histo, etat):
    prix = relever()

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

    histo.append((t, prix))
    while histo and histo[0][0] < t - HISTO_MIN * 60:
        histo.popleft()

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
                 priorite=p.get("priorite", "urgent"))
            noter_alerte("palier", a, fmt(v), p["id"])
            pousser(f"Alerte palier {p['id']}")
        elif not touche and not arme[p["id"]]:
            marge = seuil * MARGE_REARMEMENT
            if (sens == "<=" and v > seuil + marge) or (sens == ">=" and v < seuil - marge):
                arme[p["id"]] = True

    # Candidat B du fil Trading : prix <= 80 % de la clôture de la veille (sans alerte téléphone)
    jour = maintenant().strftime("%Y-%m-%d")
    if jour != etat["jour"]:
        etat["jour"], etat["clotures"], etat["signale_b"] = jour, clotures_veille(), set()
    for a, c in etat["clotures"].items():
        if a in prix and a not in etat["signale_b"] and prix[a] <= 0.8 * c:
            etat["signale_b"].add(a)
            noter_alerte("trading_b", a, fmt(prix[a]), f"{a} <= 80 % de la cloture de la veille ({fmt(c)} $)")
            pousser(f"Info trading B {a}")

    # Volatilité anormale
    nouvelles = []
    for a in ACTIFS:
        if a not in prix:
            continue
        v = prix[a]
        if a in ("USDC", "USDT"):
            ecart = (v - 1) * 100
            if abs(ecart) >= ECART_STABLE:
                nouvelles.append((a, "decrochage", f"{a} à {v:.4f} $ ({ecart:+.2f} % du dollar)", v))
            continue
        for minutes, seuils in ((240, SEUIL_4H), (60, SEUIL_1H), (15, SEUIL_15M)):
            if a not in seuils:
                continue
            ancien = prix_il_y_a(histo, minutes, a, t)
            if not ancien:
                continue
            var = (v / ancien - 1) * 100
            if abs(var) >= seuils[a]:
                nouvelles.append((a, "volatilite",
                                  f"{a} {var:+.1f} % en {minutes} min ({fmt(ancien)} -> {fmt(v)} $)", v))
                break
    avant = etat.get("anormaux", set())
    etat["anormaux"] = {(a, g) for a, g, _, _ in nouvelles}
    for a, genre, texte, v in nouvelles:
        cle = (a, genre)
        if cle not in avant:  # attendre un 2e relevé de suite
            continue
        if t - derniere_alerte.get(cle, 0) < PAUSE_ALERTE_MIN * 60:
            continue
        derniere_alerte[cle] = t
        ntfy("Mouvement anormal : " + texte)
        noter_alerte(genre, a, fmt(v), texte)
        pousser(f"Alerte {genre} {a}")

    # Archive à la minute (ajoutée le 14/12/2026) : plus hauts et plus bas exacts, prix à la minute pour
    # la comptabilité. Enregistrée avec le relevé horaire (pas de poussée en plus).
    if prix:
        m = maintenant()
        os.makedirs(D_MINUTES, exist_ok=True)
        ajouter_ligne(os.path.join(D_MINUTES, m.strftime("%Y-%m-%d") + ".csv"), ["horodatage_utc"] + ACTIFS,
                      [m.strftime("%Y-%m-%d %H:%M")] + [fmt(prix[a]) if a in prix else "" for a in ACTIFS])

    # Relevé horaire
    heure = maintenant().strftime("%Y-%m-%d %H:00")
    if heure != etat["heure"] and prix:
        etat["heure"] = heure
        ajouter_ligne(F_PRIX, ["horodatage_utc"] + ACTIFS,
                      [heure] + [fmt(prix[a]) if a in prix else "" for a in ACTIFS])
        pousser(f"Prix {heure}")

    print(maintenant().strftime("%H:%M"), " ".join(f"{a}={fmt(prix[a])}" for a in ACTIFS if a in prix),
          flush=True)


if __name__ == "__main__":
    sys.exit(main())
