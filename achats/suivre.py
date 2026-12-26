"""Gros achats de petits jetons annoncés sur cinq chaînes : ce qu'on en savait cinq minutes après l'annonce, puis ce qu'un achat simulé aurait rapporté.

    python3 achats/suivre.py DOSSIER                              nouvelles annonces, achats simulés, reventes à la fin prévue
    python3 achats/suivre.py DOSSIER 2026-11-01 2026-12-01        rejoue ces jours-là, dans un dossier vide
    python3 achats/suivre.py DOSSIER/petits petits                pareil, pour les seuls achats de 2 000 à 20 000 $ sur Ethereum

Aucun ordre réel, aucun compte, aucune clé : annonces, bassins et montants se lisent sur les chaînes, par des nœuds publics.

* CoW Swap (Ethereum, Base, Arbitrum, Gnosis) et ordres étalés Orbs de PancakeSwap et Thena (BNB Chain) : l'acheteur dépose son plan,
  puis il s'exécute par morceaux. Sont gardés les achats d'un seul jeton contre dollars, ETH, BTC ou BNB, prévus sur 30 minutes ou plus,
  d'au moins 2 000 $ (20 000 $ sur Ethereum), sauf les jetons qui copient une monnaie, l'or ou une action.
* Achat simulé : 1 000 $, puis 3 000 $ pour information, cinq minutes après l'annonce, au meilleur bassin ; revente au meilleur bassin à la
  fin prévue (65 minutes au moins, 72 heures au plus). Montants rendus par les contrats de cotation des bourses, au bloc exact.

Trois fichiers dans DOSSIER, une ligne par achat, jamais réécrits : annonces.jsonl, puis entrees.jsonl (ce qu'on sait à l'achat, noté avant de
connaître la suite), puis sorties.jsonl. etat.json dit où reprendre. Le tri par contrat Binance, la note et le jugement sont faits ailleurs.

Les petits achats d'Ethereum ont leur propre dossier : l'essai scellé du 23/12/2026 ne lit que les gros, et sa règle ne change pas.
"""
import calendar
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import chaine

MISES = (1000, 3000)
ATTENTE, DUREE_MIN = 300, 1800
SORTIE_MIN, SORTIE_MAX = 3900, 72 * 3600
PATIENCE = 24 * 3600                              # un achat ou une revente que tous les bassins refusent encore après ce délai est noté comme tel
TAILLE = {"Ethereum": 20000}                      # 2 000 $ ailleurs, et pour le suivi à part des petits
ACTIONS = "AAPL|AMD|AMZN|BABA|COIN|COST|CRCL|CSPX|GME|GOOGL|HOOD|INTC|JPM|LLY|META|MSFT|MSTR|NFLX|NVDA|ORCL|PLTR|QQQ|SNDK|SPY|TSLA|TSM|UNH|WMT|XOM"
COPIE = re.compile(r"(?i:USD|EUR|GBP|BRL|CHF|JPY|ETH|BTC|DAI|BPT|-LP|/|GOLD|XAU|PAXG|^(PT|YT|SY)-|^(UNI-V|CRV2|3CRV|AMM|BB-|50|80|SVB)"
                   r"|SOL$|^B?(" + ACTIONS + r")[BC]?$)|^[A-Z.]+(on|x)$|^x[A-Z]+x$")
COW, PLAN_COW = "0xfdaFc9d1902f4e0b84f65F49f244b32b31013b74", "6cf1e9ca41f7611def408122793c358a3d11e5a5"
ORBS, PLAN_ORBS = "0xa6F7444D2b92Aa9F94a2165c77aAF2B671e63994", "0xc89c7afb3b7aae6050ec036e1d630c7e5c61390047d1971bff0511d8918664c3"
PAUSE_ORBS = 92                                   # secondes entre deux exécutions quand aucune pause n'est demandée (mesuré sur 57 749 ordres)
GOPLUS = {"Ethereum": 1, "BNB Chain": 56, "Base": 8453, "Arbitrum": 42161, "Gnosis": 100}
RECUL = {"Ethereum": 40, "Base": 60, "Arbitrum": 400, "Gnosis": 20, "BNB Chain": 60}      # blocs laissés de côté : ils peuvent encore changer
FRAIS = {"BNB Chain": 0.30}                       # frais de réseau d'un aller-retour, en dollars ; 0,10 ailleurs, au prix du gaz sur Ethereum

# monnaies avec lesquelles on achète : S dollar, E ETH, B BTC, N BNB
PAYEES = {
    "Ethereum": {"S": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48 0xdac17f958d2ee523a2206206994597c13d831ec7 0x6b175474e89094c44da98b954eedeac495271d0f "
                      "0xdc035d45d973e3ec169d2276ddab16f1e407384f 0x9d39a5de30e57443bff2a8307a4256c8797a3497 0x4c9edd5852cd905f086c759e8383e09bff1e68b3 "
                      "0x83f20f44975d03b1b09e64809b757c47f942beea 0xf939e0a03fb07f59a73314e73794be0e57ac1b4e 0xa3931d71877c0e7a3148cb7eb4463524fec27fbd "
                      "0x40d16fc0246ad3160ccc09b8d0d3a2cd28ae6c2f 0x6c3ea9036406852006290770bedfcaba0e23a0e8 0x853d955acef822db058eb8505911ed77f175b99e "
                      "0x5f98805a4e8be255a32880fdec7f6728c6568ba0",
                 "E": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2 0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee 0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0 "
                      "0xae7ab96520de3a18e5e111b5eaab095312d7fe84 0xae78736cd615f374d3085123a210448e74fc6393 0xcd5fe23c85820f7b72d0926fc9b05b43e359b7ee "
                      "0xbf5495efe5db9ce00f80364c8b423567e58d2110",
                 "B": "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599 0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf 0x18084fba666a33d37592fa2633fd49a74dd93a88"},
    "Base": {"S": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913 0xfde4c96c8593536e31f229ea8f37b2ada2699bb2 0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca",
             "E": "0x4200000000000000000000000000000000000006 0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
             "B": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf"},
    "Arbitrum": {"S": "0xaf88d065e77c8cc2239327c5edb3a432268e5831 0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9 0xff970a61a04b1ca14834a43f5de4533ebddb5cc8 "
                      "0xda10009cbd5d07dd0cecc66161fc93d7c9000da1",
                 "E": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1 0x5979d7b546e38e414f7e9822514be443a4800529 0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
                 "B": "0x2f2a2543b76a4166549f7aab2e75bef0aefc5b0f"},
    "Gnosis": {"S": "0x2a22f9c3b484c3629090feed35f17ff8f88f76f0 0xe91d153e0b41518a2ce8dd3d7944fa863463a97d 0xaf204776c7245bf4147c2612bf6e5972ee483701 "
                    "0xfc421ad3c883bf9e7c4f42de845c4e4405799e73 0xddafbb505ad214d7b80b1f830fccc89b60fb7a83 0x4ecaba5870353805a9f068101a40e0f32ed605c6 "
                    "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
               "E": "0x6a023ccd1ff6f2045c3309768ead9e68f978f6e1 0x6c76971f98945ae98dd7d4dfca8711ebea946ea6"},
    "BNB Chain": {"S": "0x55d398326f99059ff775485246999027b3197955 0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d 0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d "
                       "0x1af3f329e8be154074d8769d1ffa4ee058b1dbc3 0xe9e7cea3dedca5984780bafc599bd69add087d56 0xc5f0f7b66764f6ec8c8dff7ba683102295e16409",
                  "N": "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c 0x0000000000000000000000000000000000000000",
                  "B": "0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c", "E": "0x2170ed0880ac9a755fd29b2688956bd959f933f8"}}
PAYEES = {ch: {ad: genre for genre, l in d.items() for ad in l.split()} for ch, d in PAYEES.items()}
MONNAIE = {"E": "ETH", "B": "BTC", "N": "BNB"}


def mots(donnees):
    return [donnees[2 + 64 * i:66 + 64 * i] for i in range((len(donnees) - 2) // 64)]


def plan_cow(j):
    """Un ordre étalé CoW Swap, lu dans son journal ; None si c'est un autre genre d'ordre."""
    m = mots(j["data"])
    if len(m) < 15 or m[1][-40:] != PLAN_COW:
        return None
    n, pas, depart, ts = int(m[11], 16), int(m[12], 16), int(m[10], 16), int(j["blockTimestamp"], 16)
    duree = n * pas
    fin = (depart if ts < depart < ts + 30 * 86400 else ts) + duree - ts
    return {"id": j["transactionHash"] + "-" + str(int(j["logIndex"], 16)), "tx": j["transactionHash"], "qui": "0x" + j["topics"][1][-40:],
            "bloc": int(j["blockNumber"], 16), "ts": ts, "vend": "0x" + m[5][-40:], "jeton": "0x" + m[6][-40:],
            "quantite": int(m[8], 16) * n, "mini": int(m[9], 16), "n": n, "duree": duree, "sortie": fin}


def plan_orbs(j):
    """Un ordre étalé Orbs (PancakeSwap, Thena), lu dans son journal."""
    m = mots(j["data"])
    a = m[int(m[0], 16) // 32:]
    total, part, ts = int(a[3], 16), int(a[4], 16), int(j["blockTimestamp"], 16)
    n = -(-total // part) if part else 1
    duree = min(n * (int(a[8], 16) + PAUSE_ORBS), int(a[6], 16) - ts)
    return {"id": j["transactionHash"] + "-" + str(int(j["logIndex"], 16)), "tx": j["transactionHash"], "qui": "0x" + j["topics"][2][-40:],
            "bloc": int(j["blockNumber"], 16), "ts": ts, "vend": "0x" + a[1][-40:], "jeton": "0x" + a[2][-40:],
            "quantite": total, "mini": int(a[5], 16), "n": n, "duree": duree, "sortie": duree}


def annonces(ch, debut, fin):
    """Plans d'achat annoncés entre deux blocs, contre une monnaie connue et sur 30 minutes ou plus."""
    lire, filtre = (plan_orbs, {"address": ORBS, "topics": [PLAN_ORBS]}) if ch == "BNB Chain" else (plan_cow, {"address": COW})
    journaux = chaine.journaux(ch, filtre, debut, fin)
    for j in journaux:
        if not int(j.get("blockTimestamp") or "0x0", 16):    # certains nœuds ne donnent pas l'heure
            j["blockTimestamp"] = hex(chaine.heure(ch, int(j["blockNumber"], 16))[1])
    plans, connues = [lire(j) for j in journaux], PAYEES[ch]
    return [p for p in plans if p and p["duree"] >= DUREE_MIN and p["vend"] in connues and p["jeton"] not in connues]


def texte(b):
    if not b:
        return None
    return (b[64:64 + chaine.mot(b, 1)] if len(b) >= 96 else b.rstrip(b"\0")).decode(errors="ignore")


def connaitre(ch, adresses, jetons):
    """Ajoute à `jetons` le sigle et les décimales des adresses encore inconnues."""
    l = sorted(x for x in set(adresses) if ch + x not in jetons)
    r = chaine.multi(ch, [(x, "0x95d89b41") for x in l] + [(x, "0x313ce567") for x in l], "latest")
    for k, x in enumerate(l):
        jetons[ch + x] = ["ETH", 18] if x == "0x" + "e" * 40 or x == chaine.ZERO else [texte(r[k]), chaine.mot(r[k + len(l)], 0)]


def retenir(ch, plans, jetons, petits=False):
    """Taille en dollars (monnaie donnée au cours de minuit, heure universelle), puis tri par taille et par nom."""
    bas, haut = (2000, TAILLE[ch]) if petits else (TAILLE.get(ch, 2000), float("inf"))
    connaitre(ch, [p[x] for p in plans for x in ("vend", "jeton")], jetons)
    gardes = []
    for p in plans:
        (_, dv), (sigle, dec) = jetons[ch + p["vend"]], jetons[ch + p["jeton"]]
        if not sigle or dec is None or dv is None:
            continue
        genre = PAYEES[ch][p["vend"]]
        usd = p.pop("quantite") / 10 ** dv * (chaine.cours(MONNAIE[genre], p["ts"] // 86400 * 86400) if genre != "S" else 1)
        if bas <= usd < haut and not COPIE.search(sigle):
            p["mini"] = p["mini"] / 10 ** dec if p["mini"] > 1 else 0
            gardes.append({"chaine": ch, **p, "sigle": sigle, "decimales": dec, "usd": round(usd, 2),
                           "sortie": int(max(SORTIE_MIN, min(p["sortie"], SORTIE_MAX)))})
    return gardes


def taxes(ch, jeton):
    """Taxe d'achat et de vente du jeton d'après GoPlus ; None si GoPlus ne répond pas."""
    for k in range(4):
        r = chaine.web(f"https://api.gopluslabs.io/api/v1/token_security/{GOPLUS[ch]}?contract_addresses={jeton}")
        if r.get("code") == 1:
            v = list((r.get("result") or {}).values())
            return [float(v[0].get(c) or 0) if v else 0.0 for c in ("buy_tax", "sell_tax")]
        time.sleep(3 * (k + 1))
    return None


def arrondir(x, n=6):
    return None if x is None else float(f"{x:.{n}g}")


def vaut(o, P, C):
    """Dollars rendus par une revente dans ce bassin, détour compris."""
    return o["sort"] / 10 ** o["qd"] * P.get(o["p"]["quote"], 0) * (1 - C.get(o["p"]["quote"], 0))


def entree(p):
    """Achat simulé cinq minutes après l'annonce, et tout ce qu'on savait à ce moment-là."""
    ch, jeton, dec, ts = p["chaine"], p["jeton"], p["decimales"], p["ts"]
    te = ts + ATTENTE
    liste = chaine.bassins(ch, jeton)
    if not liste:
        return {"etat": "sans bassin"}
    bloc = chaine.bloc_a(ch, te, (p["bloc"], ts))
    P, C = chaine.prix_monnaies(ch, bloc, te)
    decimales = {q: d for q, (_, d) in chaine.MONNAIES[ch].items()} | {"ETH": 18}
    r = {"etat": "ok", "bloc": bloc, "mises": {}}
    v4 = [b for b in liste if b["genre"] == "uv4"]                                # DexScreener peut les oublier avant la revente ; les autres se retrouvent
    if v4:
        r["v4"] = v4
    for mise in MISES:
        achat = {q: int(mise * (1 - C.get(q, 0)) / P[q] * 10 ** decimales[q]) for q in P}
        bons = [o for o in chaine.lire(ch, jeton, dec, liste, bloc, achat=achat, prix=P) if o["sort"] and o["mid"]]
        if not bons:
            if mise == MISES[0]:
                return {"etat": "sans cotation"}
            continue
        m = max(bons, key=lambda o: o["sort"])
        q, k = m["p"]["quote"], m["sort"]
        retour = [vaut(o, P, C) for o in chaine.lire(ch, jeton, dec, liste, bloc, vente=k, prix=P) if o["sort"]]
        r["mises"][str(mise)] = {"quantite": k, "tour": arrondir(max(retour, default=0) / mise - 1)}
        if mise == MISES[0]:
            mid = m["mid"] * P[q]
            r.update(genre=m["p"]["genre"], par=m["p"]["par"], monnaie=q, pool=m["p"]["pool"], prof=arrondir(m["prof"] * P[q]),
                     mid=arrondir(mid, 9), cout=arrondir(mise / (k / 10 ** dec) / mid - 1),
                     imp=arrondir(chaine.impact(m, p["usd"] / P[q] * 10 ** m["qd"])), **avant(p, liste, m["p"], mid, P))
    coin = chaine.gaz_natif(ch)
    r["m24"], r["m7"] = (arrondir(chaine.cours(coin, ts) / chaine.cours(coin, ts - j * 86400) - 1) for j in (1, 7))
    r["taxes"] = taxes(ch, jeton)
    if r["taxes"] is None:
        raise RuntimeError("GoPlus ne répond pas")
    return r


def avant(p, liste, bassin, mid, P):
    """Prix à l'annonce, prix limite de l'acheteur (plus de 1 : il demande mieux que le marché), et élan du bassin choisi avant l'annonce."""
    ch, jeton, dec, ts, q = p["chaine"], p["jeton"], p["decimales"], p["ts"], bassin["quote"]
    coin, bnb = chaine.gaz_natif(ch), ch == "BNB Chain"
    P0 = chaine.prix_monnaies(ch, p["bloc"], ts)[0] if bnb else P                 # comme dans l'étude : ailleurs, au change de l'achat
    etats = [o for o in chaine.lire(ch, jeton, dec, liste if bnb else [bassin], p["bloc"]) if o["mid"]]
    le_meme = next((o["mid"] for o in etats if o["p"]["pool"] == bassin["pool"]), None)
    annonce = mid
    if bnb and etats:
        o = max(etats, key=lambda o: o["prof"] * P0.get(o["p"]["quote"], 0))
        annonce = o["mid"] * P0[o["p"]["quote"]]
    elif le_meme:
        annonce = le_meme * P0[q]
    r = {"att": arrondir(mid / (le_meme * P0[q]) - 1) if le_meme else None,
         "lim": arrondir(p["mini"] * annonce / (p["usd"] / p["n"])) if p["mini"] else 0}
    suit = {"WBNB": "BNB", "WETH": "ETH", "BTCB": "BTC", "WBTC": "BTC", "CBBTC": "BTC", "ETH": coin}.get(q)
    en_dollars = lambda t: chaine.cours(suit, t) if suit else 1.0
    for nom, dt in (("h1", 3600), ("h24", 86400), ("j7", 7 * 86400)):
        r[nom] = None
        if le_meme:
            x = [o["mid"] for o in chaine.lire(ch, jeton, dec, [bassin], chaine.bloc_a(ch, ts - dt, (p["bloc"], ts))) if o["mid"]]
            if x:
                v = le_meme * en_dollars(ts) / (x[0] * en_dollars(ts - dt)) - chaine.cours(coin, ts) / chaine.cours(coin, ts - dt)
                r[nom] = arrondir(min(3.0, max(-1.0, v)))
    return r


def sortie(p, e):
    """Revente simulée à la fin prévue : ce que rendent les bassins au bloc exact."""
    ch, jeton, ts2 = p["chaine"], p["jeton"], p["ts"] + p["sortie"]
    if e["etat"] != "ok":
        return {"etat": e["etat"]}
    liste = chaine.bassins(ch, jeton)
    liste += [b for b in e.get("v4", []) if b["pool"] not in {x["pool"] for x in liste}]
    bloc = chaine.bloc_a(ch, ts2, (e["bloc"], p["ts"] + ATTENTE))
    P, C = chaine.prix_monnaies(ch, bloc, ts2)
    r = {"etat": "ok", "bloc": bloc, "pnl": {}, "brut": None}
    for mise, a in e["mises"].items():
        etats = chaine.lire(ch, jeton, p["decimales"], liste, bloc, vente=a["quantite"], prix=P)
        rendu = [vaut(o, P, C) for o in etats if o["sort"]]
        r["pnl"][mise] = arrondir(max(rendu, default=0) / float(mise) - 1)
        if mise == str(MISES[0]):
            meme = next((o["mid"] for o in etats if o["p"]["pool"] == e["pool"] and o["mid"]), None)
            if meme and e["monnaie"] in P:
                r["brut"] = arrondir(meme * P[e["monnaie"]] / e["mid"] - 1)
            if not rendu:
                r["etat"] = "invendable"
    coin, te = chaine.gaz_natif(ch), p["ts"] + ATTENTE
    r["base"] = arrondir(chaine.cours(coin, ts2) / chaine.cours(coin, te) - 1)
    r["gaz"] = FRAIS.get(ch, 0.10)
    if ch == "Ethereum":
        r["gaz"] = arrondir(sum(chaine.heure(ch, b)[2] for b in (e["bloc"], bloc)) / 1e18 * 180000 * chaine.cours("ETH", te))
    return r


def lignes(chemin):
    if not os.path.exists(chemin):
        return []
    with open(chemin, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def ajouter(chemin, nouvelles):
    with open(chemin, "a", encoding="utf-8") as f:
        f.writelines(json.dumps(l, ensure_ascii=False, separators=(",", ":")) + "\n" for l in nouvelles)


def en_parallele(f, l, n):
    """[(élément, résultat ou None, erreur)] : une panne n'arrête pas les autres."""
    def un(x):
        try:
            return x, f(x), None
        except Exception as e:
            return x, None, f"{type(e).__name__} {str(e)[:160]}"
    with ThreadPoolExecutor(n) as ex:
        return list(ex.map(un, l))


def releve(dossier, debut=None, fin=None, petits=False):
    """Un tour. Rend le nombre de pannes : rien n'est perdu, le tour suivant reprend."""
    os.makedirs(dossier, exist_ok=True)
    f_etat, f_annonces, f_entrees, f_sorties = (os.path.join(dossier, n) for n in ("etat.json", "annonces.jsonl", "entrees.jsonl", "sorties.jsonl"))
    etat, pannes = {"blocs": {}, "jetons": {}}, 0
    if os.path.exists(f_etat):
        with open(f_etat, encoding="utf-8") as f:
            etat = json.load(f)

    def nouvelles(ch):
        dernier, heure, _ = chaine.heure(ch, "latest")
        a = etat["blocs"].get(ch) or chaine.bloc_a(ch, debut, (dernier, heure))
        b = chaine.bloc_a(ch, fin, (dernier, heure)) - 1 if fin else dernier - RECUL[ch]
        plans = annonces(ch, a, b) if b >= a else []
        return max(a, b + 1), len(plans), retenir(ch, plans, etat["jetons"], petits)

    connues = {a["id"] for a in lignes(f_annonces)}
    for ch, r, erreur in en_parallele(nouvelles, ["Ethereum"] if petits else list(chaine.NOEUDS), 5):
        if erreur:
            pannes += 1
            print(f"{ch} : annonces illisibles, reprises au prochain tour ({erreur})")
            continue
        ajouter(f_annonces, [a for a in r[2] if a["id"] not in connues])
        etat["blocs"][ch] = r[0]
        print(f"{ch} : {r[1]} plans d'achat, {len(r[2])} retenus")
    with open(f_etat, "w", encoding="utf-8") as f:
        json.dump(etat, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    toutes, maintenant = lignes(f_annonces), time.time()
    faites = {e["id"] for e in lignes(f_entrees)}
    pretes = [a for a in toutes if a["id"] not in faites and a["ts"] + ATTENTE + 60 < maintenant]
    for a, e, erreur in en_parallele(entree, pretes, 6):
        if erreur or e["etat"] != "ok" and maintenant < a["ts"] + PATIENCE:
            pannes += bool(erreur)
            print(f"Achat à reprendre, {a['chaine']} {a['sigle']} : {erreur or e['etat']}")
        else:
            ajouter(f_entrees, [{"id": a["id"], "lu": int(maintenant), **e}])
            print(f"Achat, {a['chaine']} {a['sigle']}, ordre de {a['usd']:.0f} $ : {e['etat']}")
    entrees, finies = {e["id"]: e for e in lignes(f_entrees)}, {s["id"] for s in lignes(f_sorties)}
    pretes = [a for a in toutes if a["id"] in entrees and a["id"] not in finies and a["ts"] + a["sortie"] + 60 < maintenant]
    for a, s, erreur in en_parallele(lambda a: sortie(a, entrees[a["id"]]), pretes, 6):
        if erreur or s["etat"] == "invendable" and maintenant < a["ts"] + a["sortie"] + PATIENCE:
            pannes += bool(erreur)
            print(f"Revente à reprendre, {a['chaine']} {a['sigle']} : {erreur or s['etat']}")
        else:
            ajouter(f_sorties, [{"id": a["id"], **s}])
            print(f"Revente, {a['chaine']} {a['sigle']} : " + (f"{100 * s['pnl'][str(MISES[0])]:+.1f} %" if "pnl" in s else s["etat"]))
    return pannes


if __name__ == "__main__":
    jour = lambda x: calendar.timegm(time.strptime(x, "%Y-%m-%d"))
    petits = sys.argv[2:] == ["petits"]
    dates = [] if petits else [jour(x) for x in sys.argv[2:4]]
    print("Pannes :", releve(sys.argv[1], *(dates or [jour("2026-12-18")]), petits=petits))
