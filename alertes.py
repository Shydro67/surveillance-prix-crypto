"""Moteur d'alertes (22/12/2026), séparé du relevé pour pouvoir être rejoué sur le passé.

`Vigie.examiner(t, prix, prix_okx, de_secours, departages)` reçoit les prix d'une minute et rend la liste des alertes :

| genre        | quand                                                                          | téléphone |
| ------------ | ------------------------------------------------------------------------------ | --------- |
| volatilite   | variation trop forte sur 15 min ou 1 h (SEUIL_1H, SEUIL_15M)                     | oui       |
| chute_48h    | baisse de 8, 12, 18 %... sous le plus haut des 48 dernières heures (NIVEAUX_48H) | oui       |
| hausse_48h   | même mesure à la hausse, au-dessus du plus bas des 48 dernières heures           | non       |
| decrochage   | USDC ou USDT à plus de 0,5 % du dollar                                          | oui       |
| ecart_sources| Kraken et OKX en désaccord de plus de 1,5 %                                     | non       |

Règles communes :
- deux relevés de suite avant toute alerte, et accord de la deuxième source à 1 % près ; si elles se contredisent,
  le prix du milieu avec une troisième source (`departages`) : une plateforme figée en plein krach ne bloque rien ;
- pas deux fois la même alerte en moins d'une heure (volatilité) ; un niveau de chute ne sonne qu'une fois,
  puis se réarme quand la moitié de la baisse est effacée ;
- le téléphone ne sonne que pour une baisse de BTC ou BNB (les deux repères du marché suivis ici), pour un niveau
  de chute plus grave (`urgence`) sur n'importe quel actif, ou pour un décrochage de l'USDC ou de l'USDT ;
  les autres alertes du téléphone arrivent sans son ;
- une vague = une sonnerie : pas de nouvelle sonnerie dans les 2 h, sauf niveau plus grave ;
- la nuit (23 h à 7 h, heure de Paris), seuls les niveaux plus graves et les décrochages sonnent.

Les seuils ont été choisis en rejouant ce même code sur les prix à la minute de 2022 à 2026 : depuis 2024,
2 sonneries un mois ordinaire, 15 le pire mois, et 8 notifications silencieuses un mois ordinaire.
"""
from bisect import bisect_left
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

# Volatilité anormale : variation en % sur 1 h et sur 15 min
SEUIL_1H = {"BTC": 4, "ETH": 5, "SOL": 6, "BNB": 5, "XRP": 6, "HYPE": 7, "JUP": 8}
SEUIL_15M = {k: round(v * 0.6, 1) for k, v in SEUIL_1H.items()}
# Chute lente (ou hausse) sur 48 h : niveaux en %
NIVEAUX_48H = {"BTC": (8, 12, 18), "ETH": (12, 18, 25), "SOL": (14, 20, 30), "BNB": (8, 12, 18),
               "XRP": (14, 20, 30), "HYPE": (15, 22, 30)}
FENETRE_48H = 48 * 3600
STABLES = ("USDC", "USDT")
ECART_STABLE = 0.5        # % d'écart à 1 $
ECART_SOURCES = 1.5       # % d'écart Kraken / OKX qui est noté (au plus 1 fois / 6 h)
ECART_CONFIRMATION = 1.0  # une alerte de mouvement part seulement si OKX est à moins de 1 % de Kraken
PAUSE_ALERTE_S = 3600     # pas deux alertes du même genre sur le même actif en moins d'1 h
PAUSE_ECART_S = 6 * 3600
VAGUE_S = 2 * 3600        # une seule sonnerie par vague de 2 h
PARIS = ZoneInfo("Europe/Paris")
NUIT = (23, 7)            # de 23 h à 7 h : pas de sonnerie pour un premier niveau de baisse
SONORES = ("BTC", "BNB")  # actifs dont une baisse anormale fait sonner le téléphone


def fmt(p):
    return f"{p:.4f}".rstrip("0").rstrip(".") if p < 10 else f"{p:.2f}"


def fr(x, n=1, signe=False):
    """Nombre à la française : 8,1 ou +4,2."""
    return f"{x:{'+' if signe else ''}.{n}f}".replace(".", ",").replace("-", "−")


class Serie:
    """Prix récents d'un actif : variation sur une durée, plus haut et plus bas de 48 h confirmés."""

    def __init__(self, garde_s=75 * 60):
        self.garde_s = garde_s
        self.t, self.p = [], []
        self.hauts, self.bas = deque(), deque()   # files monotones : (instant, valeur)

    def ajouter(self, t, p):
        if self.t and t <= self.t[-1]:
            return
        # un sommet (ou un creux) ne compte que s'il tient deux relevés de suite : un prix isolé faux est ignoré
        if self.p and t - self.t[-1] <= 600:
            h, b = min(p, self.p[-1]), max(p, self.p[-1])
            while self.hauts and self.hauts[-1][1] <= h:
                self.hauts.pop()
            self.hauts.append((t, h))
            while self.bas and self.bas[-1][1] >= b:
                self.bas.pop()
            self.bas.append((t, b))
        for f in (self.hauts, self.bas):
            while f and f[0][0] < t - FENETRE_48H:
                f.popleft()
        self.t.append(t)
        self.p.append(p)
        if len(self.t) > 400 and self.t[len(self.t) // 2] < t - self.garde_s:
            i = bisect_left(self.t, t - self.garde_s)
            del self.t[:i], self.p[:i]

    def il_y_a(self, t, duree_s):
        """Prix d'il y a `duree_s` secondes : premier relevé qui suit (80 % de la durée au moins),
        sinon le dernier qui précède (150 % au plus) ; None si le relevé a un trop grand trou."""
        i = bisect_left(self.t, t - duree_s)
        if i < len(self.t) and self.t[i] <= t - 0.8 * duree_s:
            return self.p[i]
        if i > 0 and self.t[i - 1] >= t - 1.5 * duree_s:
            return self.p[i - 1]
        return None


def nuit(t):
    h = datetime.fromtimestamp(t, PARIS).hour
    return h >= NUIT[0] or h < NUIT[1]


class Alerte:
    def __init__(self, genre, actif, prix, texte, sens="", telephone=True, urgence=False, niveau=None):
        self.genre, self.actif, self.prix, self.texte = genre, actif, prix, texte
        self.sens, self.telephone, self.urgence, self.niveau = sens, telephone, urgence, niveau
        self.sonore = False

    def __repr__(self):
        return f"<{self.genre} {self.actif} {self.texte}>"


class Vigie:
    def __init__(self, etat=None, contexte=None):
        self.series = {}
        e = etat or {}
        self.vus = set(map(tuple, e.get("vus", [])))
        self.derniere = {tuple(k.split("|", 1)): v for k, v in e.get("derniere", {}).items()}
        self.declenches = set(map(tuple, e.get("declenches", [])))   # (genre, actif, niveau) déjà signalés
        self.vague = dict(e.get("vague", {}))                        # sens -> instant de la dernière sonnerie
        self.contexte = contexte or {}

    def etat(self):
        return {"vus": sorted(map(list, self.vus)), "derniere": {"|".join(k): v for k, v in self.derniere.items()},
                "declenches": sorted(map(list, self.declenches)), "vague": self.vague}

    def charger(self, t, prix, prix_okx=None, de_secours=(), departages=None):
        """Alimente l'historique sans chercher d'alerte. Un prix que la deuxième source contredit (plus de 1 %
        d'écart) n'entre pas dans l'historique : il fausserait le plus haut de 48 h."""
        for a, p in prix.items():
            serie = self.series.setdefault(a, Serie())
            if departages and a in departages:
                serie.ajouter(t, departages[a])
            elif self._deux_sources(a, p, prix_okx or {}, de_secours):
                serie.ajouter(t, p)

    @staticmethod
    def _deux_sources(a, v, prix_okx, de_secours):
        o = prix_okx.get(a)
        return a in de_secours or not o or abs(v / o - 1) * 100 <= ECART_CONFIRMATION

    # --- règles ------------------------------------------------------------------------------------------

    def _volatilite(self, t, a, v):
        for duree, seuils in ((3600, SEUIL_1H), (900, SEUIL_15M)):
            if a not in seuils:
                continue
            avant = self.series[a].il_y_a(t, duree)
            if avant and abs(v / avant - 1) * 100 >= seuils[a]:
                var = (v / avant - 1) * 100
                sens = "hausse" if var > 0 else "baisse"
                return Alerte("volatilite", a, v,
                              f"{a} {fr(var, signe=True)} % en {duree // 60} min ({fmt(avant)} -> {fmt(v)} $)", sens)
        return None

    def _extremes_48h(self, a, v):
        """Niveaux de 48 h franchis (et réarmement). Rend [(genre, niveau, ecart_pct, reference)] du plus grave."""
        s, out = self.series[a], []
        for genre, file, signe in (("chute_48h", s.hauts, -1), ("hausse_48h", s.bas, 1)):
            if not file:
                continue
            ref = file[0][1]
            ecart = (v / ref - 1) * 100 * signe        # positif quand le prix s'éloigne de la référence
            atteints = []
            for q in NIVEAUX_48H[a]:
                cle = (genre, a, q)
                if ecart >= q and cle not in self.declenches:
                    atteints.append(q)
                elif ecart < q / 2 and cle in self.declenches:
                    self.declenches.discard(cle)
            if atteints:
                out.append((genre, max(atteints), ecart * signe, ref, atteints))
        return out

    def _suite(self, genre, a, niveau_ou_sens):
        """Phrase de contexte : ce qui a suivi les cas semblables depuis 2022 (contexte_alertes.json)."""
        c = self.contexte.get(genre, {}).get(a, {}).get(str(niveau_ou_sens))
        if not c or c.get("cas", 0) < 15:
            return ""
        return (f" Depuis 2022, {c['cas']} cas semblables : 24 h après, prix plus haut dans "
                f"{c['plus_haut_24h_pct']} % des cas, mais encore 5 % de baisse en route dans "
                f"{c['encore_5pct_plus_bas_24h_pct']} % des cas.")

    # --- examen d'une minute -----------------------------------------------------------------------------

    def examiner(self, t, prix, prix_okx=None, de_secours=(), departages=None):
        """`departages` : {actif: prix du milieu de trois sources}, quand les deux premières se contredisent."""
        prix_okx, departages = prix_okx or {}, departages or {}
        self.charger(t, prix, prix_okx, de_secours, departages)
        candidates, vus = [], set()

        def confirme(cle):
            vus.add(cle)
            return cle in self.vus

        def deux_sources(a, v):
            return a in departages or self._deux_sources(a, v, prix_okx, de_secours)

        for a, lu in prix.items():
            v = departages.get(a, lu)
            if a in STABLES:
                ecart = (v - 1) * 100
                if abs(ecart) >= ECART_STABLE and confirme(("decrochage", a)) \
                        and t - self.derniere.get(("decrochage", a), 0) >= PAUSE_ALERTE_S:
                    self.derniere[("decrochage", a)] = t
                    candidates.append(Alerte("decrochage", a, v, f"{a} à {v:.4f} $ ({fr(ecart, 2, True)} % du dollar)",
                                             "decrochage"))
                continue
            al = self._volatilite(t, a, v)
            if al and confirme(("volatilite", a)) and t - self.derniere.get(("volatilite", a), 0) >= PAUSE_ALERTE_S \
                    and deux_sources(a, v):
                self.derniere[("volatilite", a)] = t
                al.texte += "." + self._suite("volatilite", a, al.sens)
                candidates.append(al)
            if a in NIVEAUX_48H:
                for genre, niveau, ecart, ref, atteints in self._extremes_48h(a, v):
                    if not confirme((genre, a)) or not deux_sources(a, v):
                        continue
                    self.declenches.update((genre, a, q) for q in atteints)
                    baisse = genre == "chute_48h"
                    texte = (f"{a} a perdu {fr(abs(ecart))} % depuis son plus haut de 48 h" if baisse else
                             f"{a} a gagné {fr(ecart)} % depuis son plus bas de 48 h")
                    candidates.append(Alerte(
                        genre, a, v, texte + f" ({fmt(ref)} -> {fmt(v)} $)."
                        + (self._suite(genre, a, niveau) if baisse else ""),
                        "baisse" if baisse else "hausse", telephone=baisse,
                        urgence=baisse and niveau > NIVEAUX_48H[a][0], niveau=niveau))
            if a in prix_okx and a not in de_secours and prix_okx[a]:
                ecart = (lu / prix_okx[a] - 1) * 100
                if abs(ecart) >= ECART_SOURCES and confirme(("ecart_sources", a)) \
                        and t - self.derniere.get(("ecart_sources", a), 0) >= PAUSE_ECART_S:
                    self.derniere[("ecart_sources", a)] = t
                    candidates.append(Alerte("ecart_sources", a, lu,
                                             f"{a} : Kraken {fmt(lu)} $ et OKX {fmt(prix_okx[a])} $ ({fr(ecart, signe=True)} %)",
                                             telephone=False))
        self.vus = vus

        # Une vague = une sonnerie : la première alerte sonne, les suivantes du même sens arrivent sans son
        for sens in ("baisse", "decrochage"):
            groupe = [c for c in candidates if c.telephone and c.sens == sens]
            appelle = [c for c in groupe if c.actif in STABLES or (c.actif in SONORES and not nuit(t))]
            if any(c.urgence for c in groupe) or (appelle and t - self.vague.get(sens, 0) >= VAGUE_S):
                self.vague[sens] = t
                for c in groupe:
                    c.sonore = True
        return candidates


def message(alertes):
    """Texte d'une seule notification pour toutes les alertes téléphone d'une même minute."""
    tel = [a for a in alertes if a.telephone]
    if not tel:
        return None, None
    tel.sort(key=lambda a: (not a.urgence, a.genre not in ("krach", "chute_48h")))
    if len(tel) > 1:      # plusieurs actifs : le contexte statistique n'est gardé que pour le premier
        lignes = [tel[0].texte] + [a.texte.split(" Depuis 2022")[0] for a in tel[1:]]
    else:
        lignes = [tel[0].texte]
    return "\n".join(lignes), ("high" if any(a.sonore for a in tel) else "low")
