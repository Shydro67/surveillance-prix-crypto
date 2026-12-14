# Surveillance des prix crypto

Script sans IA qui tourne sur GitHub Actions, même ordinateur éteint.

- Toutes les minutes : prix de BTC, ETH, SOL, BNB, XRP, HYPE, JUP, JLP, USDC, USDT
  (sources publiques : Kraken, Jupiter, CoinGecko en secours).
- Alerte téléphone (ntfy) si un palier est touché ou si un prix bouge anormalement vite.
- Toutes les heures : prix notés dans `donnees/prix_horaires.csv` ; alertes dans `donnees/alertes.csv`.
- Archive à la minute (depuis le 14/12/2026) : `donnees/minutes/AAAA-MM-JJ.csv`, un fichier par jour UTC
  (environ 100 Ko par jour), enregistré avec le relevé horaire. Lu par `outils/prix.py` d'argent-autonome.

Les réglages sensibles (jeton ntfy, canal, paliers) sont dans les Secrets du dépôt, jamais dans le code.
