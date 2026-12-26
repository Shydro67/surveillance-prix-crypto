"""Seconde source des ordres étalés d'Hyperliquid : la bourse elle-même, au cas où Hypurrscan s'arrête.

    python flux/officiel.py DUREE_SECONDES DOSSIER

`etales` (collecter.py) ne tient qu'à un site privé, Hypurrscan. Ici, tout vient de la bourse. Un ordre étalé passe un morceau toutes les
30 secondes, le premier 2 secondes après son départ (mesuré le 26/12/2026), et ces morceaux sont des échanges publics dont l'empreinte vaut
zéro. Deux morceaux à ce rythme qu'aucun ordre connu de ce compte n'explique annoncent donc un ordre neuf : une seule question à la bourse
(`twapHistory`) donne sa taille, sa durée, son départ, et ce que ce compte a fait de ses anciens ordres. Un morceau isolé, lui, vient d'un
ordre à déclenchement ou d'une position liquidée (deux sur trois le 26/12/2026) : il ne coûte rien.

Une ligne JSON par minute, dans DOSSIER/AAAA-MM-JJ/HH.officiel.jsonl.gz (heure UTC), aux formats de collecter.py :

| g | Contenu |
| --- | --- |
| etales | `x` : ordres qui viennent de partir ; `fin` : ordres vus arrêtés avant leur fin prévue |
| parole | `x` : pour chacun, part de ses anciennes annonces que le même compte a exécutée, et leur nombre |
| officiel | battement : `morceaux` reçus, `expliques` par un ordre connu, `questions` posées et leur `poids`, `attente` en file, `coupures` d'écoute, `fautes` |

Deux différences avec `etales` d'Hypurrscan : le numéro est celui de la bourse (« hl » puis twapId), et un ordre qui attend un prix pour partir
n'apparaît qu'à son départ. Pour rapprocher les deux sources : même contrat, même sens, même taille, même durée, départ à 5 secondes près.
Aucune adresse n'est enregistrée ni gardée sur disque. Seule dépendance : websockets.
"""
import collections
import json
import math
import queue
import signal
import sys
import threading
import time
import traceback

import collecter

ECOUTE = "wss://api.hyperliquid.xyz/ws"
VOLUME_MIN = 200_000        # $ par jour : en dessous, le contrat n'est pas écouté
POIDS_MINUTE = 400          # la bourse accorde 1 200 par minute et par adresse, collecter.py en prend jusqu'à 800
POIDS_QUESTION = 120        # au plus : 20, et 1 de plus par tranche de 20 lignes, 2 000 lignes au plus
PHASE = (500, 9_000)        # ms entre l'heure ronde d'un ordre (départ + 30 s x n) et son morceau
NEUF = 900                  # secondes : un ordre plus ancien a été noté au tour précédent


def table(metas, comptant, volume_min=VOLUME_MIN):
    """Contrats à écouter : nom d'écoute -> (nom dans les relevés, $ échangés par minute, prix).
    `metas` : [(rang de la place, réponse metaAndAssetCtxs)], la place 0 étant Hyperliquid ; `comptant` : réponse spotMetaAndAssetCtxs."""
    t = {}
    for rang, (meta, etats) in metas:
        for i, (u, e) in enumerate(zip(meta["universe"], etats)):
            v = float(e.get("dayNtlVlm") or 0)
            if v >= volume_min and not u.get("isDelisted"):
                t[u["name"]] = (f"#{100_000 + 10_000 * rang + i}" if rang else u["name"], v / 1440, float(e.get("markPx") or 0))
    etats = {e["coin"]: e for e in comptant[1]}
    for u in comptant[0]["universe"]:
        e = etats.get(u["name"], {})
        v = float(e.get("dayNtlVlm") or 0)
        if v >= volume_min:
            t[u["name"]] = (f"@{u['index']}", v / 1440, float(e.get("markPx") or 0))
    return t


class Ordre:
    """Un ordre étalé en cours. Heures en millisecondes."""

    def __init__(self, compte, e, volume, prix, maintenant):
        self.couple, self.depart, self.fin = (compte, e["coin"], e["side"]), e["timestamp"], e["timestamp"] + 60_000 * e["minutes"]
        morceau = float(e["sz"]) * prix / (2 * e["minutes"])                        # dollars
        self.importance = morceau / volume
        self.pas = 30_000 * (max(1, math.ceil(11 / morceau)) if morceau else 1)     # sous 10 $, la bourse regroupe les morceaux
        self.dernier, self.repere = 0, maintenant    # dernier morceau reconnu ; début du silence en cours

    def attend(self, ms):
        """Écart à l'heure prévue d'un morceau reçu à `ms`, ou None s'il ne peut pas venir de cet ordre."""
        phase = (ms - self.depart) % 30_000
        return abs(phase - 2_000) if PHASE[0] <= phase <= PHASE[1] and ms - self.dernier > 15_000 and ms > self.depart else None


def au_rythme(ecart):
    """Vrai si `ecart` ms séparent deux morceaux d'un même ordre étalé : 30, 60... 150 secondes, à 4 près."""
    return 26_000 <= ecart <= 154_000 and abs((ecart + 15_000) % 30_000 - 15_000) <= 4_000


class Suivi:
    """Reconnaît les ordres derrière les morceaux. Aucun accès réseau : reçoit les morceaux et les réponses, dit quel compte interroger."""

    def __init__(self, contrats, debut):
        self.contrats, self.debut = contrats, debut * 1000
        self.ordres = {}             # numéro -> Ordre en cours
        self.vus = {}                # numéro déjà rangé -> fin prévue
        self.file = {}               # compte à interroger -> importance de la question
        self.inconnus = {}           # couple (compte, contrat, sens) -> heures de ses morceaux qu'aucun ordre n'explique
        self.dernier = {}            # couple (compte, contrat, sens) -> heure de son dernier morceau
        self.silence = {}            # couple dont les morceaux ne viennent d'aucun ordre étalé -> (heure où redemander, échecs)
        self.prix = {c: p for c, (_, _, p) in contrats.items()}
        self._vider()

    def semer(self, ordres, noms, maintenant):
        """Ordres déjà en cours d'après Hypurrscan, s'il répond au départ : autant de questions en moins. Leur vrai numéro viendra de la bourse.
        Ceux de moins de 15 minutes sont laissés de côté : le tour précédent n'a peut-être pas eu le temps de les noter."""
        contrats = {c[0]: contrat for contrat, c in self.contrats.items()}
        for n, l in enumerate(ordres):
            w = l["action"]["twap"]
            contrat = contrats.get(collecter.nom_contrat(w["a"], noms))
            if contrat and not l.get("ended") and not (l["action"].get("details") or {}).get("t") and l["time"] < 1000 * (maintenant - NEUF):
                e = {"coin": contrat, "side": "B" if w["b"] else "A", "sz": w["s"], "minutes": w["m"], "timestamp": l["time"]}
                self.ordres[("semé", n)] = Ordre(l["user"].lower(), e, self.contrats[contrat][1], self.prix[contrat], maintenant * 1000)

    def _vider(self):
        self.neufs, self.finis, self.paroles, self.n = [], [], [], collections.Counter()

    def morceau(self, compte, contrat, sens, ms, prix, taille):
        couple = (compte.lower(), contrat, sens)
        if ms <= self.dernier.get(couple, 0):       # même morceau servi par plusieurs vendeurs, ou relu après une coupure
            return
        self.dernier[couple], self.prix[contrat] = ms, prix
        self.n["morceaux"] += 1
        candidats = [(ecart, i) for i, o in self.ordres.items() if o.couple == couple for ecart in [o.attend(ms)] if ecart is not None]
        if candidats:
            o = self.ordres[min(candidats)[1]]
            o.dernier = o.repere = ms
            self.n["expliques"] += 1
        elif ms > self.silence.get(couple, (0, 0))[0]:
            avant = [h for h in self.inconnus.get(couple, ()) if h > ms - 154_000]
            self.inconnus[couple] = avant + [ms]
            if any(au_rythme(ms - h) for h in avant):
                self._demander(couple[0], prix * taille / self.contrats[contrat][1])

    def _demander(self, compte, importance):
        self.file[compte] = max(self.file.get(compte, 0), importance)

    def muets(self, maintenant):
        """Oublie les ordres finis à l'heure ; fait vérifier ceux dont les morceaux ne viennent plus."""
        ms = maintenant * 1000
        for i, o in list(self.ordres.items()):
            if ms > o.fin + 60_000:
                del self.ordres[i]
            elif ms - o.repere > 2.5 * o.pas and ms < o.fin - 40_000:
                o.repere = ms + 300_000             # s'il tourne encore (marché trop vide), prochaine vérification dans six minutes
                self._demander(o.couple[0], o.importance)

    def suivant(self):
        """(compte, importance) à interroger maintenant : le plus gros morceau, rapporté à ce qui s'échange sur le contrat."""
        compte = max(self.file, key=self.file.get)
        return compte, self.file.pop(compte)

    def reponse(self, compte, historique, maintenant, prix):
        """Range la réponse `twapHistory` d'un compte. `prix` : prix du moment, pour les ordres dont rien n'a été exécuté."""
        ms, partis, finis = maintenant * 1000, {}, {}
        for l in historique:
            statut = l["status"]["status"]
            if "twapId" not in l:                   # avant octobre 2025, la bourse ne numérotait pas ses ordres
                continue
            if statut == "activated":
                partis[l["twapId"]] = l["state"]
            elif statut != "waitingForTrigger":     # finished, terminated, error
                finis[l["twapId"]] = (1000 * l["time"], l["state"])
        semes = {i: o for i, o in self.ordres.items() if type(i) is tuple and o.couple[0] == compte}
        for i, o in semes.items():
            del self.ordres[i]
        for i, e in partis.items():
            if i in self.vus or e["coin"] not in self.contrats:
                continue
            nom, volume, _ = self.contrats[e["coin"]]
            o = Ordre(compte, e, volume, self.prix[e["coin"]], ms)
            if o.fin < ms - 86_400_000:
                continue
            self.vus[i] = o.fin
            if o.depart > self.debut - 1000 * NEUF and (i not in finis or float(finis[i][1]["executedSz"])):    # refusé d'emblée : jamais parti
                self.neufs.append([o.depart, nom, 1 if e["side"] == "B" else -1, float(e["sz"]), e["minutes"], int(e["reduceOnly"]), f"hl{i}"])
                self.paroles.append([f"hl{i}", *collecter.part_tenue(historique, prix)])
                if i in finis and finis[i][0] < o.fin - 40_000:
                    self.finis.append(f"hl{i}")
            elif i in finis and finis[i][0] < o.fin - 40_000 and any(o.couple == x.couple and abs(o.depart - x.depart) < 5_000 for x in semes.values()):
                self.finis.append(f"hl{i}")         # annoncé au tour précédent, arrêté depuis
            if i not in finis and o.fin > ms:
                if o.attend(self.dernier.get(o.couple, 0)) is not None:
                    o.dernier = self.dernier[o.couple]
                self.ordres[i] = o
        for i in [i for i, o in self.ordres.items() if o.couple[0] == compte and i in finis]:
            if finis[i][0] < self.ordres.pop(i).fin - 40_000:
                self.finis.append(f"hl{i}")
        for couple, vu in self.dernier.items():     # un morceau qu'aucun ordre n'explique : ordre à déclenchement ou position liquidée
            if couple[0] == compte and vu > ms - 90_000:
                if any((e["coin"], e["side"]) == couple[1:] and PHASE[0] <= (vu - e["timestamp"]) % 30_000 <= PHASE[1] for e in partis.values()):
                    self.silence.pop(couple, None)
                else:
                    echecs = self.silence.get(couple, (0, 0))[1] + 1
                    self.silence[couple] = (ms + (20_000 if echecs == 1 else 600_000), echecs)

    def illisible(self, compte, maintenant):
        """La réponse sur ce compte n'a pas pu être rangée : la redemander tout de suite donnerait la même faute, et bloquerait la file."""
        self.n["fautes"] += 1
        for couple in self.dernier:
            if couple[0] == compte:
                self.silence[couple] = (maintenant * 1000 + 600_000, 2)

    def coupure(self, maintenant):
        """L'écoute a été coupée : le silence des ordres connus ne veut rien dire."""
        self.n["coupures"] += 1
        for o in self.ordres.values():
            o.repere = max(o.repere, maintenant * 1000)

    def lignes(self, maintenant):
        """Ce qui est à écrire depuis le dernier appel."""
        for d in (self.vus, self.dernier):
            for k in [k for k, v in d.items() if v < maintenant * 1000 - 86_400_000]:
                del d[k]
        self.inconnus = {c: h for c, h in self.inconnus.items() if h[-1] > maintenant * 1000 - 154_000}
        r = [{"g": "etales", "x": sorted(self.neufs), "fin": self.finis}] if self.neufs or self.finis else []
        r += [{"g": "parole", "x": self.paroles}] if self.paroles else []
        r += [{"g": "officiel", **{c: self.n[c] for c in ("morceaux", "expliques", "questions", "poids", "coupures", "fautes")}, "attente": len(self.file)}]
        self._vider()
        return [dict(t=round(maintenant, 1), **l) for l in r]


def ecouter(noms, morceaux, arret):
    """Met dans la file `morceaux` chaque échange à empreinte nulle ; None après une coupure. Se reconnecte seul."""
    from websockets.sync.client import connect
    while not arret.is_set():
        try:
            with connect(ECOUTE, max_size=2 ** 24, open_timeout=20) as w:
                for nom in noms:
                    w.send(json.dumps({"method": "subscribe", "subscription": {"type": "trades", "coin": nom}}))
                while not arret.is_set():
                    try:
                        m = json.loads(w.recv(timeout=40))
                    except TimeoutError:
                        w.send('{"method":"ping"}')
                        m = json.loads(w.recv(timeout=20))
                    for x in m["data"] if m.get("channel") == "trades" else ():
                        if not int(x["hash"], 16) and x["time"] > 1000 * time.time() - 60_000:      # à l'abonnement, la bourse renvoie de vieux échanges
                            morceaux.put((x["users"][0 if x["side"] == "B" else 1], x["coin"], x["side"], x["time"], float(x["px"]), float(x["sz"])))
        except Exception as e:
            print("écoute coupée :", type(e).__name__, str(e)[:100], flush=True)
            morceaux.put(None)
            arret.wait(3)


def marches():
    """(table des contrats de toutes les places et du comptant, noms des contrats d'Hyperliquid dans l'ordre de leurs numéros)."""
    lire = lambda corps: collecter.lire(collecter.HL, corps)
    places = [p and p["name"] for p in lire({"type": "perpDexs"})]
    metas = [lire({"type": "metaAndAssetCtxs", **({"dex": nom} if nom else {})}) for nom in places]
    return table(list(enumerate(metas)), lire({"type": "spotMetaAndAssetCtxs"})), [u["name"] for u in metas[0][0]["universe"]]


def question(suivi, prix, lire=collecter.lire):
    """Pose à la bourse la question la plus importante et range la réponse. `prix` : prix du moment, demandés s'il est vide. Rend le poids de
    la question ; si la bourse ne répond pas, le compte repassera après les autres."""
    compte, importance = suivi.suivant()
    try:
        if not prix:
            prix.update(lire(collecter.HL, {"type": "allMids"}))
        historique = lire(collecter.HL, {"type": "twapHistory", "user": compte})
    except Exception:
        suivi.file.setdefault(compte, importance / 4)
        raise
    poids = 20 + len(historique) // 20
    suivi.n.update(questions=1, poids=poids)
    try:
        suivi.reponse(compte, historique, time.time(), prix)
    except Exception as e:
        suivi.illisible(compte, time.time())
        print("réponse illisible :", type(e).__name__, "ligne", traceback.extract_tb(e.__traceback__)[-1].lineno, flush=True)     # sans adresse
    return poids


def main(duree, dossier):
    fin, arret, morceaux, tampon = time.time() + duree, threading.Event(), queue.Queue(), []
    signal.signal(signal.SIGTERM, lambda *_: arret.set())
    contrats, noms = marches()
    suivi, poids, prix = Suivi(contrats, time.time()), collections.deque(), {}
    try:
        suivi.semer(collecter.lire(collecter.ETALES, delai=25), noms, time.time())
    except Exception as e:
        print("Hypurrscan muet au départ, tout sera demandé à la bourse :", type(e).__name__, flush=True)
    threading.Thread(target=ecouter, args=(list(contrats), morceaux, arret), daemon=True).start()
    ecrit, minute, attendre = time.time(), int(time.time() // 60), 0
    while time.time() < fin and not arret.is_set():
        while not morceaux.empty():
            m = morceaux.get()
            suivi.morceau(*m) if m else suivi.coupure(time.time())
        maintenant = time.time()
        while poids and poids[0][0] < maintenant - 60:
            poids.popleft()
        if maintenant > attendre and sum(p for _, p in poids) <= POIDS_MINUTE - POIDS_QUESTION and suivi.file:
            try:
                poids.append((maintenant, question(suivi, prix)))
            except Exception as e:
                attendre = time.time() + (15 if getattr(e, "code", 0) == 429 else 3)
        if int(maintenant // 60) != minute:
            minute = int(maintenant // 60)
            suivi.muets(maintenant)
            tampon += suivi.lignes(maintenant)
            if minute % 10 == 0:
                prix.clear()
            if maintenant - ecrit > 290:
                collecter.ecrire(dossier, tampon, ".officiel.jsonl.gz")
                tampon, ecrit = [], maintenant
        arret.wait(0.2)
    arret.set()
    collecter.ecrire(dossier, tampon + suivi.lignes(time.time()), ".officiel.jsonl.gz")


if __name__ == "__main__":
    main(float(sys.argv[1]), sys.argv[2])
