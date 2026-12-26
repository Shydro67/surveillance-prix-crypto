"""Carnets des tours « hausse ou baisse » de Lighter (BTC et ETH ; 5 minutes, 15 minutes et 1 heure), toutes les 5 secondes.

    python flux/tours.py DUREE_SECONDES DOSSIER

Lighter publie le lendemain tous ses échanges, jamais ses carnets : sans ce relevé, on ne saurait pas quel prix un achat aurait obtenu. Une part
« hausse » vaut 1 $ si le prix officiel de la fin du tour est au moins celui de son départ, 0 sinon. Lecture publique : aucun compte, aucun ordre.

Une ligne JSON toutes les 5 secondes, dans DOSSIER/AAAA-MM-JJ/HH.tours.jsonl.gz (heure UTC) :

| g | Contenu |
| --- | --- |
| tours | `x` : nom du tour en cours (BTC5, BTC15, BTC60, ETH5, ETH15, ETH60) -> [départ, 3 meilleures offres de vente, 3 meilleures offres d'achat], chaque offre [prix, parts] du côté « hausse » |
| tours_etat | toutes les 5 minutes environ, depuis le lancement : `coupures` de l'écoute, `ruptures` dans la suite des messages d'un carnet, `fautes` en lisant la liste des tours |

Un tour dont le carnet n'est pas à jour manque à sa ligne. Seule dépendance : websockets.
"""
import asyncio
import collections
import json
import signal
import sys
import time

import collecter

ECOUTE = "wss://mainnet.zklighter.elliot.ai/stream?readonly=true"
SERIES = {f"{a}-updown-{duree}": f"{a.upper()}{minutes}" for a in ("btc", "eth") for duree, minutes in (("5m", 5), ("15m", 15), ("1h", 60))}
PAS = 5                     # secondes entre deux photos
AVANCE = 20                 # secondes : l'abonnement à un carnet précède le départ du tour
LISTE = 300                 # secondes entre deux lectures de la liste ; un tour y paraît une heure au moins avant de partir
NIVEAUX = 3


class Carnets:
    """Les carnets tenus à jour message après message. Aucun accès réseau."""

    def __init__(self):
        self.tours, self.livres, self.n = {}, {}, collections.Counter()      # numéro du marché -> (nom, départ, fin) ; numéro -> carnet

    def apprendre(self, evenements, maintenant):
        self.tours = {n: t for n, t in self.tours.items() if t[2] > maintenant}
        for e in evenements:
            if e["tag"] in SERIES:
                self.tours[e["order_books"][0]["market_id"]] = SERIES[e["tag"]], e["start_at"] // 1000, e["end_at"] // 1000

    def a_suivre(self, maintenant):
        return {n for n, (_, debut, fin) in self.tours.items() if debut - AVANCE <= maintenant < fin}

    def message(self, m):
        """Range un message. Rend le numéro d'un carnet dont un message s'est perdu : il faut en redemander la photo."""
        if "order_book" not in m:                                # appel, abonnement ou désabonnement confirmé
            return None
        numero, o, photo = int(m["channel"][11:]), m["order_book"], m["type"].startswith("subscribed")
        if photo:
            self.livres[numero] = {"asks": {}, "bids": {}, "suite": o["begin_nonce"]}
        livre = self.livres.get(numero)
        if livre is None:
            return None
        if livre["suite"] != o["begin_nonce"]:
            del self.livres[numero]
            self.n["ruptures"] += 1
            return numero
        for cote in ("asks", "bids"):
            for offre in o[cote]:
                prix, parts = float(offre["price"]), float(offre["size"])
                if parts:
                    livre[cote][prix] = parts
                else:
                    livre[cote].pop(prix, None)
        livre["suite"] = o["nonce"]
        return None

    def photo(self, maintenant):
        x = {}
        for numero in sorted(self.livres.keys() & self.a_suivre(maintenant)):
            nom, debut, _ = self.tours[numero]
            if debut <= maintenant:
                x[nom] = [debut, *([[p, int(q) if q >= 10 else round(q, 2)] for p, q in sorted(self.livres[numero][cote].items(), reverse=cote == "bids")[:NIVEAUX]]
                                   for cote in ("asks", "bids"))]
        return {"t": round(maintenant, 1), "g": "tours", "x": x}


async def lister(carnets):
    while True:
        try:
            depuis = int(time.time() - 3700) * 1000
            d = await asyncio.to_thread(collecter.lire, f"{collecter.LIGHTER}events?active=true&sort=start_at&order=asc&limit=100&start_from={depuis}")
            carnets.apprendre(d["events"], time.time())
            await asyncio.sleep(LISTE)
        except Exception:
            carnets.n["fautes"] += 1
            await asyncio.sleep(15)


async def ecouter(carnets):
    import websockets
    while True:
        try:
            async with websockets.connect(ECOUTE, open_timeout=15, max_size=2 ** 24) as ws:
                abonnes, verifie = set(), 0
                while True:
                    if time.time() - verifie >= 1:
                        verifie, voulus = time.time(), carnets.a_suivre(time.time())
                        for quoi, numeros in (("unsubscribe", abonnes - voulus), ("subscribe", voulus - abonnes)):
                            for n in numeros:
                                await ws.send(json.dumps({"type": quoi, "channel": f"order_book/{n}"}))
                        abonnes = voulus
                    if not abonnes:
                        await asyncio.sleep(1)
                        continue
                    m = json.loads(await asyncio.wait_for(ws.recv(), 60))
                    if m.get("type") == "ping":
                        await ws.send('{"type":"pong"}')
                    rompu = carnets.message(m)
                    if rompu is not None:                    # redemandé à la prochaine vérification
                        abonnes = abonnes - {rompu}
                        await ws.send(json.dumps({"type": "unsubscribe", "channel": f"order_book/{rompu}"}))
        except Exception:
            carnets.n["coupures"] += 1
        carnets.livres.clear()
        await asyncio.sleep(3)


async def relever(duree, dossier):
    carnets, lignes, arret, depart = Carnets(), [], asyncio.Event(), time.time()

    def enregistrer():
        etat = {"t": round(time.time(), 1), "g": "tours_etat", **{k: carnets.n[k] for k in ("coupures", "ruptures", "fautes")}}
        collecter.ecrire(dossier, [*lignes, etat], ".tours.jsonl.gz")

    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, arret.set)
    taches, ecrit = [asyncio.create_task(f(carnets)) for f in (lister, ecouter)], depart
    while not arret.is_set() and time.time() < depart + duree:
        try:
            await asyncio.wait_for(arret.wait(), PAS - time.time() % PAS)
        except asyncio.TimeoutError:
            lignes.append(carnets.photo(time.time()))
        if time.time() - ecrit > 290:
            enregistrer()
            lignes, ecrit = [], time.time()
    for t in taches:
        t.cancel()
    enregistrer()


if __name__ == "__main__":
    asyncio.run(relever(float(sys.argv[1]), sys.argv[2]))
