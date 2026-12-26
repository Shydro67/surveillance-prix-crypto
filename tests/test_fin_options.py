"""Essais du relevé des options de Deribit sur le point d'expirer : python3 tests/test_fin_options.py (aucun accès réseau)."""
import asyncio
import contextlib
import gzip
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flux"))
import collecter  # noqa: E402
import fin_options  # noqa: E402

FIN = 1_798_358_400                                   # 27/12/2026, 8 h 00 UTC
OPTIONS = [("ETH-27DEC26-1500-P", "eth_usd"), ("BTC-27DEC26-49000-C", "btc_usd")]


def livre(nom, ventes=(), achats=()):
    return {"method": "subscription", "params": {"channel": f"book.{nom}.none.10.100ms",
                                                 "data": {"instrument_name": nom, "asks": [list(o) for o in ventes], "bids": [list(o) for o in achats]}}}


def indice(nom, prix):
    return {"method": "subscription", "params": {"channel": f"deribit_price_index.{nom}", "data": {"index_name": nom, "price": prix}}}


class FinOptions(unittest.TestCase):
    def test_echeance(self):
        self.assertEqual([fin_options.echeance(FIN + s) for s in (-3600, -1, 0, 1)], [FIN, FIN, FIN + 86400, FIN + 86400])

    def test_photos(self):
        c = fin_options.Carnets(OPTIONS)
        self.assertEqual(c.canaux(), ["book.BTC-27DEC26-49000-C.none.10.100ms", "book.ETH-27DEC26-1500-P.none.10.100ms",
                                      "deribit_price_index.btc_usd", "deribit_price_index.eth_usd"])
        c.message({"id": 0, "result": ["book.BTC-27DEC26-49000-C.none.10.100ms"]}, FIN - 90)     # abonnement confirmé : rien à noter
        self.assertEqual((c.photo(FIN - 89), c.n["muettes"]), ([], 1))
        c.message(indice("btc_usd", 49370.5), FIN - 60)
        c.message(livre("BTC-27DEC26-49000-C", [(.0125, 32.8), (.013, 3.5), (.0145, 78.9), (.015, .3)], [(.011, 32.6)]), FIN - 60)
        self.assertEqual(c.noms(FIN - 60)["x"], ["BTC-27DEC26-49000-C", "ETH-27DEC26-1500-P"])
        self.assertEqual(c.photo(FIN - 60), [{"t": FIN - 60, "g": "fin_options", "i": {"btc_usd": 49370.5},
                                              "x": {"0": [[[.0125, 32.8], [.013, 3.5], [.0145, 78.9]], [[.011, 32.6]]]}}])
        c.message(livre("BTC-27DEC26-49000-C", [(.0125, 32.8), (.013, 3.5), (.0145, 78.9), (.016, 9)], [(.011, 32.6)]), FIN - 57)
        self.assertEqual(c.photo(FIN - 55)[0]["x"], {})                                          # seul le quatrième niveau a changé
        c.message(livre("ETH-27DEC26-1500-P", [], [(.0001, 5)]), FIN - 52)
        self.assertEqual(c.photo(FIN - 50)[0]["x"], {"1": [[], [[.0001, 5]]]})
        c.noms(FIN - 45)
        self.assertEqual(sorted(c.photo(FIN - 45)[0]["x"]), ["0", "1"])                          # après la liste des noms, tous les carnets reviennent
        self.assertEqual(c.photo(FIN - 40), [])                                                  # plus rien depuis douze secondes : pas de photo fausse

    def test_liste(self):
        reponse = {"result": [{"instrument_name": "BTC-27DEC26-49000-C", "price_index": "btc_usd", "expiration_timestamp": FIN * 1000},
                              {"instrument_name": "BTC-28DEC26-49000-C", "price_index": "btc_usd", "expiration_timestamp": (FIN + 86400) * 1000}]}
        with mock.patch.object(collecter, "lire", lambda url, delai: reponse if "=BTC&" in url else {"result": []}):
            self.assertEqual(fin_options.lister(FIN), [("BTC-27DEC26-49000-C", "btc_usd")])

    def test_ecoute_et_coupure(self):
        """Abonnement à tout, puis abonnement refait après une coupure."""
        envoyes, sessions, c = [], [], fin_options.Carnets(OPTIONS)

        class Prise:
            def __init__(self):
                sessions.append(self)
                self.recus = [livre("BTC-27DEC26-49000-C", [(.01 * len(sessions), 1)])]

            async def send(self, m):
                envoyes.append(json.loads(m)["params"]["channels"])

            async def recv(self):
                if self.recus:
                    return json.dumps(self.recus.pop(0))
                if len(sessions) == 1:
                    raise ConnectionError
                fini.set()
                await reel(60)

        @contextlib.asynccontextmanager
        async def connect(*a, **k):
            yield Prise()

        async def essai():
            tache = asyncio.create_task(fin_options.ecouter(c))
            await asyncio.wait_for(fini.wait(), 5)
            tache.cancel()

        reel, fini = asyncio.sleep, asyncio.Event()
        with mock.patch.dict(sys.modules, websockets=types.SimpleNamespace(connect=connect)), mock.patch.object(fin_options.asyncio, "sleep", lambda s: reel(0)):
            asyncio.run(essai())
        self.assertEqual((envoyes, c.n["coupures"], c.livres[0]), ([c.canaux()] * 2, 1, [[[.02, 1]], []]))

    def test_releve_du_matin(self):
        async def ecouter(c):
            while True:
                c.message(indice("btc_usd", 49000), fin_options.time.time())
                c.message(livre("BTC-27DEC26-49000-C", [(.01, 1)]), fin_options.time.time())
                await asyncio.sleep(.02)
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(fin_options, PAS=.1, lister=lambda fin: OPTIONS, ecouter=ecouter):
            debut = fin_options.time.time()
            asyncio.run(fin_options.matin(debut + 60, debut + .55, d, asyncio.Event()))
            noms = [os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs]
            self.assertTrue(noms and all(n.endswith(".fin_options.jsonl.gz") for n in noms))
            lignes = [json.loads(l) for n in sorted(noms) for l in gzip.open(n, "rt")]
        self.assertEqual([l["g"] for l in lignes[:2]] + [lignes[-1]["g"]], ["fin_options_noms", "fin_options", "fin_options_etat"])
        self.assertEqual([l["x"] for l in lignes if l["g"] == "fin_options"][:2], [{"0": [[[.01, 1]], []]}, {}])
        self.assertEqual({k: lignes[-1][k] for k in ("coupures", "muettes")}, {"coupures": 0, "muettes": 0})

    def test_dort_hors_du_matin(self):
        """Loin de 8 h 00 : rien n'est écrit, et le programme s'arrête à l'heure prévue."""
        appels = []

        async def matin(*a):
            appels.append(a)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(fin_options, "matin", matin), \
                mock.patch.object(fin_options, "echeance", lambda t: t + 7200):
            asyncio.run(asyncio.wait_for(fin_options.relever(.2, d), 5))
            self.assertEqual((appels, os.listdir(d)), ([], []))


if __name__ == "__main__":
    unittest.main()
