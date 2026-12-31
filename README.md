# Agent Trading IA (simulation, dans le cloud)

Les agents (Veille, Analyste, Risque, Exécution, Rapporteur) tournent **seuls sur GitHub** pendant les heures de Wall Street,
environ toutes les 20 minutes. Argent **fictif**, prix réels. Aucun ordre réel n'est jamais passé.

## 📱 Suivre
- **Tableau de bord** : https://la246789-bit.github.io/agent-trading-ia/ (protégé par mot de passe ; toutes les données sont chiffrées).
- **Notifications** : application gratuite **ntfy** sur le téléphone ou l'iPad, abonnée au sujet privé indiqué par Claude.

## ▶️ Commander
Onglet **Actions** → **Agent trading** → **Run workflow**, puis choisir :
- `auto` : un passage normal ; `cycle` : analyse tout de suite ; `rapport` : compte rendu maintenant ;
- `tout_vendre` : tout vendre ; `reprendre` : lever un arrêt de sécurité.

## ⚙️ Réglages
Fichier `config.json` (bouton crayon pour modifier). Les clés secrètes sont dans **Settings → Secrets and variables → Actions** :
`ANTHROPIC_API_KEY`, `FINNHUB_KEY`, `NTFY_TOPIC`. Elles ne sont jamais écrites dans les fichiers.

## Stratégie (testée sur 2014-2026)
- 50 % du capital sur le **S&P 500** (socle gardé), 50 % tradé par l'IA sur l'actualité, en 3 parts égales.
- Pas de nouvel achat quand le S&P 500 est sous sa moyenne 200 jours (filtre de marché).
- Stop large (6 ATR), revente automatique après 60 séances, l'IA ne vend que sur une mauvaise nouvelle précise.
- Résultats du test (prix réels, frais compris, hors actualités) : 2023-2026 +12,5 %/an contre +18,6 % pour le S&P 500 seul,
  pire baisse −27 %. Un test passé ne garantit rien.

## Coûts
GitHub : gratuit (environ 1 200 des 2 000 minutes offertes par mois ; sans carte bancaire, rien ne peut être facturé).
IA : crédits API Anthropic, plafonnés à 4 $ par jour dans `config.json`.
