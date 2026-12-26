"""Pots des paris sportifs partagés sur Solana (données publiques de la chaîne) et prix publics des mêmes matchs, sans clé ni ordre.

Tant que le programme n'existe pas : une lecture toutes les 10 minutes, rien n'est noté. Dès qu'il existe, les comptes sont gardés bruts
(base64), pour pouvoir les relire même si leur format a changé. Un compte n'est noté que s'il a changé depuis sa dernière note : à la
minute dans les 65 minutes avant et les 5 minutes après l'heure de fermeture, tous les quarts d'heure sinon.
"""
import base64
import gzip
import json
import os
import struct
import time
import urllib.request

NOEUD = "https://api.mainnet-beta.solana.com"
PROGRAMME = "GVkd1ZdA48xCzBAffY9zFAezTfvxvDHwgr6SdMDyEKd1"
MARCHE = bytes([219, 190, 213, 55, 0, 227, 198, 154])     # signature d'un compte « Market »
FERMETURE = 83                                            # place de l'heure de fermeture dans le compte
SERIES = (10188, 10193, 10203, 10194, 10195, 10330, 10359)   # championnats chez Polymarket
_etat = {"ouvert": False, "notes": {}, "fermetures": {}}


def lire(url, corps=None):
    q = urllib.request.Request(url, data=json.dumps(corps).encode() if corps is not None else None,
                               headers={"User-Agent": "lecteur/1.0", "Content-Type": "application/json", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(q, timeout=20) as r:
        b = r.read()
    return json.loads(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b)


def solana(methode, *params):
    for essai in range(3):
        try:
            r = lire(NOEUD, {"jsonrpc": "2.0", "id": 1, "method": methode, "params": params})
            if "result" in r:
                return r["result"]
            erreur = RuntimeError(str(r.get("error"))[:100])
        except OSError as e:       # le nœud public refuse parfois une lecture : on insiste un peu
            erreur = e
        time.sleep(2 + 2 * essai)
    raise erreur


def comptes():
    filtre = {"memcmp": {"offset": 0, "bytes": base64.b64encode(MARCHE).decode(), "encoding": "base64"}}
    return {c["pubkey"]: c["account"]["data"][0] for c in solana("getProgramAccounts", PROGRAMME, {"encoding": "base64", "filters": [filtre]})}


def fermeture(brut):
    b = base64.b64decode(brut)
    return struct.unpack_from("<q", b, FERMETURE)[0] if len(b) >= FERMETURE + 8 else 0


def pots(minute):
    """Comptes changés depuis leur dernière note : [[adresse, contenu brut], ...]. Près d'une fermeture, la ligne est écrite même vide : elle
    dit que la lecture a eu lieu et que rien n'a bougé."""
    if not _etat["ouvert"]:
        if minute % 10 or solana("getAccountInfo", PROGRAMME, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}})["value"] is None:
            return []
        _etat["ouvert"] = True
    lus, t = comptes(), time.time()
    if not lus:
        if minute % 15 == 0:
            raise ValueError("programme présent, aucun marché reconnu")
        return []
    _etat["fermetures"] = {a: fermeture(b) for a, b in lus.items()}
    x = [[a, b] for a, b in lus.items() if _etat["notes"].get(a) != b and (minute % 15 == 0 or -300 <= _etat["fermetures"][a] - t <= 3900)]
    _etat["notes"].update(x)
    proche = any(-300 <= f - t <= 3900 for f in _etat["fermetures"].values())
    return [{"g": "pots", "n": len(lus), "x": x}] if x or proche else []


def cotes(minute):
    """Meilleurs prix d'achat et de vente des matchs qui commencent bientôt, si un pot va fermer : toutes les 5 minutes, puis à la minute."""
    t = time.time()
    reste = min((f - t for f in _etat["fermetures"].values() if f > t), default=None)
    if reste is None or reste > (3900 if minute % 5 == 0 else 240):
        return []
    iso = [time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t + s)) for s in (-600, 4500)]
    out = []
    for s in SERIES:
        for e in lire(f"https://gamma-api.polymarket.com/events?limit=100&closed=false&series_id={s}&start_time_min={iso[0]}&start_time_max={iso[1]}"):
            m = [[m.get("groupItemTitle"), m.get("bestBid"), m.get("bestAsk")] for m in e["markets"]
                 if m.get("sportsMarketType") == "moneyline" or (m.get("sportsMarketType") == "totals" and m["question"].endswith("O/U 2.5"))]
            if m:
                out.append([e["title"], e["startTime"], m, s])
    return [{"g": "cotes_foot", "x": out}] if out else []


def pots_et_cotes(minute):
    lignes = pots(minute)
    try:
        return lignes + cotes(minute)
    except Exception as e:       # une panne des cotes ne doit pas faire perdre les pots déjà marqués comme notés
        return lignes + [{"g": "panne", "quoi": "cotes_foot", "erreur": f"{type(e).__name__} {e}"[:120]}]


if __name__ == "__main__":
    print(pots_et_cotes(0) or "programme absent")
