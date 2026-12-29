"""Enregistre en direct le carnet d'ordres public du jeu « BTC 5min Pulse » de XO Market, et le prix public du bitcoin.

Lecture seule : aucun ordre, aucun compte, aucune clé. Usage : python enregistrer.py SECONDES SORTIE.jsonl.gz
["R", heure, manche, début, fin, condition] : une manche commence à être suivie ; tous les prix sont ceux du jeton « monte ».
["T", heure, manche, achat, parts, vente, parts, heure de XO] : à chaque changement des meilleurs prix.
["S", heure, manche, [[achat, parts]...], [[vente, parts]...]] : une fois par seconde au plus, douze prix par côté, à 5 centimes au plus du meilleur.
["L", heure, manche, "U" ou "D", prix, parts, "BUY" ou "SELL", heure de XO] : à chaque échange.
["B", heure, prix] : bitcoin chez Binance, dix fois par seconde au plus. ["E", heure, source, texte] : coupure ou erreur, pour qu'un trou se voie.
"""
import asyncio
import datetime
import gzip
import json
import sys
import time
import urllib.parse
import urllib.request

JEU = "BTC 5min Pulse"
LISTE = "https://api-mainnet.xo.market/api/markets"
CARNETS = "wss://orderbooks.xo.market/ws/market"
BITCOIN = "wss://data-stream.binance.vision/ws/btcusdt@bookTicker"
LECTEUR = "lecteur/1.0"


def heure(texte):
    return int(datetime.datetime.fromisoformat(texte.replace("Z", "+00:00")).timestamp())


def manches(reponse):
    """(numéro, condition, début, fin, [jeton « monte », jeton « baisse »]) pour chaque manche du jeu."""
    return [(m["id"], m["conditionId"], heure(m["startsAt"]), heure(m["expiresAt"]), [o["outcomeTokenId"] for o in m["outcomes"]])
            for m in reponse.get("data", []) if m["title"] == JEU]


def lister():
    demande = {"marketScope": "onlyClobPulse", "take": 50, "sortBy": "expiresAt", "sortOrder": "ASC", "search": JEU,
               "expiresAfter": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())}
    q = urllib.request.Request(LISTE + "?" + urllib.parse.urlencode(demande), headers={"User-Agent": LECTEUR})
    with urllib.request.urlopen(q, timeout=25) as r:
        return manches(json.load(r))


class Carnet:
    """Carnet d'une manche, tenu à jour message après message ; rend les lignes à écrire."""

    def __init__(self, numero, monte):
        self.numero, self.monte, self.achats, self.ventes, self.tete, self.photo = numero, monte, {}, {}, None, 0

    def lire(self, m, t):
        genre, h = m.get("event_type"), round(t, 3)
        if genre == "last_trade_price":
            return [["L", h, self.numero, "U" if m.get("asset_id") == self.monte else "D", m.get("price"), m.get("size"), m.get("side"), m.get("timestamp")]]
        if genre == "book" and m.get("asset_id") == self.monte:
            self.achats = {float(x["price"]): float(x["size"]) for x in m["bids"]}
            self.ventes = {float(x["price"]): float(x["size"]) for x in m["asks"]}
        elif genre == "price_change":
            for c in m["price_changes"]:
                if c["asset_id"] == self.monte:
                    cote, prix, parts = self.achats if c["side"] == "BUY" else self.ventes, float(c["price"]), float(c["size"])
                    if parts > 0:
                        cote[prix] = parts
                    else:
                        cote.pop(prix, None)
        else:
            return []
        if not self.achats or not self.ventes:
            return []
        lignes, achat, vente = [], max(self.achats), min(self.ventes)
        tete = (achat, self.achats[achat], vente, self.ventes[vente])
        if tete != self.tete:
            lignes.append(["T", h, self.numero, *tete, m.get("timestamp")])
            self.tete = tete
        if t - self.photo >= 1:
            lignes.append(["S", h, self.numero, sorted(([p, q] for p, q in self.achats.items() if p >= achat - 0.05), reverse=True)[:12],
                           sorted([p, q] for p, q in self.ventes.items() if p <= vente + 0.05)[:12]])
            self.photo = t
        return lignes


async def suivre(manche, ecrire, connecter):
    """Une connexion par manche, ouverte quelques secondes avant le début et fermée juste après la fin."""
    numero, condition, debut, fin, jetons = manche
    await asyncio.sleep(max(0, debut - 8 - time.time()))
    while time.time() < fin:
        try:
            async with connecter(CARNETS) as lien:
                await lien.send(json.dumps({"type": "market", "assets_ids": jetons, "custom_feature_enabled": True, "initial_dump": True}))
                ecrire(["R", round(time.time(), 3), numero, debut, fin, condition])
                carnet = Carnet(numero, jetons[0])
                while time.time() < fin + 4:
                    try:
                        brut = await asyncio.wait_for(lien.recv(), 3)
                    except asyncio.TimeoutError:
                        await lien.send("PING")
                        continue
                    if brut != "PONG":
                        for ligne in carnet.lire(json.loads(brut), time.time()):
                            ecrire(ligne)
                return
        except Exception as err:
            ecrire(["E", round(time.time(), 3), "xo", repr(err)[:120]])
            await asyncio.sleep(0.5)


async def bitcoin(arret, ecrire, connecter):
    while time.time() < arret:
        try:
            async with connecter(BITCOIN) as lien:
                dernier = quand = 0
                while time.time() < arret:
                    m, t = json.loads(await asyncio.wait_for(lien.recv(), 20)), time.time()
                    milieu = round((float(m["b"]) + float(m["a"])) / 2, 2)
                    if milieu != dernier and t - quand >= 0.1:
                        ecrire(["B", round(t, 3), milieu])
                        dernier, quand = milieu, t
        except Exception as err:
            ecrire(["E", round(time.time(), 3), "binance", repr(err)[:120]])
            await asyncio.sleep(1)


async def main(duree, sortie, connecter=None, liste=lister, pause=45):
    if connecter is None:
        import websockets
        connecter = lambda adresse: websockets.connect(adresse, user_agent_header=LECTEUR, open_timeout=15, max_size=2 ** 24)
    arret, vues, taches, n = time.time() + duree, set(), [], 0
    with gzip.open(sortie, "at") as f:
        def ecrire(ligne):
            nonlocal n
            f.write(json.dumps(ligne, separators=(",", ":")) + "\n")
            n += 1
        taches.append(asyncio.create_task(bitcoin(arret, ecrire, connecter)))
        while time.time() < arret:
            try:
                for m in await asyncio.to_thread(liste):
                    if m[0] not in vues and m[2] - time.time() < 200 and m[3] - time.time() > 30:
                        vues.add(m[0])
                        taches.append(asyncio.create_task(suivre(m, ecrire, connecter)))
            except Exception as err:
                ecrire(["E", round(time.time(), 3), "liste", repr(err)[:120]])
            f.flush()
            await asyncio.sleep(max(0, min(pause, arret - time.time())))
        for t in taches:
            t.cancel()
        await asyncio.gather(*taches, return_exceptions=True)
    print(n, "lignes,", len(vues), "manches")


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]), sys.argv[2]))
