# SimAway – Simulateur de présence pour Home Assistant

Intégration personnalisée qui fait « vivre » la maison quand elle est vide :
lumières, volets et prises sont pilotés **pièce par pièce**, selon des
habitudes réalistes (réveil, dîner, soirée, coucher), avec des **horaires qui
varient chaque jour** et des **volets qui suivent le lever / coucher du soleil**.

- ✅ Choix des appareils inclus (lumières, volets, prises) depuis l'interface
- ✅ Coordination par pièce (zones Home Assistant) : on ne voit jamais toute la maison s'allumer d'un coup
- ✅ Déclenchement manuel, **programmé à l'avance** (date/heure ou délai) ou **automatique au départ** de tous
- ✅ **Mode test accéléré** pour voir l'effet obtenu (et mode « à blanc » sans piloter les appareils)
- ✅ Aperçu du planning, journal, reprise après redémarrage, restauration de l'état initial

## Installation

**HACS** : *HACS → Intégrations → ⋮ → Dépôts personnalisés*, ajoutez l'URL de ce
dépôt (catégorie *Intégration*), installez **SimAway**, puis redémarrez Home Assistant.

**Manuelle** : copiez `custom_components/simaway` dans le dossier
`config/custom_components/` de Home Assistant, puis redémarrez.

Ensuite : *Paramètres → Appareils et services → Ajouter une intégration → SimAway*.

> Prérequis : vos appareils doivent déjà être pilotables dans Home Assistant, et
> idéalement **affectés à une pièce** (zone). Les appareils sans pièce sont
> traités comme faisant partie du séjour.

## Configuration (assistant en 4 étapes, modifiable via « Configurer »)

| Étape | Contenu |
|---|---|
| **Appareils** | Lumières, volets, prises / interrupteurs (`switch`, `input_boolean`, `fan`) à inclure. |
| **Pièces** | Rôle de chaque pièce détectée, deviné à partir de son nom (*Salon, Cuisine, Chambre, Salle de bain…*) et modifiable : séjour, cuisine, chambre, salle de bain, autre. |
| **Habitudes** | Réveil (semaine / week-end), dîner, coucher (semaine / vendredi-samedi), variabilité ± minutes, décalages des volets par rapport au soleil. |
| **Déclenchement & test** | Démarrage auto quand tout le monde est parti (entité de présence, `zone.home` par défaut) + délai, arrêt auto au retour, restauration de l'état initial, réglages par défaut du mode test. |

## Comment la simulation est construite

Chaque jour, SimAway simule le **parcours d'occupants** dans la maison :

| Moment | Pièces occupées |
|---|---|
| Réveil | Chambre(s) → salle de bain → cuisine (petit-déjeuner) → parfois séjour |
| Matin | Ouverture des volets **après le lever du soleil**, pièce par pièce (chambres en dernier) |
| Retour | Séjour, 1 à 2 h avant le dîner |
| Dîner | Cuisine (préparation puis repas) |
| Soirée | Séjour + 1 à 3 courts passages (salle de bain, bureau…) |
| Crépuscule | Fermeture des volets **après le coucher du soleil**, pièce par pièce |
| Coucher | Salle de bain → chambre(s), extinction du séjour, parfois un passage nocturne |

Règles de réalisme :

- tous les horaires de référence reçoivent un **aléa** (± *variabilité*), différent chaque jour ;
- les **lumières ne s'allument que s'il fait sombre** (en été, la soirée au salon commence sans lumière) ;
- dans une pièce à plusieurs lumières, seule une partie est allumée, avec quelques secondes d'écart ;
- les **prises** suivent l'occupation de leur pièce (ex. TV du salon pendant la soirée) ;
- le week-end, réveil et coucher sont décalés ;
- si la simulation démarre en pleine soirée, la maison est **remise dans l'état attendu** à cet instant (rattrapage étalé sur quelques minutes).

Le planning est **déterministe pour une journée donnée** : l'aperçu correspond exactement à ce qui sera exécuté.

## Utilisation

### Entités créées

| Entité | Rôle |
|---|---|
| `switch` **Simulation de présence** | ON = simulation en cours *ou programmée*. ON démarre immédiatement, OFF arrête / annule. |
| `datetime` **Démarrage programmé** | Choisir une date/heure pour **anticiper** le démarrage (ex. la veille du départ). |
| `switch` **Mode test (accéléré)** | Rejoue le planning du jour en accéléré, puis restaure l'état des appareils. |
| `button` **Aperçu du planning** | Affiche les 24 prochaines heures dans une notification. |
| `sensor` **État** | `off` / `scheduled` / `active` / `test`, avec les 10 prochaines actions en attributs (et l'heure simulée pendant un test). |
| `sensor` **Prochaine action** | Horodatage de la prochaine action, avec sa description en attribut. |
| `sensor` **Prochaine action (détail)** | Description lisible, ex. `HH:MM · Allumer Lumière cuisine (Cuisine, dîner)`. |

> Le bouton *Aperçu du planning* crée une notification (🔔 en bas de la barre
> latérale). Pour voir l'aperçu directement à l'écran, utilisez la carte ci-dessous.

### Carte du tableau de bord

L'intégration installe automatiquement une carte **SimAway – Simulateur de présence** :
*Modifier le tableau de bord → Ajouter une carte*, puis cherchez **SimAway**
(après l'installation ou une mise à jour, rechargez la page du navigateur, voire videz son cache).

Elle permet de démarrer / arrêter, de programmer le départ, de lancer un test
(période, vitesse, à blanc), d'afficher la prochaine action en clair et
l'**aperçu du planning des 24 h directement dans la carte**.

```yaml
type: custom:simaway-card
title: Simulateur de présence   # facultatif
show_schedule: true             # facultatif
show_test: true                 # facultatif
show_preview: true              # facultatif
```

Une variante en cartes standard (sans carte personnalisée) est fournie dans
[`examples/dashboard_card.yaml`](examples/dashboard_card.yaml).

### Déclencher

- **Manuellement** : interrupteur *Simulation de présence*, ou action `simaway.start`.
- **En anticipant** : entité *Démarrage programmé*, ou :
  ```yaml
  action: simaway.start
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
action: simaway.test
data:
  period: evening     # evening | morning | full_day
  speed: 30           # ×30 : une heure simulée = 2 minutes
  dry_run: false      # true = aucun appareil piloté, tout est écrit dans le journal
```

Une notification résume le test ; chaque action apparaît dans le **Journal**
(avec l'heure simulée, ex. `[test HH:MM] allumé (Cuisine · dîner)`) et
l'attribut `simulated_time` du capteur *État* indique où en est la journée.
À la fin (ou en coupant l'interrupteur), **les appareils retrouvent leur état initial**.

### Autres actions

- `simaway.stop` (`restore: true/false`) : arrête et annule toute programmation.
- `simaway.preview` (`hours`, `notify`) : renvoie le planning (utilisable comme *réponse* dans un script) et/ou l'affiche en notification.

Chaque action exécutée émet aussi un événement `simaway_action`, utilisable dans vos automatisations.

## Développement

```bash
pip install pytest-homeassistant-custom-component
pytest
```

`planner.py` (génération du planning) est indépendant de Home Assistant ;
`engine.py` gère l'exécution (minuteries, rattrapage, test accéléré, présence, sauvegarde) ;
`frontend/simaway-card.js` est la carte du tableau de bord (JavaScript sans dépendance).
