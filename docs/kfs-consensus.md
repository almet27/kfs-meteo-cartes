# KFS expérimental – quatre cycles

Prévision synoptique multi-modèles sur une grille commune Atlantique Nord / Europe de 0,25°. Runs 00Z, 06Z, 12Z et 18Z ; +24 à +360 h par pas de 24 h. Toutes les valeurs viennent de champs natifs à validité identique : pas d'interpolation temporelle ni de mélange d'images.

00/12Z : IFS, AIFS et GFS du cycle courant. 06/18Z : AIFS et GFS du cycle courant jusqu'à +360 h ; IFS courant jusqu'à +90 h (J+1 à J+3), puis IFS du cycle principal précédent à échéance native +6 h (J+4 à J+14). À J+15, l'IFS précédent nécessiterait +366 h, non disponible ; les poids sont normalisés sur AIFS et GFS. GraphCast est retiré du calcul KFS et reste consultable séparément.

Les poids de la tendance KFS J+3/J+7/J+10/J+15 sont interpolés ; le complément synoptique est attribué au modèle le plus proche des sources historiques actives. Pour l'IFS âgé de six heures, un coefficient provisoire de 0,75 est appliqué avant normalisation. Ces choix doivent être évalués séparément par cycle ; aucun gain de fiabilité n'est encore démontré. Les modèles ne constituent pas des observations indépendantes.

La publication exige les trois champs complets des sources prévues à chaque échéance, avec contrôle du run natif et de la validité. Les échéances validées sont publiées progressivement, par lots atomiques, sans attendre J+15. Les autres cartes conservent leur run et leur validité véritables. En cas d'échec, les cartes précédentes restent disponibles. Cartes Z500/MSLP et T850, grilles numériques NPZ, manifeste et échantillons de vérification ; les runs et poids effectifs par modèle sont enregistrés pour chaque échéance. Pas de précipitations, neige, vent ni probabilité KFS inventés à partir d'une carte synoptique. Les risques de la tendance existante restent inchangés.

Le workflow vérifie chaque heure ; les horaires de publication dépendent des sources et de GitHub Actions. Un run publié n'est jamais remplacé par un run antérieur.

## Réévaluation automatique des poids

Pour chaque échéance, KFS recherche jusqu'à six mois en arrière les trois derniers mois complets et appariés (8 dates, 32 heures de validité par indice). Le score est la moyenne des MAE des trois gradients de pression de la rubrique Fiabilité (blocage Atlantique, Scandinavie, flux zonal), puis un score inverse racine carrée de l'erreur est normalisé. Les poids sont composés de 50 % de la moyenne des trois mois, 30 % du dernier mois et 20 % de la convergence des trois champs du run actuel. Le coefficient de fraîcheur IFS s'applique ensuite. La même pondération s'applique aux trois champs : il ne s'agit pas encore de scores propres à T850 ou Z500. Les scores mensuels sont majoritairement issus des runs 00Z, pas d'une validation indépendante de tous les cycles.

En cas d'archives insuffisantes, les poids historiques restent en vigueur. Le manifeste enregistre les mois, les MAE, les composantes, les poids finaux et les éventuels poids réservés. Aucun score provisoire n'est utilisé. Aucun gain de précision n'est démontré avant validation hors échantillon.
