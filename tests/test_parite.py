"""Les deux moteurs d'alertes (alertes.py et cloudflare/src/alertes.js) doivent rendre exactement les mêmes alertes.

Des prix inventés, volontairement agités (krachs, trous, prix faux, sources en désaccord, dollar décroché), sont joués
par les deux. Sans Node.js sur la machine, l'essai est sauté.
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
import alertes  # noqa: E402

JS = """
import fs from "node:fs";
import { Vigie, message, REGLAGES } from %s;
const { minutes, contexte } = JSON.parse(fs.readFileSync(0, "utf8"));
let v = new Vigie({}, contexte);
const out = [];
minutes.forEach(([t, prix, okx, secours, departages], i) => {
  if (i %% 500 === 499) v = new Vigie(JSON.parse(JSON.stringify(v.etat())), contexte); // arrêt et reprise
  const r = v.examiner(t, prix, okx, secours, "OKX", "Kraken", departages);
  if (r.length) out.push([t, r.map((a) => [a.genre, a.actif, a.prix, a.texte, a.sens, a.telephone, a.urgence, a.niveau, a.sonore]), message(r)]);
});
console.log(JSON.stringify({ out, reglages: REGLAGES }));
"""


def minutes_inventees(graine, n):
    h = random.Random(graine)
    prix = {"BTC": 45000.0, "ETH": 1500.0, "SOL": 58.0, "BNB": 440.0, "XRP": 0.75, "HYPE": 64.0, "JUP": 0.18,
            "JLP": 3.2, "USDC": 1.0, "USDT": 0.999}
    t, out, choc, reste = 1766000000 // 60 * 60, [], 0.0, 0
    for _ in range(n):
        t += 60 if h.random() > .003 else 60 * h.randint(2, 90)                 # trous du relevé
        if reste == 0 and h.random() < .004:
            choc, reste = h.choice([-1, -1, 1]) * h.uniform(.0005, .01), h.randint(5, 600)
        reste = max(0, reste - 1)
        for a in prix:
            if a in alertes.STABLES:
                prix[a] = 1 + (prix[a] - 1) * .98 + h.gauss(0, .0004) + (.004 if h.random() < .002 else 0)
            else:
                prix[a] *= 1 + h.gauss(0, .0015) + (choc if reste else 0)
        lu = {a: round(p * (h.choice([.9, 1.1]) if h.random() < .0005 else 1), 6)   # prix isolé faux
              for a, p in prix.items() if h.random() > .002}
        okx = {a: round(p * (1 + h.gauss(0, .0008) + (.02 if h.random() < .002 else 0)), 6)
               for a, p in prix.items() if a != "JLP"} if h.random() > .02 else {}
        secours = [a for a in okx if a not in lu]
        # deux sources en désaccord : une troisième départage une fois sur deux
        departages = {a: sorted((lu[a], okx[a], round(prix[a] * (1 + h.gauss(0, .0008)), 6)))[1] for a in lu
                      if a in okx and a not in alertes.STABLES and abs(lu[a] / okx[a] - 1) > .01 and h.random() < .5}
        out.append([t, {**lu, **{a: okx[a] for a in secours}}, okx, secours, departages])
    return out


class Parite(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js absent")
    def test_memes_alertes_des_deux_cotes(self):
        with open(os.path.join(RACINE, "contexte_alertes.json"), encoding="utf-8") as f:
            contexte = json.load(f)
        total = 0
        for graine in range(4):
            minutes = minutes_inventees(graine, 6000)
            v, attendu = alertes.Vigie(contexte=contexte), []
            departagees = sum(bool(m[4]) for m in minutes)
            self.assertGreater(departagees, 10)
            for t, prix, okx, secours, departages in minutes:
                r = v.examiner(t, prix, okx, set(secours), departages)
                if r:
                    attendu.append([t, [[a.genre, a.actif, a.prix, a.texte, a.sens, a.telephone, a.urgence, a.niveau, a.sonore]
                                        for a in r], list(alertes.message(r))])
            with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8") as f:
                f.write(JS % json.dumps(os.path.join(RACINE, "cloudflare", "src", "alertes.js")))
                f.flush()
                s = subprocess.run(["node", f.name], input=json.dumps({"minutes": minutes, "contexte": contexte}),
                                   capture_output=True, text=True, check=True).stdout
            rendu = json.loads(s)
            for x, y in zip(attendu, rendu["out"]):
                self.assertEqual(x, y)
            self.assertEqual(len(attendu), len(rendu["out"]))
            total += sum(len(x[1]) for x in attendu)
        genres = {a[0] for x in attendu for a in x[1]}
        self.assertEqual(genres, {"volatilite", "chute_48h", "hausse_48h", "decrochage", "ecart_sources"})
        for nom, valeur in rendu["reglages"].items():      # mêmes seuils des deux côtés
            self.assertEqual(json.loads(json.dumps(getattr(alertes, nom))), valeur, nom)
        print(f"\n{total} alertes identiques dans les deux moteurs")


if __name__ == "__main__":
    unittest.main()
