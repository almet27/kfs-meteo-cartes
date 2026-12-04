# KFS expérimental – quatre cycles

Prévision synoptique multi-modèles sur une grille commune Atlantique Nord / Europe de 0,25°. Runs 00Z, 06Z, 12Z et 18Z ; +24 à +360 h par pas de 24 h. Toutes les valeurs viennent de champs natifs à validité identique : pas d'interpolation temporelle ni de mélange d'images.

00/12Z : IFS, AIFS, GFS et GraphCast NOAA/CIRA initialisé IFS jusqu'à +240 h. 06/18Z : AIFS et GFS du cycle courant jusqu'à +360 h ; IFS courant jusqu'à +90 h (J+1 à J+3 sur nos cartes), puis IFS du cycle principal précédent à échéance native +6 h (J+4 à J+14). À J+15, l'IFS précédent nécessiterait +366 h, non disponible ; il est exclu et les poids sont normalisés sur AIFS et GFS. GraphCast courant est intégré si disponible ; après huit heures depuis le run, les cycles intermédiaires peuvent être publiés sans GraphCast. Les cycles principaux conservent leur exigence GraphCast.

Les poids de la tendance KFS J+3/J+7/J+10/J+15 sont interpolés ; le complément synoptique est attribué au modèle le plus proche des sources historiques actives. Pour l'IFS âgé de six heures, un coefficient provisoire de 0,75 est appliqué avant normalisation. GraphCast reçoit provisoirement 20 % jusqu'à J+8, 15 % à J+9 et 10 % à J+10 si disponible. Ces choix doivent être évalués séparément par cycle ; aucun gain de fiabilité n'est encore démontré. Les modèles ne constituent pas des observations indépendantes.

La publication exige les trois champs complets des sources prévues à chaque échéance, avec contrôle du run natif et de la validité. En cas d'échec, la précédente publication reste disponible. Cartes Z500/MSLP et T850, grilles numériques NPZ, manifeste et échantillons de vérification ; les runs et poids effectifs par modèle sont enregistrés pour chaque échéance. Pas de précipitations, neige, vent ni probabilité KFS inventés à partir d'une carte synoptique. Les risques de la tendance existante restent inchangés.

Le workflow vérifie chaque heure ; les horaires de publication dépendent des sources et de GitHub Actions. Un run publié n'est jamais remplacé par un run antérieur.
