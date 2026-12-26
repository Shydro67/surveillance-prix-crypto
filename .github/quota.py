"""Consommation des objets durables Cloudflare, par jour UTC et par programme. N'affiche ni compte ni jeton."""
import datetime as dt
import json
import os
import urllib.error
import urllib.request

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
        break
