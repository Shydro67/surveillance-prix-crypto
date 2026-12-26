"""Carnets des options de Deribit qui expirent le jour même, pendant leur dernière demi-heure, toutes les 5 secondes.

    python flux/fin_options.py DUREE_SECONDES DOSSIER

Une option qui expire à 8 h 00 UTC est payée selon la moyenne de l'indice entre 7 h 30 et 8 h 00. Deribit publie tous ses échanges, jamais ses carnets
passés : sans ce relevé, on ne saurait pas quelles offres restaient sans réponse, ni combien de temps. Lecture publique : aucun compte, aucun ordre.
Le programme dort le reste de la journée.

Une ligne JSON toutes les 5 secondes, de 7 h 29 à 8 h 00 UTC, dans DOSSIER/AAAA-MM-JJ/HH.fin_options.jsonl.gz (heure UTC) :

| g | Contenu |
| --- | --- |
| fin_options_noms | `x` : noms des options suivies ; la place d'un nom dans la liste est son numéro dans les lignes qui suivent |
| fin_options | `i` : indice -> prix ; `x` : numéro -> [3 meilleures offres de vente, 3 meilleures offres d'achat], chaque offre [prix, quantité]. Seulement les carnets changés depuis la ligne d'avant ; la première ligne après une liste de noms les a tous |
| fin_options_etat | à la fin : `coupures` de l'écoute, `muettes` photos sautées parce que rien n'arrivait plus |

Prix en bitcoin ou en ether pour les options BTC et ETH, en dollars pour celles en _USDC. Seule dépendance : websockets.
"""
import asyncio
import collections
import json
import signal
import sys
import time

import collecter

ECOUTE = "wss://www.deribit.com/ws/api/v2"
LISTE = "https://www.deribit.com/api/v2/public/get_instruments?currency={}&kind=option&expired=false"
MONNAIES = ("BTC", "ETH", "USDC")
ECHEANCE = 8 * 3600         # 8 h 00 UTC
AVANCE = 31 * 60            # secondes : le relevé commence à 7 h 29
PAS = 5                     # secondes entre deux photos
NIVEAUX = 3
MUET = 10                   # secondes sans aucun message : l'écoute est coupée, la photo serait fausse


def echeance(t):
    """Prochaine échéance de 8 h 00 UTC, en secondes."""
    jour = int(t // 86400) * 86400 + ECHEANCE
    return jour if t < jour else jour + 86400


class Carnets:
    """Les meilleures offres de chaque option, message après message. Aucun accès réseau."""

    def __init__(self, options):
        self.options = sorted(options)                                          # [(nom, indice)]
        self.numeros = {nom: k for k, (nom, _) in enumerate(self.options)}
        self.indices, self.livres, self.changes = {}, {}, set()
        self.vu, self.n = 0, collections.Counter()

    def canaux(self):
        return [f"book.{nom}.none.10.100ms" for nom, _ in self.options] + [f"deribit_price_index.{i}" for i in sorted({i for _, i in self.options})]

    def message(self, m, maintenant):
        if m.get("method") != "subscription":
            return
        self.vu, d = maintenant, m["params"]["data"]
        if "index_name" in d:
            self.indices[d["index_name"]] = d["price"]
            return
        numero, livre = self.numeros[d["instrument_name"]], [d["asks"][:NIVEAUX], d["bids"][:NIVEAUX]]
        if self.livres.get(numero) != livre:
            self.livres[numero] = livre
            self.changes.add(numero)

    def noms(self, maintenant):
        """La liste des noms ; la photo suivante donne alors tous les carnets."""
        self.changes = set(self.livres)
        return {"t": round(maintenant, 1), "g": "fin_options_noms", "x": [nom for nom, _ in self.options]}

    def photo(self, maintenant):
        if maintenant - self.vu > MUET:
            self.n["muettes"] += 1
            return []
        x = {str(k): self.livres[k] for k in sorted(self.changes)}
        self.changes = set()
        return [{"t": round(maintenant, 1), "g": "fin_options", "i": dict(self.indices), "x": x}]


def lister(fin):
    """[(nom, indice)] des options qui expirent à `fin`."""
    return [(o["instrument_name"], o["price_index"]) for m in MONNAIES for o in collecter.lire(LISTE.format(m), delai=20)["result"]
            if o["expiration_timestamp"] == fin * 1000]


async def ecouter(carnets):
    import websockets
    canaux = carnets.canaux()
    while True:
        try:
            async with websockets.connect(ECOUTE, open_timeout=15, max_size=2 ** 24) as ws:
                for k in range(0, len(canaux), 100):
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": k, "method": "public/subscribe", "params": {"channels": canaux[k:k + 100]}}))
                while True:
                    carnets.message(json.loads(await asyncio.wait_for(ws.recv(), 30)), time.time())
        except Exception:
            carnets.n["coupures"] += 1
        await asyncio.sleep(2)


async def matin(fin, limite, dossier, arret):
    """Relève une échéance, jusqu'à `fin` au plus, ou jusqu'à `limite` ou à l'arrêt demandé."""
    while True:
        try:
            carnets = Carnets(await asyncio.to_thread(lister, fin))
            break
        except Exception:
            if time.time() > min(fin, limite):
                return
            await asyncio.sleep(5)
    tache, lignes, ecrit = asyncio.create_task(ecouter(carnets)), [], 0
    while carnets.options and not arret.is_set() and time.time() < min(fin, limite):
        try:
            await asyncio.wait_for(arret.wait(), PAS - time.time() % PAS)
        except asyncio.TimeoutError:
            t = time.time()
            if t - ecrit > 290:                       # un nouveau bloc du fichier : la liste des noms y revient, chaque bloc se lit seul
                if lignes:
                    collecter.ecrire(dossier, lignes, ".fin_options.jsonl.gz")
                lignes, ecrit = [carnets.noms(t)], t
            lignes += carnets.photo(t)
    tache.cancel()
    collecter.ecrire(dossier, [*lignes, {"t": round(time.time(), 1), "g": "fin_options_etat", **{k: carnets.n[k] for k in ("coupures", "muettes")}}],
                     ".fin_options.jsonl.gz")


async def relever(duree, dossier):
    arret, limite = asyncio.Event(), time.time() + duree
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, arret.set)
    while not arret.is_set() and time.time() < limite:
        fin = echeance(time.time())
        attente = min(fin - AVANCE, limite) - time.time()
        if attente > 0:
            try:
                await asyncio.wait_for(arret.wait(), attente)
            except asyncio.TimeoutError:
                pass
        else:
            await matin(fin, limite, dossier, arret)


if __name__ == "__main__":
    asyncio.run(relever(float(sys.argv[1]), sys.argv[2]))
