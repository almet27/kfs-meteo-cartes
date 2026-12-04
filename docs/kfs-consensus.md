# KFS Consensus expérimental

Prévision synoptique multi-modèles sur une grille commune Atlantique Nord / Europe de 0,25°. Runs 00Z et 12Z, +24 à +360 h par pas de 24 h. Toutes les valeurs viennent des champs natifs à validité identique : pas d'interpolation temporelle ni de mélange d'images.

Sources : IFS, AIFS, GFS à toutes les échéances ; GraphCast NOAA/CIRA initialisé IFS jusqu'à +240 h seulement. Les poids de la tendance KFS J+3/J+7/J+10/J+15 sont interpolés entre ces jalons ; le complément de dix points à longue échéance est attribué au modèle le plus proche du consensus synoptique des trois sources historiques. GraphCast reçoit provisoirement 20 % du poids jusqu'à J+8, 15 % à J+9 et 10 % à J+10 (les autres poids sont réduits proportionnellement), zéro ensuite. À confirmer par vérification rétrospective, sans prétendre à un gain démontré. Les modèles ne constituent pas des observations indépendantes.

La publication exige les trois champs complets de toutes les sources prévues et un cycle strictement commun. En cas d'échec, la précédente publication reste disponible. Cartes Z500/MSLP et T850, grilles numériques NPZ, manifeste et échantillons de vérification. Pas de précipitations, neige, vent ni probabilité KFS inventés à partir d'une carte synoptique. Les risques de la tendance existante restent inchangés.

Le workflow vérifie chaque heure des fenêtres matin/soir UTC ; les horaires de publication dépendent des sources et de GitHub Actions. Un run publié n'est jamais remplacé par un run antérieur.
