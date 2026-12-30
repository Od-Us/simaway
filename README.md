<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/homeon/brand/dark_logo@2x.png">
    <img src="custom_components/homeon/brand/logo@2x.png" alt="HomeOn" height="128">
  </picture>
</p>

# HomeOn – Simulateur de présence pour Home Assistant

Intégration personnalisée qui fait « vivre » la maison quand elle est vide :
lumières, volets et prises sont pilotés **pièce par pièce**, selon des
habitudes réalistes (réveil, dîner, soirée, coucher), avec des **horaires qui
varient chaque jour** et des **volets qui suivent le lever / coucher du soleil**.

- ✅ Choix des appareils inclus (lumières, volets, prises, **éclairage du jardin**) depuis l'interface
- ✅ **Activité en journée** concentrée sur les appareils sonores / audiovisuels (prise de TV ou de radio, enceintes, lecteurs multimédias)
- ✅ **Plage de fonctionnement facultative par appareil** : jour uniquement, nuit uniquement ou créneau personnalisé
- ✅ Coordination par pièce (zones Home Assistant) : on ne voit jamais toute la maison s'allumer d'un coup
- ✅ Déclenchement manuel, **programmé à l'avance** (date/heure ou délai) ou **automatique au départ** de tous
- ✅ **Mode test accéléré** pour voir l'effet obtenu (et mode « à blanc » sans piloter les appareils)
- ✅ Volets parfois **à mi-hauteur** l'après-midi, **fermés en cas de vigilance météo** orange ou rouge
- ✅ **Confidentialité** : planning absent de l'historique, mode discret, tirage renouvelé à chaque départ
- ✅ Compatible avec les **commandes à bascule** (même signal pour marche et arrêt) : jamais d'arrêt envoyé à un appareil que la simulation n'a pas allumé
- ✅ Aperçu du planning sur 48 h, reprise après redémarrage, remise en état à l'arrêt
- ✅ **Sauvegarde automatique de la configuration**, restaurable après une réinstallation

## Installation

**HACS** : *HACS → Intégrations → ⋮ → Dépôts personnalisés*, ajoutez l'URL de ce
dépôt (catégorie *Intégration*), installez **HomeOn**, puis redémarrez Home Assistant.

**Manuelle** : copiez `custom_components/homeon` dans le dossier
`config/custom_components/` de Home Assistant, puis redémarrez.

Ensuite : *Paramètres → Appareils et services → Ajouter une intégration → HomeOn*.

> Prérequis : vos appareils doivent déjà être pilotables dans Home Assistant, et
> idéalement **affectés à une pièce** (zone). Les appareils sans pièce sont
> traités comme faisant partie du séjour.

### Migration depuis « SimAway » (nom technique `simaway`)

L'intégration s'appelait auparavant **SimAway** (dossier `custom_components/simaway`). Le nom
technique est désormais `homeon` : c'est une nouvelle intégration pour Home Assistant, mais votre
configuration est reprise.

1. Arrêtez une éventuelle simulation en cours.
2. Installez HomeOn (dossier `custom_components/homeon`) et **supprimez le dossier
   `custom_components/simaway`** (dans HACS : supprimez l'ancien dépôt/intégration), puis
   redémarrez Home Assistant. Ne supprimez pas encore l'intégration dans *Appareils et services*.
3. *Ajouter une intégration → HomeOn* : l'assistant propose **« Restaurer la configuration
   sauvegardée »**. Il reprend la configuration de l'ancienne intégration, supprime son entrée et
   ses entités, puis crée celles de HomeOn **avec les mêmes noms d'entités**.
   À défaut d'ancienne entrée, le fichier `homeon_sauvegarde.json` est utilisé.
4. Mettez à jour vos automatisations, scripts et tableaux de bord :

| Avant | Après |
|---|---|
| `simaway.start`, `simaway.stop`, `simaway.test`, `simaway.preview`, `simaway.backup`, `simaway.restore` | `homeon.start`, `homeon.stop`, `homeon.test`, `homeon.preview`, `homeon.backup`, `homeon.restore` |
| carte `type: custom:simaway-card` | `type: custom:homeon-card` |
| événements `simaway_action`, `simaway_state_changed` | `homeon_action`, `homeon_state_changed` |

Les entités (`switch.simulateur_de_presence_…`, `sensor.simulateur_de_presence_…`) gardent leurs noms.

## Configuration (assistant modifiable via « Configurer »)

| Étape | Contenu |
|---|---|
| **Appareils** | Lumières, volets, prises / interrupteurs (`switch`, `input_boolean`, `fan`), **appareils d'activité en journée** (prises de TV / radio, `media_player` : enceintes, TV connectées…) et **éclairage extérieur / jardin** (lumières ou prises) à inclure. |
| **Pièces** | Rôle de chaque pièce détectée, deviné à partir de son nom (*Salon, Cuisine, Chambre, Salle de bain, Jardin, Terrasse…*) et modifiable : séjour, cuisine, chambre, salle de bain, autre, **extérieur / jardin**. |
| **Plages de fonctionnement** | Facultatif, pour chaque appareil : *sans contrainte*, *jour uniquement* (lever → coucher du soleil), *nuit uniquement* (coucher → lever) ou *créneau personnalisé*. |
| **Créneaux personnalisés** | Uniquement si un appareil utilise un créneau personnalisé : début et fin (le créneau peut passer minuit, ex. 22:00 → 06:00). |
| **Activité en journée** | Uniquement si des appareils de journée sont choisis : niveau d'activité (aucune, faible, moyenne, élevée) et, pour les `media_player`, média à lire (ex. URL d'un flux radio), type et volume. |
| **Créneaux d'activité en journée** | Si l'activité en journée est active : pour chacun des 4 créneaux (matinée, déjeuner, après-midi, fin d'après-midi), début au plus tôt, début au plus tard et durée maximale (0 = créneau désactivé). |
| **Habitudes** | Réveil (semaine / week-end), dîner, coucher (semaine / vendredi-samedi), variabilité ± minutes, décalages des volets par rapport au soleil, heure d'extinction de l'éclairage extérieur, éclairage extérieur au départ du matin. Si des volets sont choisis : mi-hauteur (activée ou non, position) et **vigilance météo** (entité, niveau à partir duquel fermer). |
| **Déclenchement & test** | Démarrage auto quand tout le monde est parti (entité de présence, `zone.home` par défaut) + délai, arrêt auto au retour, remise en état à l'arrêt, **mode discret**, réglages par défaut du mode test. |

## Comment la simulation est construite

Chaque jour, HomeOn simule le **parcours d'occupants** dans la maison :

| Moment | Pièces occupées |
|---|---|
| Réveil | Chambre(s) → salle de bain → cuisine (petit-déjeuner) → parfois séjour |
| Matin | Ouverture des volets **après le lever du soleil**, pièce par pièce (chambres en dernier) |
| Après-midi | Parfois, volets d'une ou deux pièces **à mi-hauteur** (chambres d'abord), rouverts en fin d'après-midi : souvent les jours longs d'été, rarement le reste de l'année |
| Journée | **1 à 4 plages d'activité** (matinée, déjeuner, après-midi, fin d'après-midi) sur les appareils de journée : voir ci-dessous |
| Retour | Séjour, 1 à 2 h avant le dîner |
| Dîner | Cuisine (préparation puis repas) |
| Soirée | Séjour + 1 à 3 courts passages (salle de bain, bureau…) |
| Crépuscule | Fermeture des volets **après le coucher du soleil**, pièce par pièce ; **éclairage du jardin** à la tombée de la nuit (ou au retour si plus tard) |
| Fin de soirée | Extinction du jardin vers l'heure choisie (22:30 par défaut, ± variabilité), parfois une courte **sortie au jardin** (poubelles, chien…) |
| Coucher | Salle de bain → chambre(s), extinction du séjour, parfois un passage nocturne |

L'éclairage extérieur s'allume aussi brièvement **au départ du matin s'il fait encore nuit**
(en hiver ; option désactivable). Toute lumière ou prise d'une zone au rôle
*extérieur / jardin* est traitée comme éclairage extérieur.

Règles de réalisme :

- tous les horaires de référence reçoivent un **aléa** (± *variabilité*), différent chaque jour ;
- les **lumières ne s'allument que s'il fait sombre** (en été, la soirée au salon commence sans lumière) ;
- dans une pièce à plusieurs lumières, seule une partie est allumée, avec quelques secondes d'écart ;
- les **prises** suivent l'occupation de leur pièce (ex. TV du salon pendant la soirée) ;
- le week-end, réveil et coucher sont décalés ;
- si la simulation démarre en pleine soirée, la maison est **remise dans l'état attendu** à cet instant (rattrapage étalé sur quelques minutes).

### Activité en journée

Une maison vide en journée se repère à son silence : la simulation anime donc la
journée **uniquement avec les appareils d'activité** (TV, radio, enceintes), ce qui
reste discret et crédible (pas de lumières en plein jour).

- Selon le niveau choisi, 1-2 (faible), 2-3 (moyenne) ou 3-4 (élevée) plages par jour,
  **une de plus le week-end**, réparties entre la matinée, le déjeuner, l'après-midi et la
  fin d'après-midi, avec des horaires et des durées tirés au sort chaque jour.
- **Les créneaux sont réglables** dans l'assistant (étape *Créneaux d'activité en journée*) :
  pour chacun, la fenêtre dans laquelle il peut commencer et sa durée maximale (la durée
  réelle est tirée entre le tiers de ce maximum, 15 min au moins, et ce maximum). Ces
  réglages restent dans votre Home Assistant ; le code ne contient que des valeurs par défaut.
- **Un seul appareil à la fois**, en changeant d'appareil d'une plage à l'autre
  (la radio de la cuisine le midi, la TV du salon l'après-midi…).
- S'il fait déjà sombre (fin d'après-midi en hiver), **une lumière de la même pièce** s'allume aussi.
- Ces appareils participent aussi aux moments de vie de leur pièce : radio au petit-déjeuner,
  TV en soirée (souvent, pas systématiquement, jamais pour un simple passage).
- **Prise connectée** (TV, poste de radio) : simplement allumée puis éteinte.
- **Lecteur multimédia** (`media_player` : enceinte connectée, Sonos, Chromecast, TV…) :
  allumage, réglage du volume, puis lecture du média configuré (par ex. l'URL d'un flux
  de radio) ; à l'arrêt, lecture stoppée puis extinction. Le volume d'origine est restauré
  à la fin d'un test. Les commandes sont adaptées à ce que chaque appareil sait faire.

> Les enceintes **Bluetooth** doivent être pilotables depuis Home Assistant : soit
> branchées sur une prise connectée (à déclarer comme prise), soit exposées comme
> `media_player` (par ex. via un Raspberry Pi, une enceinte Wi-Fi ou un ampli connecté).

### Vigilance météo

Choisissez l'entité qui donne la vigilance de votre département, par exemple le capteur
*Weather alert* de l'intégration **Météo-France** (état et attributs *Vert / Jaune / Orange /
Rouge* par phénomène) ou un `binary_sensor` **Meteoalarm**. Le niveau le plus élevé trouvé
dans l'état et les attributs est retenu.

À partir du niveau choisi (**orange** par défaut, ou **rouge** ; tout niveau supérieur compte aussi) :

- tous les volets sont **fermés complètement**, même en pleine journée ;
- ils **restent fermés** jusqu'à la fin de l'alerte : plus d'ouverture ni de mi-hauteur,
  y compris à la restauration de fin de simulation ;
- à la fin de l'alerte, ils reprennent la position prévue par le planning ;
- une notification signale le début et la fin de l'alerte ; la carte affiche un bandeau.

Si l'entité devient indisponible, la dernière situation connue est conservée.

> La mi-hauteur n'est utilisée que pour les volets qui savent se positionner ; les autres l'ignorent.

### Appareils marche/arrêt et commandes à bascule

Certains appareils sont pilotés par une commande **à bascule** : le même signal sert à allumer et
à éteindre (télécommande infrarouge ou radio, bouton unique…). Envoyer « éteindre » à un appareil
déjà éteint l'allumerait. HomeOn applique donc une règle stricte à tous les appareils marche/arrêt
(lumières, prises, éclairage extérieur, appareils de journée) :

- **au départ de la simulation (ou d'un test), ils sont supposés éteints**, quel que soit l'état
  affiché dans Home Assistant (souvent supposé, justement, pour ces commandes) ;
- une commande d'arrêt n'est envoyée **que si la simulation en cours a allumé l'appareil** ;
  une seconde commande de marche n'est jamais envoyée à un appareil déjà allumé par la simulation ;
- au démarrage en cours de journée, le rattrapage **n'envoie que des allumages** ;
- à l'arrêt (avec remise en état) ou à la fin d'un test, seuls les appareils **allumés par la
  simulation** sont éteints, une seule fois ; les autres ne reçoivent aucune commande ;
- la liste des appareils allumés est conservée en cas de redémarrage de Home Assistant.

Les volets ne sont pas concernés (ouverture et fermeture sont deux commandes distinctes) :
ils retrouvent leur position de départ à la remise en état.

### Plages de fonctionnement par appareil

Chaque appareil peut recevoir une contrainte horaire facultative, appliquée après la génération du planning :

| Contrainte | Effet |
|---|---|
| Sans contrainte | L'appareil suit la simulation. |
| Jour uniquement | Autorisé entre le lever et le coucher du soleil. |
| Nuit uniquement | Autorisé entre le coucher et le lever du soleil. |
| Créneau personnalisé | Autorisé dans le créneau choisi (peut passer minuit). |

- **Lumières et prises** : leurs périodes d'allumage sont rognées au créneau (une période de moins de 2 minutes est supprimée).
  Ex. une guirlande limitée à un créneau s'allume avec le jardin puis s'éteint à la fin du créneau.
- **Volets** : l'ouverture ou la fermeture est décalée à la limite autorisée la plus proche.
  Ex. un volet dont l'ouverture prévue tombe avant le début de son créneau s'ouvre au début du créneau.

Le planning est **déterministe pour une journée donnée** : l'aperçu correspond exactement à ce qui sera exécuté.

## Utilisation

### Entités créées

| Entité | Rôle |
|---|---|
| `switch` **Simulation de présence** | ON = simulation en cours *ou programmée*. ON démarre immédiatement, OFF arrête / annule. |
| `datetime` **Démarrage programmé** | Choisir une date/heure pour **anticiper** le démarrage (ex. la veille du départ). |
| `switch` **Mode test (accéléré)** | Rejoue le planning du jour en accéléré, puis éteint ce que le test a allumé et remet les volets en place. |
| `button` **Aperçu du planning** | Affiche les 48 prochaines heures dans une notification. |
| `sensor` **État** | `off` / `scheduled` / `active` / `test`, avec les 10 prochaines actions en attributs (et l'heure simulée pendant un test). |
| `sensor` **Prochaine action** | Horodatage de la prochaine action, avec sa description en attribut. |
| `sensor` **Prochaine action (détail)** | Description lisible, ex. `HH:MM · Allumer Lumière cuisine (Cuisine, dîner)`. |

> Le bouton *Aperçu du planning* crée une notification (🔔 en bas de la barre
> latérale). Pour voir l'aperçu directement à l'écran, utilisez la carte ci-dessous.

### Carte du tableau de bord

L'intégration installe automatiquement une carte **HomeOn – Simulateur de présence** :
*Modifier le tableau de bord → Ajouter une carte*, puis cherchez **HomeOn**
(après l'installation ou une mise à jour, rechargez la page du navigateur, voire videz son cache).

Elle permet de démarrer / arrêter, de programmer le départ, de lancer un test
(période, vitesse, à blanc), d'afficher la prochaine action en clair et
l'**aperçu du planning des 48 h directement dans la carte** (🌳 = éclairage extérieur, 📺 / 🔊 = activité).

```yaml
type: custom:homeon-card
title: Simulateur de présence   # facultatif
show_schedule: true             # facultatif
show_test: true                 # facultatif
show_preview: true              # facultatif
```

Une variante en cartes standard (sans carte personnalisée) est fournie dans
[`examples/dashboard_card.yaml`](examples/dashboard_card.yaml).

### Déclencher

- **Manuellement** : interrupteur *Simulation de présence*, ou action `homeon.start`.
- **En anticipant** : entité *Démarrage programmé*, ou :
  ```yaml
  action: homeon.start
  data:
    start_at: "AAAA-MM-JJ HH:MM:SS"   # ou : delay: 45  (minutes)
  ```
- **Automatiquement** : option *Démarrer automatiquement quand tout le monde est parti*
  (`zone.home` = 0 personne, ou un `group` / `person` / `binary_sensor` « absent »),
  après un délai configurable. Si quelqu'un revient avant la fin du délai, le
  démarrage est annulé ; avec *Arrêter automatiquement au retour*, la simulation s'arrête.
- D'autres idées (calendrier de vacances, notification actionnable) dans
  [`examples/automations.yaml`](examples/automations.yaml).

### Tester

Activez **Mode test (accéléré)** ou :

```yaml
action: homeon.test
data:
  period: daytime     # evening | morning | daytime (créneaux d'activité) | full_day
  speed: 30           # ×30 : une heure simulée = 2 minutes
  dry_run: false      # true = aucun appareil piloté, tout est écrit dans le journal
```

Une notification résume le test ; chaque action apparaît dans le **Journal**
(avec l'heure simulée, ex. `[test HH:MM] allumé (Cuisine · dîner)`) et
l'attribut `simulated_time` du capteur *État* indique où en est la journée.
À la fin (ou en coupant l'interrupteur), **les appareils allumés par le test sont éteints** et les volets
reprennent leur position de départ.

### Autres actions

- `homeon.stop` (`restore: true/false`) : arrête et annule toute programmation.
- `homeon.backup` / `homeon.restore` : voir [Sauvegarde et restauration](#sauvegarde-et-restauration-de-la-configuration).
- `homeon.preview` (`hours`, `notify`) : renvoie le planning (utilisable comme *réponse* dans un script) et/ou l'affiche en notification.

Si le mode discret est désactivé, chaque action exécutée émet aussi un événement `homeon_action`,
utilisable dans vos automatisations.

## Sauvegarde et restauration de la configuration

La configuration (appareils, pièces, habitudes, créneaux, plages de fonctionnement…) est
**sauvegardée automatiquement** à chaque démarrage et à chaque modification dans le fichier
`homeon_sauvegarde.json` du dossier de configuration de Home Assistant (à côté de
`configuration.yaml`). Ce fichier est en dehors du dossier de l'intégration : il **survit à une
désinstallation ou une réinstallation**, et il est inclus dans les sauvegardes de Home Assistant.
La version précédente est gardée dans `homeon_sauvegarde.precedente.json`.

**Après une réinstallation**, en ajoutant l'intégration, l'assistant détecte la sauvegarde et
propose **« Restaurer la configuration sauvegardée »** ou **« Nouvelle configuration »**. Il
indique la date de la sauvegarde et les appareils qui n'existent plus dans Home Assistant
(renommés ou supprimés), à corriger ensuite via *Configurer*.

À tout moment :

- *Configurer* → **Restaurer la sauvegarde** : revient à la configuration sauvegardée ;
- `homeon.backup` (`file` facultatif) : enregistre une copie, par exemple
  `homeon_avant_vacances.json`, toujours dans le dossier de configuration ;
- `homeon.restore` (`file` facultatif) : recharge une sauvegarde (par défaut
  `homeon_sauvegarde.json`) et renvoie la liste des appareils introuvables.

Pour transférer la configuration vers une autre installation, copiez le fichier dans son dossier
de configuration avant d'ajouter l'intégration. Seuls les réglages sont sauvegardés, pas l'état
d'une simulation en cours.

## Confidentialité

Un planning de présence simulée révèle quand la maison est vide. HomeOn limite ce qui est conservé :

- **Planning hors historique** : les prochaines actions, l'heure de départ programmée et la
  description de la prochaine action sont visibles en direct mais **exclues de l'historique**
  (et donc des sauvegardes) de Home Assistant.
- **Mode discret** (activé par défaut) : aucune entrée dans le journal et aucun événement
  enregistré pendant une vraie simulation. Les tests restent visibles dans le journal.
- **Tirage renouvelé** : les horaires dépendent d'un tirage au sort propre à votre installation,
  **renouvelé à la fin de chaque simulation**. Deux départs ne reproduisent donc pas les mêmes
  horaires. L'aperçu montre toujours exactement ce qui sera exécuté au prochain départ.

Home Assistant enregistre en revanche **l'état** des entités (par exemple *Simulation en cours*
de telle à telle heure), ce qu'une intégration ne peut pas empêcher. Pour ne garder aucune trace
des périodes d'absence, excluez les entités du simulateur de l'historique dans
`configuration.yaml` (adaptez le préfixe à vos noms d'entités) :

```yaml
recorder:
  exclude:
    entity_globs:
      - sensor.simulateur_de_presence_*
      - switch.simulateur_de_presence_*
      - datetime.simulateur_de_presence_*
```

L'état des appareils pilotés (lumières, volets…) reste enregistré comme d'habitude.

Le fichier de sauvegarde contient vos habitudes simulées (heures de lever, de coucher, créneaux) :
il reste local, dans le dossier de configuration, accessible seulement aux administrateurs.
Ne le publiez pas avec vos fichiers de configuration (ajoutez `homeon_sauvegarde*.json` à votre
`.gitignore` si vous versionnez votre configuration).

## Logo

Le logo est fourni par l'intégration elle-même, dans le dossier
[`custom_components/homeon/brand/`](custom_components/homeon/brand/). Depuis **Home Assistant
2026.3**, ce dossier est lu directement : l'icône et le logo s'affichent dans *Paramètres →
Appareils et services* sans passer par le dépôt `home-assistant/brands` (redémarrez Home Assistant
et videz le cache du navigateur après l'installation ou une mise à jour).

Fichiers : `icon.png` (256×256), `icon@2x.png` (512×512), `logo.png`, `logo@2x.png` et
`dark_logo.png`, `dark_logo@2x.png` pour le thème sombre ; `icon.svg` est la source vectorielle.

## Développement

```bash
pip install pytest-homeassistant-custom-component
pytest
```

`planner.py` (génération du planning) est indépendant de Home Assistant ;
`engine.py` gère l'exécution (minuteries, rattrapage, test accéléré, présence, sauvegarde) ;
`frontend/homeon-card.js` est la carte du tableau de bord (JavaScript sans dépendance).
