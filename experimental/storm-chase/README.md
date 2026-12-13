# KFS Storm Chase — laboratoire indépendant

Aucun déploiement sur KFS Live. Branche de test dans un dépôt public : le code n'est pas confidentiel. Les données météo sont exclusivement synthétiques. Ne pas utiliser pour la navigation, la conduite ou la sécurité.

## Test local
Depuis ce dossier, lancer `python3 -m http.server 8765` et ouvrir `http://localhost:8765/` sur le même appareil. Les capteurs nécessitent un contexte sécurisé (localhost ou HTTPS), un navigateur compatible et les permissions explicites. Le GPS et la boussole sont isolés du scénario, sans collecte ni stockage par l'application.

`node --test cell-tracker.test.mjs`

## Étapes avant toute diffusion
1. Identifier et valider les données radar HD numériques, leur géoréférencement, leur fraîcheur et leur couverture.
2. Segmenter les échos et évaluer le suivi sur plusieurs images historiques, y compris fusions/divisions et faux positifs.
3. Distinguer une première détection d'une initiation convective et évaluer les diagnostics d'environnement séparément.
4. Quantifier l'incertitude des trajectoires sur archives, suspendre toute projection en cas de données périmées.
5. Évaluer les informations routières et les options de repli sans recommander d'interception d'une cellule dangereuse. Aucun calcul opérationnel avant validation.
6. Tester sur iOS à l'arrêt, puis ouvrir un environnement de recette distinct protégé par authentification.
