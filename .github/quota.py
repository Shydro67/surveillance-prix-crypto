"""Consommation des objets durables Cloudflare, par jour UTC et par programme. N'affiche ni compte ni jeton.

Offre gratuite, remise à zéro à 0 h UTC. Une limite de lignes dépassée arrête tous les objets du compte jusque-là :
https://developers.cloudflare.com/durable-objects/platform/pricing/
Au-delà de la moitié d'une limite dans la journée, écrit un message pour le fil dans le fichier donné en argument."""
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request

LIMITES = {"rowsRead": 5_000_000, "rowsWritten": 100_000, "duration": 13_000, "requests": 100_000}
SEUIL = 0.5
API = "https://api.cloudflare.com/client/v4"


def demander(chemin, corps=None):
    req = urllib.request.Request(API + chemin, json.dumps(corps).encode() if corps else None,
                                 {"Authorization": f"Bearer {os.environ['CLOUDFLARE_API_TOKEN']}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Cloudflare répond {e.code}") from None


compte = demander("/accounts")["result"][0]["id"]
debut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=5)).date().isoformat()
JEUX = {
    "durableObjectsPeriodicGroups": "sum { rowsRead rowsWritten duration activeTime }",
    "durableObjectsInvocationsAdaptiveGroups": "sum { requests errors }",
    "workersInvocationsAdaptive": "sum { requests errors subrequests }",
}
aujourdhui, totaux = dt.datetime.now(dt.timezone.utc).date().isoformat(), {}
for jeu, champs in JEUX.items():
    for dimension in ("date scriptName", "date namespaceId", "date"):
        q = f'{{viewer{{accounts(filter:{{accountTag:"{compte}"}}){{x:{jeu}(limit:100,filter:{{date_geq:"{debut}"}},orderBy:[date_ASC]){{dimensions{{{dimension}}}{champs}}}}}}}}}'
        r = demander("/graphql", {"query": q})
        if r.get("errors"):
            print(jeu, dimension, "refusé :", r["errors"][0]["message"].replace(compte, "…")[:200])
            continue
        print(jeu)
        for l in r["data"]["viewer"]["accounts"][0]["x"]:
            d = l["dimensions"]
            print("  ", d["date"], d.get("scriptName") or d.get("namespaceId", "")[:6], json.dumps(l["sum"]))
            if d["date"] == aujourdhui and jeu.startswith("durable"):
                for k, v in l["sum"].items():
                    totaux[k] = totaux.get(k, 0) + v
        break

parts = {k: totaux.get(k, 0) / m for k, m in LIMITES.items()}
print("Part des limites du jour :", ", ".join(f"{k} {v:.1%}" for k, v in parts.items()))
trop = [f"{k} {v:.0%}" for k, v in parts.items() if v > SEUIL]
if trop and len(sys.argv) > 1:
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        f.write(f"Quota gratuit Cloudflare du jour déjà bien entamé : {', '.join(trop)} (voir .github/quota.py).")
