"""Coinbase pendant une chute de tout le marché (26/12/2026) : comme `kraken.py`, pour la règle suivie sans argent qui achète là (R21).

Ses paires en USDC partagent le carnet de ses paires en dollars : seules celles qui ont les deux sont suivies, et lues en dollars. Une lecture est gardée ainsi :
  [instant de la demande, millisecondes de la réponse, {paire: [ce qui est refusé]}]     pour "etat" ; {} : tout est permis. limit_only : pas d'ordre au marché
  [instant de la demande, millisecondes de la réponse, acheteurs, vendeurs, heure du carnet]     pour une crypto : 25 rangs [prix, taille] de chaque côté
  [instant de la demande, millisecondes, erreur]                                         refus, panne ou réponse trop lente
Coinbase sert ces pages depuis un cache : l'heure du carnet est celle de son dernier changement, moins de 3 secondes avant la lecture le 26/12/2026, sauf pour
une crypto peu échangée (17 secondes). Données publiques, sans compte ni clé.
"""
import collectes
import kraken

MARCHES = "https://api.coinbase.com/api/v3/brokerage/market/"
PRIX = "https://api.exchange.coinbase.com/products/stats"
INTERDITS = ("trading_disabled", "is_disabled", "view_only", "cancel_only", "auction_mode")      # la règle n'achète pas ces paires
SANS = frozenset(                       # comme la règle : ni BTC ni ETH ni leurs doubles, ni monnaies, ni or
    kraken.SANS | set("CBBTC CBADA CBDOGE CBLTC CBXRP PAX USDP BUSD USDY SYRUPUSDC MUSD ZUSD GYEN".split()))
AILLEURS = {"LIGHTER": "LIT", "TON": "GRAM"}      # nom de Coinbase -> nom de Hyperliquid et des bourses de autres.py, prix comparés le 26/12/2026


def etat(paires):
    def garder(d):
        lues = {p["product_id"]: p for p in d["products"]}
        refus = {p: [r for r in (*INTERDITS, "post_only", "limit_only") if lues[p][r]] if p in lues else ["absente"] for p in paires}
        return [{p: r for p, r in refus.items() if r}]
    return kraken.chronometrer(MARCHES + "products?product_type=SPOT&" + "&".join("product_ids=" + p for p in paires), garder)


def carnet(paire):
    return kraken.chronometrer(f"{MARCHES}product_book?product_id={paire}&limit=25",
                               lambda d: [*([[x["price"], x["size"]] for x in d["pricebook"][cote]] for cote in ("bids", "asks")), d["pricebook"]["time"]])


def bonne(lecture):
    """Coinbase a répondu ce qu'on lui demandait."""
    return bool(lecture) and (len(lecture) == 5 or isinstance(lecture[2], dict))


class Paires(kraken.Paires):
    chez_hyperliquid = AILLEURS

    def nommer(self):
        return {p["base_currency_id"]: p["product_id"] for p in collectes._json(MARCHES + "products?product_type=SPOT&limit=1000", timeout=kraken.DELAI)["products"]
                if p["quote_currency_id"] == "USD" and p["base_currency_id"] + "-USDC" in p["alias_to"] and p["status"] == "online"
                and p["base_currency_id"] not in SANS and not any(p[r] for r in INTERDITS)}

    def cotes(self):
        r = {p: x["stats_24hour"] for p, x in collectes._json(PRIX, timeout=kraken.DELAI).items()}
        return {c: (float(r[p]["last"]), float(r[p]["last"]) * float(r[p]["volume"])) for c, p in self.noms.items() if r.get(p, {}).get("last")}
