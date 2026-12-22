"""Rattrapage automatique des trous dans les relevés (ajouté le 20/12/2026).

- Minutes : les minutes absentes des 12 dernières heures de donnees/minutes/ sont complétées avec
  l'ouverture de la bougie 1 minute de Kraken (JLP : bougies de Jupiter, puis DefiLlama à 2 min 30 près, sinon vide).
- Minutes plus anciennes (longue panne, 29 jours au plus) : ouverture de la bougie 1 minute de Binance, ramenée
  en dollars avec l'USDT d'OKX à la même minute. Vérifié seulement au démarrage d'un tour.
- Cases JLP vides (Jupiter muet au moment du relevé) : dernier échange connu avant la minute, chez Jupiter.
- Deuxième source (donnees/okx/) : ouverture de la bougie 1 minute d'OKX, même calcul que le relevé.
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
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ICI = os.path.dirname(os.path.abspath(__file__))
D_MINUTES = os.path.join(ICI, "donnees", "minutes")
D_OKX = os.path.join(ICI, "donnees", "okx")
D_HIP3 = os.path.join(ICI, "donnees", "hip3")
F_PRIX = os.path.join(ICI, "donnees", "prix_horaires.csv")
F_JOURNAL = os.path.join(ICI, "donnees", "rattrapages.csv")
JLP = "solana:27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4"
BINANCE = "https://data-api.binance.vision/api/v3/klines?symbol={}USDT&interval=1m&limit=1000&startTime={}&endTime={}"
JUPITER = "https://datapi.jup.ag/v2/charts/{}?interval=1_MINUTE&to={}&candles={}&type=price&quote=usd"
OKX = "https://www.okx.com/api/v5/market/history-candles?instId={}&bar=1m&limit=100&after={}&before={}"
FORMAT = "%Y-%m-%d %H:%M"


def _json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "lecteur/1.0"})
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


def _jlp_jupiter(trous):
    """{minute: dernier échange du JLP avant cette minute, 10 min au plus} d'après les bougies d'une minute de Jupiter."""
    out, reste = {}, sorted(trous)
    while reste:
        lot = [t for t in reste if t < reste[0] + 900 * 60]
        reste = reste[len(lot):]
        try:
            d = _json(JUPITER.format(JLP.split(":")[1], lot[-1] * 1000, (lot[-1] - lot[0]) // 60 + 15))
            clotures = {int(c["time"]): float(c["close"]) for c in d.get("candles", [])}
        except Exception as e:
            print("Bougies de Jupiter en échec :", e, flush=True)
            continue
        for t in lot:
            recul = next((r for r in range(60, 660, 60) if t - r in clotures), None)
            if recul:
                out[t] = clotures[t - recul]
    return out


def _jlp_minutes(trous):
    """{minute: prix du JLP} : bougies de Jupiter, puis DefiLlama à 2 min 30 près (100 minutes par demande)."""
    out = _jlp_jupiter(trous)
    trous = [t for t in trous if t not in out]
    for i in range(0, len(trous), 100):
        lot = [t + 30 for t in trous[i:i + 100]]
        try:
            d = _json("https://coins.llama.fi/batchHistorical?searchWidth=150&coins="
                      + urllib.parse.quote(json.dumps({JLP: lot})))
            prix = [p for p in d.get("coins", {}).get(JLP, {}).get("prices", []) if p.get("confidence", 0) >= 0.9]
        except Exception as e:
            print("DefiLlama en échec :", e, flush=True)
            continue
        for t in lot:
            proche = min(prix, key=lambda p: abs(p["timestamp"] - t), default=None)
            if proche and abs(proche["timestamp"] - t) <= 150:
                out[t - 30] = float(proche["price"])
    return out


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
    ajoutees, jlp = 0, _jlp_minutes(trous) if "JLP" in actifs else {}
    for t in trous:
        valeurs = {"JLP": jlp[t]} if t in jlp else {}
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
        _noter("minutes", trous[0], trous[-1], ajoutees, "Kraken bougies 1 min (ouverture) ; JLP bougies Jupiter")
    return ajoutees


def _fenetres(trous, minutes_max):
    """Trous regroupés en périodes [premier, dernier] d'au plus `minutes_max` minutes : une demande par période."""
    out = []
    for t in trous:
        if out and t - out[-1][0] < minutes_max * 60:
            out[-1][1] = t
        else:
            out.append([t, t])
    return out


def _ouvertures_okx(paire, trous):
    """{minute: prix d'ouverture} chez OKX pour les minutes demandées."""
    out = {}
    for a, b in _fenetres(trous, 100):
        for l in _json(OKX.format(paire, (b + 60) * 1000, (a - 60) * 1000)).get("data", []):
            out[int(l[0]) // 1000] = float(l[1])
        time.sleep(0.12)
    return out


def _ouvertures_binance(actif, trous):
    out = {}
    for a, b in _fenetres(trous, 1000):
        for l in _json(BINANCE.format(actif, a * 1000, b * 1000)):
            out[int(l[0]) // 1000] = float(l[1])
    return out


def _absentes(dossier, debut, fin):
    """Minutes absentes d'une archive entre deux instants, et ses fichiers {jour: (entête, lignes)}. Rien avant le premier relevé."""
    fichiers = {_texte(t)[:10]: None for t in range(debut - debut % 86400, fin + 1, 86400)}
    for j in fichiers:
        fichiers[j] = _lire(os.path.join(dossier, j + ".csv"))
    presents = set().union(*(l for _, l in fichiers.values()))
    if not presents:
        return [], fichiers
    return [t for t in range(max(debut, min(presents)), fin + 1, 60) if t not in presents], fichiers


def anciennes(actifs, jours=29):
    """Complète les minutes absentes depuis plus de 12 h (longue panne). Renvoie le nombre de lignes ajoutées."""
    maintenant = int(time.time() // 60) * 60
    trous, fichiers = _absentes(D_MINUTES, maintenant - jours * 86400, maintenant - 12 * 3600)
    if not trous:
        return 0
    usdt = _ouvertures_okx("USDT-USD", trous)
    ouvertures = {}
    for a in actifs:
        if a not in ("USDT", "JLP"):
            try:
                ouvertures[a] = _ouvertures_binance(a, trous)
            except Exception as e:
                print("Rattrapage : bougies Binance indisponibles pour", a, e, flush=True)
    jlp = _jlp_minutes(trous) if "JLP" in actifs else {}
    ajoutees, touches = 0, set()
    for t in trous:
        if t not in usdt:
            continue
        valeurs = {a: o[t] * usdt[t] for a, o in ouvertures.items() if t in o}
        valeurs["USDT"] = usdt[t]
        if len(valeurs) < len(actifs) // 2:
            continue
        if t in jlp:
            valeurs["JLP"] = jlp[t]
        jour = _texte(t)[:10]
        entete, lignes = fichiers[jour]
        if entete is None:
            entete, lignes = fichiers[jour] = (["horodatage_utc"] + actifs, {})
        lignes[t] = [_texte(t)] + [_fmt(valeurs[a]) if a in valeurs else "" for a in entete[1:]]
        touches.add(jour)
        ajoutees += 1
    for jour in touches:
        _ecrire(os.path.join(D_MINUTES, jour + ".csv"), *fichiers[jour])
    if ajoutees:
        _noter("minutes", trous[0], trous[-1], ajoutees, "Binance bougies 1 min (ouverture) x USDT d'OKX ; JLP bougies Jupiter")
    return ajoutees


def jlp_vides(jours):
    """Remplit les cases JLP restées vides dans donnees/minutes/. Renvoie le nombre de cases remplies."""
    maintenant = int(time.time() // 60) * 60
    _, fichiers = _absentes(D_MINUTES, maintenant - int(jours * 86400), maintenant - 300)
    vides = {}
    for jour, (entete, lignes) in fichiers.items():
        if entete and "JLP" in entete:
            col = entete.index("JLP")
            vides.update({t: (jour, col) for t, l in lignes.items() if len(l) > col and not l[col] and t <= maintenant - 300})
    prix = _jlp_minutes(sorted(vides)) if vides else {}
    for t, p in prix.items():
        jour, col = vides[t]
        fichiers[jour][1][t][col] = _fmt(p)
    for jour in {vides[t][0] for t in prix}:
        _ecrire(os.path.join(D_MINUTES, jour + ".csv"), *fichiers[jour])
    if prix:
        _noter("minutes (JLP)", min(prix), max(prix), len(prix), "Jupiter bougies 1 min (dernier échange avant la minute)")
    return len(prix)


def deuxieme_source(paires, jours):
    """Complète et dédoublonne donnees/okx/. `paires` : {actif: paire OKX}. Renvoie le nombre de lignes ajoutées."""
    maintenant = int(time.time() // 60) * 60
    trous, fichiers = _absentes(D_OKX, maintenant - int(jours * 86400), maintenant - 120)
    ouvertures = {a: _ouvertures_okx(p, trous) for a, p in paires.items()} if trous else {}
    prix = _absentes(D_MINUTES, maintenant - int(jours * 86400), maintenant)[1] if trous else {}
    ajoutees, touches, doubles = 0, set(), 0
    for t in trous:
        jour = _texte(t)[:10]
        entete, lignes = fichiers[jour]
        e_prix, l_prix = prix.get(jour) or (None, {})
        du_releve = dict(zip(e_prix, l_prix[t])).get("USDT") if t in l_prix else None
        usdt = float(du_releve or 0) or ouvertures["USDT"].get(t)
        valeurs = {a: o[t] * (1 if a == "USDT" else usdt) for a, o in ouvertures.items() if t in o and usdt}
        if len(valeurs) < len(paires) // 2 or entete is None:
            continue
        lignes[t] = [_texte(t)] + [_fmt(valeurs[a]) if a in valeurs else "" for a in entete[1:]]
        touches.add(jour)
        ajoutees += 1
    for jour in fichiers:
        n = _doublons(os.path.join(D_OKX, jour + ".csv"))
        if n:
            doubles += n
            touches.add(jour)
    for jour in touches:
        _ecrire(os.path.join(D_OKX, jour + ".csv"), *fichiers[jour])
    if ajoutees:
        _noter("okx", trous[0], trous[-1], ajoutees, "OKX bougies 1 min (ouverture)")
    if doubles:
        print(f"Deuxième source : {doubles} ligne(s) en double retirée(s).", flush=True)
    return ajoutees


def doublons_hip3(jours=2):
    """Garde un seul relevé par minute et par marché dans donnees/hip3/ (les carnets passés ne se rattrapent pas)."""
    retirees = 0
    for k in range(jours + 1):
        fichier = os.path.join(D_HIP3, _texte(int(time.time()) - k * 86400)[:10] + ".csv")
        if not os.path.exists(fichier):
            continue
        with open(fichier, newline="") as f:
            lignes = f.readlines()
        vues, garde = set(), []
        for l in lignes:
            cle = tuple(l.split(",", 2)[:2])
            if cle not in vues:
                vues.add(cle)
                garde.append(l)
        if len(garde) < len(lignes):
            with open(fichier + ".tmp", "w", newline="") as f:
                f.writelines(garde)
            os.replace(fichier + ".tmp", fichier)
            retirees += len(lignes) - len(garde)
    if retirees:
        print(f"Carnets Hyperliquid : {retirees} ligne(s) en double retirée(s).", flush=True)
    return 0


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


def tout(actifs, kraken, okx, demarrage=False):
    """Un passage : les 12 dernières heures chaque heure, tout l'historique récent au démarrage d'un tour."""
    travaux = [("minutes", lambda: minutes(actifs, kraken)), ("heures", lambda: heures(actifs, kraken)),
               ("cases JLP vides", lambda: jlp_vides(29 if demarrage else 0.5)),
               ("minutes de la deuxième source", lambda: deuxieme_source(okx, 29 if demarrage else 0.5))]
    if demarrage:
        travaux[1:1] = [("minutes anciennes", lambda: anciennes(actifs)), ("doublons Hyperliquid", doublons_hip3)]
    total = 0
    for nom, travail in travaux:
        try:
            n = travail()
            if n:
                print(f"Rattrapage des {nom} : {n} ligne(s) ajoutée(s).", flush=True)
            total += n
        except Exception as e:
            print(f"Rattrapage des {nom} en échec :", e, flush=True)
    return total
