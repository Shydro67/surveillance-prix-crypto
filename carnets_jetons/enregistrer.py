"""Enregistre en direct les meilleurs prix et les échanges publics des actions en jetons peu échangées de Kraken.

Lecture seule : aucun ordre, aucun compte, aucune clé. Usage : python enregistrer.py SECONDES SORTIE.jsonl.gz
["c", heure, jeton, [achat, quantité] x 3, [vente, quantité] x 3] : à chaque changement des trois premiers prix.
["e", heure, jeton, "buy" ou "sell", prix, quantité, type d'ordre, heure de Kraken, meilleur achat, meilleure vente] : à chaque échange, avec
les meilleurs prix vus juste avant. ["x", heure, texte] : coupure ou erreur, pour qu'un trou se voie.
"""
import asyncio
import gzip
import json
import sys
import time

ADRESSE = "wss://ws.kraken.com/v2"
JETONS = ("AAPL ABBV ABT AMZN AZN BAC BRK.B CMCSA CVX DHR EWU FGDL GLD GS HON IEMG IJR ITA IWM JNJ JPM KO LIN LLY MCD MDT MOO MRK "
          "MSFT NFLX NLR NVO PEP PFE PG PM PPLT PYPL QQQ SCHF SGOV SPY TBLL TMO TMUS UBER V VGK VOO VT VTI VXUS WEN XLE XOM XOP").split()


class Carnets:
    """Dix premiers prix de chaque côté, tenus à jour message après message."""

    def __init__(self):
        self.livres = {}

    def lire(self, message, t):
        """Lignes à écrire pour un message de Kraken."""
        lignes = []
        if message.get("channel") == "book":
            for x in message["data"]:
                nom = x["symbol"]
                if message["type"] == "snapshot":
                    self.livres[nom] = {"bids": {}, "asks": {}}
                livre = self.livres.get(nom)
                if livre is None:
                    continue
                avant = self.tete(nom)
                for cote in ("bids", "asks"):
                    for y in x.get(cote, []):
                        if y["qty"]:
                            livre[cote][y["price"]] = y["qty"]
                        else:
                            livre[cote].pop(y["price"], None)
                    for prix in sorted(livre[cote], reverse=cote == "bids")[10:]:
                        del livre[cote][prix]
                if message["type"] == "snapshot" or self.tete(nom) != avant:
                    lignes.append(["c", round(t, 3), nom, *self.tete(nom)])
        elif message.get("channel") == "trade" and message.get("type") == "update":
            for x in message["data"]:
                achats, ventes = self.tete(x["symbol"])
                lignes.append(["e", round(t, 3), x["symbol"], x["side"], x["price"], x["qty"], x["ord_type"], x["timestamp"],
                               achats[0][0] if achats else None, ventes[0][0] if ventes else None])
        elif message.get("success") is False or message.get("error"):
            lignes.append(["x", round(t, 3), json.dumps(message)[:200]])
        return lignes

    def tete(self, nom):
        livre = self.livres.get(nom) or {"bids": {}, "asks": {}}
        return (sorted(([p, q] for p, q in livre["bids"].items()), reverse=True)[:3], sorted([p, q] for p, q in livre["asks"].items())[:3])


async def main(duree, sortie, connecter=None):
    if connecter is None:
        import websockets
        connecter = lambda: websockets.connect(ADRESSE, user_agent_header="lecteur/1.0", open_timeout=20, max_size=None)
    noms, fin, n = [f"{j}x/USD" for j in JETONS], time.time() + duree, 0
    with gzip.open(sortie, "at") as f:
        while time.time() < fin:
            carnets = Carnets()                  # après une coupure, on repart d'un carnet entier
            try:
                async with connecter() as lien:
                    for canal in ({"channel": "book", "symbol": noms, "depth": 10}, {"channel": "trade", "symbol": noms, "snapshot": False}):
                        await lien.send(json.dumps({"method": "subscribe", "params": canal}))
                    while time.time() < fin:
                        message = json.loads(await asyncio.wait_for(lien.recv(), 30))      # Kraken envoie un signe de vie chaque seconde
                        for ligne in carnets.lire(message, time.time()):
                            f.write(json.dumps(ligne) + "\n")
                            n += 1
            except Exception as err:
                f.write(json.dumps(["x", round(time.time(), 3), repr(err)[:200]]) + "\n")
                f.flush()
                await asyncio.sleep(min(5, max(0, fin - time.time())))
    print(n, "lignes")


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]), sys.argv[2]))
