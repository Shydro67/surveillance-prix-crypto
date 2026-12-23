"""Lecture d'états passés sur cinq chaînes, par des nœuds publics d'archives sans compte, et cotation exacte d'un échange à un bloc donné."""
import functools
import json
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

NOEUDS = {"Ethereum": ("https://eth.drpc.org", "https://eth-mainnet.public.blastapi.io", "https://eth.api.pocket.network"),
          "Base": ("https://mainnet.base.org", "https://base-mainnet.public.blastapi.io", "https://base.api.pocket.network"),
          "Arbitrum": ("https://arbitrum-one.public.blastapi.io", "https://arb-one.api.pocket.network"),
          "Gnosis": ("https://rpc.gnosischain.com",),
          "BNB Chain": ("https://bsc-mainnet.public.blastapi.io", "https://bsc.api.pocket.network")}
# nœuds qui rendent les journaux, et nombre de blocs par demande
JOURNAUX = {"Ethereum": (("https://public-eth.nownodes.io", "https://rpc.mevblocker.io"), 5000),
            "Base": (("https://base.api.pocket.network", "https://base-rpc.publicnode.com"), 10000),
            "Arbitrum": (("https://arb1.arbitrum.io/rpc", "https://arb-one.api.pocket.network"), 100000),
            "Gnosis": (("https://rpc.gnosischain.com",), 50000),
            "BNB Chain": (("https://bsc.api.pocket.network",), 5000)}
SECONDES = {"Ethereum": 12.05, "Base": 0.2, "Arbitrum": 0.25, "Gnosis": 5.2, "BNB Chain": 0.45}      # durée d'un bloc, pour la première approche
ZERO = "0x" + "0" * 40
GROUPEUR = "0xcA11bde05977b3631167028862bE2a173976CA11"                                             # Multicall3, même adresse partout

# monnaies contre lesquelles un jeton s'échange : adresse, décimales
MONNAIES = {
    "Ethereum": {"WETH": ("0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2", 18), "USDC": ("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", 6),
                 "USDT": ("0xdac17f958d2ee523a2206206994597c13d831ec7", 6), "DAI": ("0x6b175474e89094c44da98b954eedeac495271d0f", 18),
                 "WBTC": ("0x2260fac5e5542a773aa44fbcfedf7c193bc2c599", 8)},
    "Base": {"WETH": ("0x4200000000000000000000000000000000000006", 18), "USDC": ("0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", 6),
             "USDBC": ("0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca", 6), "CBBTC": ("0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf", 8),
             "VIRTUAL": ("0x0b3e328455c4059eeb9e3f84b5543f74e24e7e1b", 18), "AERO": ("0x940181a94a35a4569e4529a3cdfb74e38fd98631", 18)},
    "Arbitrum": {"WETH": ("0x82af49447d8a07e3bd95bd0d56f35241523fbab1", 18), "USDC": ("0xaf88d065e77c8cc2239327c5edb3a432268e5831", 6),
                 "USDCE": ("0xff970a61a04b1ca14834a43f5de4533ebddb5cc8", 6), "USDT": ("0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9", 6),
                 "ARB": ("0x912ce59144191c1204e64559fe8253a0e49e6548", 18)},
    "Gnosis": {"WXDAI": ("0xe91d153e0b41518a2ce8dd3d7944fa863463a97d", 18), "USDC": ("0xddafbb505ad214d7b80b1f830fccc89b60fb7a83", 6),
               "USDCE": ("0x2a22f9c3b484c3629090feed35f17ff8f88f76f0", 6), "WETH": ("0x6a023ccd1ff6f2045c3309768ead9e68f978f6e1", 18),
               "GNO": ("0x9c58bacc331c9aa871afd802db6379a98e80cedb", 18), "SDAI": ("0xaf204776c7245bf4147c2612bf6e5972ee483701", 18),
               "EURE": ("0xcb444e90d8198415266c6a2724b7900fb12fc56e", 18), "WSTETH": ("0x6c76971f98945ae98dd7d4dfca8711ebea946ea6", 18)},
    "BNB Chain": {"WBNB": ("0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c", 18), "USDT": ("0x55d398326f99059ff775485246999027b3197955", 18),
                  "USDC": ("0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d", 18), "BTCB": ("0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c", 18),
                  "USD1": ("0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d", 18), "FDUSD": ("0xc5f0f7b66764f6ec8c8dff7ba683102295e16409", 18),
                  "BUSD": ("0xe9e7cea3dedca5984780bafc599bd69add087d56", 18), "CAKE": ("0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82", 18),
                  "WETH": ("0x2170ed0880ac9a755fd29b2688956bd959f933f8", 18)}}

# usines des bourses : genre de bassin, adresse
USINES = {
    "Ethereum": (("uv2", "0x5c69bee701ef814a2b6a3edd4b1652cb9cc5aa6f"), ("uv2s", "0xc0aee478e3658e2610c5f7a4a2e1777ce9e4f2ac"),
                 ("uv3", "0x1f98431c8ad98523631ae4a59f267346ea31f984"), ("pan3", "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865")),
    "Base": (("uv2", "0x8909dc15e40173ff4699343b6eb8132c65e18ec6"), ("uv3", "0x33128a8fc17869897dce68ed026d694621f6fdfd"),
             ("aero", "0x420dd381b31aef6683db6b902084cb0ffece40da"), ("slip", "0x5e7bb104d84c7cb9b682aac2f3d509f5f406809a"),
             ("slip2", "0xade65c38cd4849adba595a4323a8c7ddfe89716a"), ("slip3", "0x9cb220581b91b0c83223012fe69688b92ad07a76"),
             ("slip4", "0xf8f2eb4940cfe7d13603dddd87f123820fc061ef"), ("uv2s", "0x71524b4f93c58fcbf659783284e38825f0622859"),
             ("pan3", "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865"), ("alien", "0x3e84d913803b02a4a7f027165e8ca42c14c0fde7")),
    "Arbitrum": (("uv3", "0x1f98431c8ad98523631ae4a59f267346ea31f984"), ("uv2", "0xf1d7cc64fb4452f05c498126312ebe29f30fbcf9"),
                 ("uv2s", "0xc35dadb65012ec5796536bd9864ed8773abc74c4"), ("sus3", "0x1af415a1eba07a4986a52b6f2e7de7003d82231e"),
                 ("cam2", "0x6eccab422d763ac031210895c81787e87b43a652"), ("cam3", "0x1a3c9b1d2f0529d97f2afc5136cc23e58f1fd35b"),
                 ("pan3", "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865")),
    "Gnosis": (("hon2", "0xa818b4f111ccac7aa31d0bcc0806d64f2e0737d7"), ("swp2", "0x5d48c95adffd4b40c1aaadc4e08fc44117e02179"),
               ("uv2s", "0xc35dadb65012ec5796536bd9864ed8773abc74c4"), ("swp3", "0xa0864cca6e114013ab0e27cbd5b6f4c8947da766"),
               ("uv3", "0xe32f7dd7e3f098d518ff19a22d5f028e076489b1"), ("sus3", "0xf78031cbca409f2fb6876bdfdbc1b2df24cf9bef")),
    "BNB Chain": (("pan2", "0xca143ce32fe78f1f7019d7d551a6402fc5350c73"), ("pan3", "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865"),
                  ("uv3", "0xdb1d10011ad0ff90774d0c6bb92e5c5c8b4461f7"), ("uv2", "0x8909dc15e40173ff4699343b6eb8132c65e18ec6"),
                  ("bis2", "0x858e3312ed3a876947ea49d572a7c42de08af7ee"), ("the3", "0x306f06c147f064a010530292a1eb6737c3e378e4"),
                  ("fst2", "0x9a272d734c5a0d7d84e0a892e891a553e8066dce"))}
PAR_FRAIS = {"uv3": (100, 500, 3000, 10000), "sus3": (100, 500, 3000, 10000), "pan3": (100, 500, 2500, 10000), "alien": (200, 750, 10000)}
PAR_PAS = {"slip": (1, 10, 50, 100, 200, 500, 2000), **dict.fromkeys(("slip2", "slip3", "slip4"), (1, 10, 50, 100, 150, 200, 500, 2000))}
ALGEBRE = ("cam3", "swp3", "the3")
DEUX = {"uv2": .003, "uv2s": .003, "hon2": .003, "swp2": .0025, "pan2": .0025, "bis2": .002, "fst2": .003}        # bassins à produit constant : frais
SANS_COTATION = ("slip2", "slip3", "slip4", "alien")                                                             # montant calculé, pas demandé
COTATION = {
    "Ethereum": {"uv3": "0x61ffe014ba17989e743c5f6cb21bf9697530b21e", "pan3": "0xb048bbc1ee6b733fffcfb9e9cef7375518e25997",
                 "uv4": "0x52f0e24d1c21c8a0cb1e5a5dd6198556bd9e1203"},
    "Base": {"uv3": "0x3d4e44eb1374240ce5f1b871ab261cd16335b76a", "slip": "0x254cf9e1e6e233aa1ac962cb9b05b2cfeaae15b0",
             "pan3": "0xb048bbc1ee6b733fffcfb9e9cef7375518e25997", "uv4": "0x0d5e0f971ed27fbff6c2837bf31316121532048d"},
    "Arbitrum": {"uv3": "0x61ffe014ba17989e743c5f6cb21bf9697530b21e", "pan3": "0xb048bbc1ee6b733fffcfb9e9cef7375518e25997",
                 "sus3": "0x0524e833ccd057e4d7a296e3aaab9f7675964ce1", "cam3": "0x0fc73040b26e9bc8514fa028d998e73a254fa76e",
                 "uv4": "0x3972c00f7ed4885e145823eb7c655375d275a1c5"},
    "Gnosis": {"uv3": "0x7e9cb3499a6cee3babe5c8a3d328ea7fd36578f4", "sus3": "0xb1e835dc2785b52265711e17fccb0fd018226a6e",
               "swp3": "0xcbad9fdf0d2814659eb26f600efdeaf005eda0f7"},
    "BNB Chain": {"pan3": "0xb048bbc1ee6b733fffcfb9e9cef7375518e25997", "uv3": "0x78d78e420da98ad378d7799be8f4af69033eb077",
                  "the3": "0xea68020d6a9532eec42d4db0f92b83580c39b2ca", "uv4": "0x9f75dd27d6664c475b90e105573e550ff69437b0"}}
ETATS_V4 = {"Ethereum": "0x7ffe42c4a5deea5b0fec41c94c136cf115597227", "Base": "0xa3c0c9b65bad0b08107aa264b0f3db444b867a71",
            "Arbitrum": "0x76fd297e2d437cd7f76d50f01afe6160f86e9990", "BNB Chain": "0xd13dd3d6e93f276fafc9db9e6bb47c1180aee0c4"}
POSITIONS_V4 = {"Ethereum": "0xbd216513d74c8cf14cf4747e6aaa6420ff64ee9e", "Base": "0x7c5f5a4bbd8fd63184577525326123b519429bdc",
                "Arbitrum": "0xd88f38f930b7952f2db2432cb002e7abbf3dd869", "BNB Chain": "0x7a4a5c919ae2541aed11041a1aeee68f1287f95b"}
# monnaies qui ne sont ni dollar, ni ETH, ni BNB : comment lire leur prix au même bloc, et coût du détour
DETOURS = {
    "Ethereum": {"WBTC": ("btc", None, .0005)},
    "Base": {"VIRTUAL": ("reserves", ("0xe31c372a7af875b3b5e0f3713b17ef51556da667", "WETH"), .003),
             "AERO": ("reserves", ("0x6cdcb1c4a4d1c3c6d054b27ac5b77e89eafb971d", "USDC"), .003), "CBBTC": ("btc", None, .0005)},
    "Arbitrum": {"ARB": ("racine", ("0xc6f780497a95e246eb9449f5e4770916dcd6396a", "WETH"), .0005)},
    "Gnosis": {"GNO": ("oracle", "0x22441d81416430a54336ab28765abd31a792ad37", .003), "SDAI": ("parts", None, .0005), "EURE": ("euro", None, .001),
               "WSTETH": ("ratio", "0x0064ac007ff665cf8d0d3af5e0ad1c26a3f853ea", .001)},
    "BNB Chain": {"BTCB": ("btc", None, 0.), "WETH": ("eth", None, 0.),
                  "CAKE": ("racine", ("0x7f51c8aaa6b0599abd16674e2b17fec7a9f674a1", "USDT"), 0.)}}

h = lambda n: hex(n)[2:].rjust(64, "0")
a = lambda x: x.lower().replace("0x", "").rjust(64, "0")
mot = lambda b, k: int.from_bytes(b[32 * k:32 * k + 32], "big") if b and len(b) >= 32 * k + 32 else None


def web(url, corps=None, essais=5, delai=40):
    for k in range(essais):
        try:
            r = urllib.request.Request(url, json.dumps(corps).encode() if corps else None, {"content-type": "application/json", "user-agent": "lecteur/1.0"})
            with urllib.request.urlopen(r, timeout=delai) as f:
                return json.loads(f.read())
        except Exception:
            if k == essais - 1:
                raise
            time.sleep(1.5 * (k + 1))


def demander(ch, methode, params, noeuds=None, essais=10):
    noeuds, erreur = noeuds or NOEUDS[ch], ""
    k0 = random.randrange(len(noeuds))
    for k in range(essais):
        try:
            r = web(noeuds[(k0 + k) % len(noeuds)], {"jsonrpc": "2.0", "id": 1, "method": methode, "params": params}, essais=1, delai=20)
            if r.get("result") is not None:
                return r["result"]
            erreur = str(r.get("error"))[:160]
        except Exception as e:
            erreur = repr(e)[:160]
        time.sleep(min(20, 3 * (k + 1)) if "429" in erreur else min(8, .4 * (k + 1)))      # 429 : le nœud demande de ralentir
    raise RuntimeError(f"{ch} {methode} {erreur}")


def multi(ch, appels, bloc):
    """[(adresse, données)] -> [octets ou None], lus ensemble au même bloc ; un échec isolé rend None."""
    n = len(appels)
    if n > 60:
        return multi(ch, appels[:n // 2], bloc) + multi(ch, appels[n // 2:], bloc)
    if not n:
        return []
    corps, debuts = [], []
    for ad, d in appels:
        d = d.replace("0x", "")
        debuts.append(sum(len(c) // 2 for c in corps) + 32 * n)
        corps.append(a(ad) + h(1) + h(96) + h(len(d) // 2) + d.ljust((len(d) + 63) // 64 * 64, "0"))
    donnees = "0x82ad56cb" + h(32) + h(n) + "".join(map(h, debuts)) + "".join(corps)
    gaz = hex(400_000_000 if ch == "Arbitrum" else 45_000_000)
    r = bytes.fromhex(demander(ch, "eth_call", [{"to": GROUPEUR, "data": donnees, "gas": gaz}, hex(bloc) if isinstance(bloc, int) else bloc])[2:])
    ent = lambda o: int.from_bytes(r[o:o + 32], "big")
    base, sortie = ent(0), []
    for k in range(ent(base)):
        o = base + 32 + ent(base + 32 + 32 * k)
        q = o + ent(o + 32)
        sortie.append(r[q + 32:q + 32 + ent(q)] if ent(o) and ent(q) else None)
    return sortie


def journaux(ch, filtre, debut, fin):
    """Journaux d'un contrat du bloc `debut` au bloc `fin`, compris."""
    noeuds, pas = JOURNAUX[ch]

    def lot(p, q):
        try:
            return demander(ch, "eth_getLogs", [{**filtre, "fromBlock": hex(p), "toBlock": hex(q)}], noeuds, essais=6)
        except RuntimeError:                      # certains nœuds refusent les longues tranches : en deux
            if q - p < 200:
                raise
            return lot(p, (p + q) // 2) + lot((p + q) // 2 + 1, q)
    with ThreadPoolExecutor(3) as ex:
        return [j for l in ex.map(lambda p: lot(p, min(p + pas - 1, fin)), range(debut, fin + 1, pas)) for j in l]


def heure(ch, bloc):
    r = demander(ch, "eth_getBlockByNumber", [hex(bloc) if isinstance(bloc, int) else bloc, False])
    return int(r["number"], 16), int(r["timestamp"], 16), int(r.get("baseFeePerGas") or "0x0", 16)


def bloc_a(ch, t, connu=None):
    """Premier bloc à l'heure t ou après (à quelques secondes près), en partant d'un couple (bloc, heure) connu.

    La durée d'un bloc n'est qu'un point de départ : elle change d'une année à l'autre (Base est passée de 2 à 0,2 seconde fin 2026)."""
    b, tb = connu or heure(ch, "latest")[:2]
    marge, bas, haut = {"Ethereum": 24, "Gnosis": 15}.get(ch, 3), None, None      # derniers blocs connus avant et après t
    for k in range(60):
        if tb < t:
            bas = b, tb
        elif tb - t <= marge:
            return b
        else:
            haut = b, tb
        if bas and haut:
            (b0, t0), (b1, t1) = bas, haut
            if b1 - b0 <= 1:
                return b1
            n = (b0 + b1) // 2 if k % 3 == 2 else b0 + int((t - t0) / (t1 - t0) * (b1 - b0))
            n = min(b1 - 1, max(b0 + 1, n))
        else:
            n = max(1, b + (int((t - tb) / SECONDES[ch]) or (1 if t > tb else -1)) * 2 ** min(k, 6))
        b, tb = n, heure(ch, n)[1]
    raise RuntimeError(f"{ch} : bloc introuvable à l'heure {t}")


@functools.lru_cache(None)
def _bougie(symbole, t):
    r = web(f"https://data-api.binance.vision/api/v3/klines?symbol={symbole}&interval=5m&startTime={t * 1000}&limit=1")
    if not r or r[0][0] - t * 1000 > 3600_000:
        raise RuntimeError(f"pas de cours {symbole} à {t}")
    return float(r[0][1])


def cours(monnaie, t):
    """Prix en dollars de l'ETH, du BTC ou du BNB : ouverture de la bougie de 5 minutes en cours à l'heure t (Binance, comptant)."""
    return _bougie(monnaie + "USDT", int(t) // 300 * 300)


def gaz_natif(ch):
    return "BNB" if ch == "BNB Chain" else "ETH"


def prix_monnaies(ch, bloc, t):
    """Prix en dollars des monnaies de la chaîne à ce bloc, et coût du détour pour celles qu'on n'a pas en main."""
    P, cout, lire = {"ETH": cours(gaz_natif(ch), t)}, {}, []                     # « ETH » : la monnaie native, telle qu'elle est dans les bassins V4
    for q in MONNAIES[ch]:
        genre, ou, c = DETOURS[ch].get(q, (None, None, 0.))
        cout[q] = c
        if genre is None:
            P[q] = cours("BNB" if q == "WBNB" else "ETH", t) if q in ("WETH", "WBNB") else 1.0
        elif genre in ("btc", "eth"):
            P[q] = cours(genre.upper(), t)
        elif genre == "euro":
            P[q] = 1.1
        else:
            adresse = MONNAIES[ch][q][0] if genre == "parts" else ou if isinstance(ou, str) else ou[0]
            lire.append((q, genre, ou, (adresse, {"reserves": "0x0902f1ac", "racine": "0x3850c7bd", "parts": "0x07a2d13a" + h(10 ** 18)}.get(genre, "0x50d25bcd"))))
    for (q, genre, ou, _), r in zip(lire, multi(ch, [x[3] for x in lire], bloc)):
        if not r:
            continue
        if genre in ("reserves", "racine"):
            (ad, dec), (autre, dautre) = MONNAIES[ch][q], MONNAIES[ch][ou[1]]
            premier = int(ad, 16) < int(autre, 16)
            v = mot(r, 1) / mot(r, 0) if genre == "reserves" else (mot(r, 0) / 2 ** 96) ** 2
            P[q] = (v if premier else 1 / v) * 10 ** (dec - dautre) * P[ou[1]]
        elif genre == "parts":
            P[q] = mot(r, 0) / 1e18
        elif genre == "oracle":
            P[q] = mot(r, 0) / 1e8
        else:
            P[q] = P["ETH"] * (mot(r, 0) / 1e18 if mot(r, 0) > 1e12 else 1.18)
    return P, cout


def bassins(ch, jeton):
    """Bassins du jeton contre les monnaies connues : usines des bourses, et Uniswap V4 d'après DexScreener."""
    D = []
    for q, (ad, _) in MONNAIES[ch].items():
        if ad == jeton:
            continue
        for g, usine in USINES[ch]:
            if g in PAR_FRAIS:
                D += [(q, g, f, usine, "0x1698ee82" + a(jeton) + a(ad) + h(f)) for f in PAR_FRAIS[g]]
            elif g in PAR_PAS:
                D += [(q, g, s, usine, "0x28af8d0b" + a(jeton) + a(ad) + h(s)) for s in PAR_PAS[g]]
            elif g == "aero":
                D += [(q, g, s, usine, "0x79bc57d5" + a(jeton) + a(ad) + h(s)) for s in (0, 1)]
            else:
                D.append((q, g, 0, usine, ("0xd9a641e1" if g in ALGEBRE else "0xe6a43905") + a(jeton) + a(ad)))
    r = [{"quote": q, "genre": g, "par": p, "pool": "0x" + b[12:32].hex()}
         for (q, g, p, _, _), b in zip(D, multi(ch, [(x[3], x[4]) for x in D], "latest")) if b and mot(b, 0)]
    if ch in POSITIONS_V4:
        nom = {"BNB Chain": "bsc"}.get(ch, ch.lower())
        v4 = sorted({p["pairAddress"].lower() for p in web(f"https://api.dexscreener.com/token-pairs/v1/{nom}/{jeton}") or []
                     if len(p["pairAddress"]) == 66 and p["dexId"] == "uniswap"})
        connues = {v[0]: k for k, v in MONNAIES[ch].items()}
        connues[ZERO] = "ETH"
        for i, b in zip(v4, multi(ch, [(POSITIONS_V4[ch], "0x86b6be7d" + i[2:52] + "0" * 14) for i in v4], "latest")):      # poolKeys(bytes25)
            if not b or not mot(b, 3):
                continue
            cle = ["0x" + b[12:32].hex(), "0x" + b[44:64].hex(), mot(b, 2), mot(b, 3), "0x" + b[140:160].hex()]
            autre = cle[1] if cle[0] == jeton else cle[0]
            if autre in connues:
                r.append({"quote": connues[autre], "genre": "uv4", "par": cle[2], "pool": i, "cle": cle})
    return r


def _etat(ch, p):
    g = p["genre"]
    if g in DEUX or g in ("cam2", "aero"):
        return [(p["pool"], "0x0902f1ac")]
    if g in ALGEBRE:
        return [(p["pool"], "0xe76c01e4"), (p["pool"], "0x1a686502")]
    if g == "uv4":
        return [(ETATS_V4[ch], "0xc815641c" + a(p["pool"])), (ETATS_V4[ch], "0xfa6793d5" + a(p["pool"]))]
    return [(p["pool"], "0x3850c7bd"), (p["pool"], "0x1a686502")] + ([(p["pool"], "0xddca3f43")] if g in SANS_COTATION else [])


def _demande(ch, p, entre, sort, q):
    """Appel du contrat de cotation : q unités brutes de `entre` contre `sort`. None quand le calcul suffit ou qu'il n'y a pas de contrat."""
    g, c = p["genre"], COTATION[ch].get(p["genre"])
    if g in ("cam2", "aero"):
        return p["pool"], "0xf140a35a" + h(q) + a(entre)
    if g in DEUX or not c:
        return None
    if g in ALGEBRE:
        return c, "0x2d9ebd1d" + a(entre) + a(sort) + h(q) + h(0)
    if g == "uv4":
        k = p["cle"]
        return c, "0xaa9d21cb" + h(32) + a(k[0]) + a(k[1]) + h(k[2]) + h(k[3]) + a(k[4]) + h(int(entre.lower() == k[0].lower())) + h(q) + h(256) + h(0)
    return c, ("0x9e7defe6" if g == "slip" else "0xc6a5026a") + a(entre) + a(sort) + h(q) + h(p["par"]) + h(0)


def lire(ch, jeton, dec, liste, bloc, achat=None, vente=None, prix=None, garder=7):
    """État des bassins à ce bloc, puis montant exact rendu par les sept meilleurs.

    `achat` : {monnaie: montant brut à dépenser} ; `vente` : quantité brute de jetons. Chaque bassin rendu a `mid` (prix du milieu, en monnaie
    par jeton), `prof` (monnaie au prix du milieu) et `sort` (montant brut obtenu, 0 si le bassin refuse)."""
    appels, debut, S = [], [], []
    for p in liste:
        debut.append(len(appels))
        appels += _etat(ch, p)
    r = multi(ch, appels, bloc)
    for p, i in zip(liste, debut):
        g, e = p["genre"], r[i]
        qa, qd = (ZERO, 18) if p["quote"] == "ETH" else MONNAIES[ch][p["quote"]]
        premier = int(jeton, 16) < int(qa, 16)                                    # le jeton est la monnaie 0 du bassin
        o = {"p": p, "qa": qa, "qd": qd, "premier": premier, "mid": None, "sort": None}
        mise = vente or (achat or {}).get(p["quote"])
        if not e:
            continue
        if g in DEUX or g in ("cam2", "aero"):
            x, y = mot(e, 0), mot(e, 1)
            if not x or not y:
                continue
            rj, rq = (x, y) if premier else (y, x)
            o.update(rq=rq, prof=rq / 10 ** qd)
            if not (g == "aero" and p["par"] == 1):                               # bassin stable : pas de prix du milieu simple
                o["mid"] = rq / rj * 10 ** (dec - qd)
            if mise:
                k = mise * (1 - DEUX.get(g, .003))
                o["sort"] = int(rq * k / (rj + k) if vente else rj * k / (rq + k))
        else:
            s, L = mot(e, 0), mot(r[i + 1], 0)
            if not s or not L:
                continue
            q = s / 2 ** 96
            o.update(q=q, L=L, mid=(q * q if premier else 1 / (q * q)) * 10 ** (dec - qd), prof=(L * q if premier else L / q) / 10 ** qd)
            if mise:
                frais = (mot(r[i + 2], 0) or 10000) if g in SANS_COTATION else p["par"] if g in ("uv3", "sus3", "pan3") else 3000
                k = mise * (1 - min(frais, 200000) / 1e6)
                if premier != bool(vente):                                        # la racine du prix monte : on donne la monnaie 1
                    o["sort"] = int(L * (1 / q - 1 / (q + k / L)))
                else:
                    o["sort"] = int(L * (q - L * q / (L + k * q)))
        S.append(o)
    if mise_ := vente or achat:
        valeur = lambda o: o["sort"] if achat else o["sort"] / 10 ** o["qd"] * (prix or {}).get(o["p"]["quote"], 1)
        meilleurs = sorted((o for o in S if o["sort"]), key=valeur, reverse=True)
        meilleurs = [o for o in meilleurs if _demande(ch, o["p"], ZERO, ZERO, 1)][:garder]
        demandes = [_demande(ch, o["p"], *((jeton, o["qa"], vente) if vente else (o["qa"], jeton, achat[o["p"]["quote"]]))) for o in meilleurs]
        try:
            rendu = multi(ch, demandes, bloc)
        except RuntimeError:                                                       # trop lourd ensemble : un par un
            rendu = []
            for d in demandes:
                try:
                    rendu += multi(ch, [d], bloc)
                except RuntimeError:
                    rendu.append(None)
        for o, x in zip(meilleurs, rendu):
            o["sort"] = mot(x, 0) or 0 if x else 0
    return S


def impact(o, dq):
    """Hausse du prix si dq (montant brut de monnaie) passait en une fois par ce bassin, à liquidité constante."""
    if "rq" in o:
        return min((1 + dq / o["rq"]) ** 2 - 1, 50)
    return min((1 + (dq / o["L"] / o["q"] if o["premier"] else dq * o["q"] / o["L"])) ** 2 - 1, 50)
