"""Choisit les comptes Hyperliquid suivis par le relevé et les écrit en JSON sur la sortie, prêts pour `wrangler secret bulk`.

Le classement pèse environ 40 Mo : trop pour Cloudflare, il est donc lu ici, une fois par jour. Même choix que
flux/collecter.py. La sortie contient des adresses : à envoyer à wrangler, jamais dans le journal ni dans un fichier du dépôt.
"""
import base64
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "flux"))
import collecter  # noqa: E402


def emballer(adresses):
    return base64.b64encode(b"".join(bytes.fromhex(a[2:]) for a in adresses)).decode()


if __name__ == "__main__":
    groupes = collecter.choisir(collecter.lire(collecter.CLASSEMENT, delai=60)["leaderboardRows"])
    if min(len(g) for g in groupes.values()) < 50:
        sys.exit("Classement incomplet : la liste d'hier est gardée.")
    json.dump({f"COMPTES_{g.upper()}": emballer(a) for g, a in groupes.items()}, sys.stdout)
