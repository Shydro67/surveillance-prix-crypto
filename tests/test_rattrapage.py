"""Essais du rattrapage, sans Internet : sources inventées, dossiers temporaires."""
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rattrapage as r  # noqa: E402

ACTIFS = ["BTC", "ETH", "BNB", "JLP", "USDC", "USDT"]
OKX = {"BTC": "BTC-USDT", "ETH": "ETH-USDT", "BNB": "BNB-USDT", "USDT": "USDT-USD"}
KRAKEN = {a: (f"{a}USD", [f"{a}USD"]) for a in ACTIFS if a != "JLP"}
PRIX = {"BTC": 45000, "ETH": 1500, "BNB": 440, "USDC": 1, "USDT": 0.999}
MAINTENANT = 1798000000 // 60 * 60 + 5


def faux_json(url, timeout=20):
    u = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(u.query))
    if u.netloc == "data-api.binance.vision":
        actif = q["symbol"][:-4]
        return [[t, str(PRIX[actif])] for t in range(int(q["startTime"]), int(q["endTime"]) + 1, 60000)][:int(q["limit"])]
    if u.netloc == "www.okx.com":
        p = PRIX[q["instId"].split("-")[0]]
        return {"data": [[str(t), str(p)] for t in range(int(q["before"]) + 60000, int(q["after"]), 60000)][-100:]}
    if u.netloc == "coins.llama.fi":
        lot = json.loads(q["coins"])[r.JLP]
        return {"coins": {r.JLP: {"prices": [{"timestamp": t + 20, "price": 3.2, "confidence": .99} for t in lot[::3]]}}}
    if u.netloc == "datapi.jup.ag":
        fin = int(q["to"]) // 1000
        return {"candles": [{"time": t, "open": 9, "close": 3.21} for t in range(fin - int(q["candles"]) * 60, fin, 60)]}
    if u.netloc == "api.kraken.com":
        p = PRIX[q["pair"][:-3]]
        debut = int(q["since"]) // 60 * 60
        return {"result": {"X": [[t, str(p), 0, 0, str(p)] for t in range(debut, MAINTENANT, 60)], "last": MAINTENANT - 65}}
    raise AssertionError(url)


class Rattrapage(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        for nom, chemin in (("D_MINUTES", "minutes"), ("D_OKX", "okx"), ("D_HIP3", "hip3"), ("F_PRIX", "prix_horaires.csv"),
                            ("F_JOURNAL", "rattrapages.csv")):
            p = mock.patch.object(r, nom, os.path.join(self.d.name, chemin))
            p.start()
            self.addCleanup(p.stop)
        for p in (mock.patch.object(r, "_json", faux_json), mock.patch.object(r.time, "sleep", lambda s: None),
                  mock.patch.object(r.time, "time", lambda: MAINTENANT)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.d.cleanup)

    def remplir(self, dossier, colonnes, minutes, fois=1):
        """Écrit les minutes données (rang avant maintenant) comme le ferait le relevé."""
        os.makedirs(dossier, exist_ok=True)
        base = MAINTENANT // 60 * 60
        for m in minutes:
            t = r._texte(base - m * 60)
            f = os.path.join(dossier, t[:10] + ".csv")
            neuf = not os.path.exists(f)
            with open(f, "a", newline="") as s:
                if neuf:
                    s.write(",".join(["horodatage_utc"] + colonnes) + "\r\n")
                s.write((",".join([t] + ["7"] * len(colonnes)) + "\r\n") * fois)

    def lignes(self, dossier):
        out = {}
        for f in sorted(os.listdir(dossier)):
            out.update(r._lire(os.path.join(dossier, f))[1])
        return out

    def test_longue_panne_de_deux_jours(self):
        n = 4 * 1440
        self.remplir(r.D_MINUTES, ACTIFS, [m for m in range(n, 1, -1) if not 1000 <= m < 3880])   # 2 jours sans relevé
        self.assertEqual(r.minutes(ACTIFS, KRAKEN), 0)                                            # rien dans les 12 dernières heures
        self.assertEqual(r.anciennes(ACTIFS), 2880)
        l = self.lignes(r.D_MINUTES)
        self.assertEqual(len(l), n - 1)
        comblee = l[MAINTENANT // 60 * 60 - 3000 * 60]
        self.assertEqual(comblee[1], "44955.00")            # 45 000 USDT à 0,999 $
        self.assertEqual(comblee[6], "0.999")
        self.assertEqual(r.anciennes(ACTIFS), 0)            # un second passage n'a plus rien à faire

    def test_rien_avant_le_premier_releve(self):
        self.remplir(r.D_MINUTES, ACTIFS, range(900, 1, -1))
        self.assertEqual(r.anciennes(ACTIFS), 0)

    def test_minutes_recentes_et_jlp(self):
        self.remplir(r.D_MINUTES, ACTIFS, [m for m in range(300, 1, -1) if not 100 <= m < 110])
        self.assertEqual(r.minutes(ACTIFS, KRAKEN), 10)
        l = self.lignes(r.D_MINUTES)[MAINTENANT // 60 * 60 - 105 * 60]
        self.assertEqual((l[1], l[4]), ("45000.00", "3.21"))

    def test_cases_jlp_vides(self):
        def vider(minutes):
            for f in os.listdir(r.D_MINUTES):
                chemin = os.path.join(r.D_MINUTES, f)
                entete, lignes = r._lire(chemin)
                for m in minutes:
                    if MAINTENANT // 60 * 60 - m * 60 in lignes:
                        lignes[MAINTENANT // 60 * 60 - m * 60][4] = ""
                r._ecrire(chemin, entete, lignes)
        self.remplir(r.D_MINUTES, ACTIFS, range(3000, 1, -1))
        vider([3, 50, 51, 2500])
        self.assertEqual(r.jlp_vides(0.5), 2)                 # la minute 3 est trop récente, la 2500 hors des 12 heures
        self.assertEqual(r.jlp_vides(29), 1)
        self.assertEqual(r.jlp_vides(29), 0)
        l = self.lignes(r.D_MINUTES)
        self.assertEqual([l[MAINTENANT // 60 * 60 - m * 60][4] for m in (3, 50, 2500, 60)], ["", "3.21", "3.21", "7"])
        self.assertEqual(len(l), 2999)
        vider([200, 201, 202])
        def panne(url, timeout=20):
            if "jup.ag" in url:
                raise OSError("muet")
            return faux_json(url)
        with mock.patch.object(r, "_json", panne):
            self.assertEqual(r.jlp_vides(29), 3)              # DefiLlama prend le relais
        self.assertEqual(self.lignes(r.D_MINUTES)[MAINTENANT // 60 * 60 - 200 * 60][4], "3.2")

    def test_deuxieme_source_trous_et_doublons(self):
        self.remplir(r.D_MINUTES, ACTIFS, range(500, 1, -1))
        self.remplir(r.D_OKX, list(OKX), [m for m in range(400, 1, -1) if m not in (50, 60, 390)], fois=2)
        self.assertEqual(r.deuxieme_source(OKX, 0.5), 3)
        l = self.lignes(r.D_OKX)
        self.assertEqual(len(l), 399)
        self.assertEqual(sum(r._doublons(os.path.join(r.D_OKX, f)) for f in os.listdir(r.D_OKX)), 0)
        self.assertEqual(l[MAINTENANT // 60 * 60 - 60 * 60][1], "315000.00")    # l'USDT du relevé (7 dans cet essai) sert de taux

    def test_doublons_hip3(self):
        os.makedirs(r.D_HIP3)
        f = os.path.join(r.D_HIP3, r._texte(MAINTENANT)[:10] + ".csv")
        with open(f, "w", newline="") as s:
            s.write("horodatage_utc,marche,achat\r\n10:00,io:A,1\r\n10:00,io:B,1\r\n10:00,io:A,2\r\n10:01,io:A,3\r\n")
        r.doublons_hip3()
        with open(f, newline="") as s:
            self.assertEqual(s.read(), "horodatage_utc,marche,achat\r\n10:00,io:A,1\r\n10:00,io:B,1\r\n10:01,io:A,3\r\n")

    def test_une_source_muette_n_arrete_rien(self):
        self.remplir(r.D_MINUTES, ACTIFS, [m for m in range(2000, 1, -1) if not 1500 <= m < 1510])
        self.remplir(r.D_OKX, list(OKX), range(300, 1, -1))
        def panne(url, timeout=20):
            if "binance" in url:
                raise OSError("muet")
            return faux_json(url)
        with mock.patch.object(r, "_json", panne):
            self.assertEqual(r.tout(ACTIFS, KRAKEN, OKX, demarrage=True), 0)


if __name__ == "__main__":
    unittest.main()
