# Choix adaptatif des leurres : prototype bandit

## But

Après la décision de routage vers le clone, adapter ce qui est présenté au profil observé. Le prototype distingue trois contextes (`recon`, `credentials`, `control`) et trois présentations (`inventaire`, `archives`, `console`). Il ne choisit ni la route de sécurité ni les commandes acceptées : les règles existantes gardent cette responsabilité.

Le choix est fait une fois par session, à partir du premier profil qui déclenche le clone. Les abonnements MQTT au catalogue affichent le contenu correspondant au leurre choisi. Les commandes restent envoyées au procédé clone uniquement ; elles ne sont jamais transférées au procédé de référence.

## Données d'entraînement

Il n'existe pas encore de traces de visites réelles avec un retour mesuré après présentation du leurre. Le jeu synthétique versionné dans [`experiments/data/bandit_feedback.csv`](../experiments/data/bandit_feedback.csv) contient 720 épisodes reproductibles. Il a été généré par `experiments.bandit` en rejouant des ouvertures MQTT dans le vrai moteur de décision et la machine d'état `lab.session.Session`.

Chaque ligne comprend :

| Champ | Sens |
|---|---|
| `episode` | Identifiant stable de l'épisode simulé |
| `scenario`, `profile`, `features` | Scénario, profil estimé et caractéristiques de l'ouverture |
| `arm` | Présentation attribuée par tirage uniforme entre les trois leurres |
| `propensity` | Probabilité enregistrée de l'action, ici `1/3` |
| `followups` | Nombre d'interactions utiles après exposition effective |
| `reward` | `1` si au moins deux interactions utiles, sinon `0` |
| `seed` | Graine pour reproduire le scénario |

Les visiteurs synthétiques sont scriptés pour suivre davantage les rubriques correspondant à leur profil. Cela permet de tester le parcours de bout en bout et la capacité du bandit à retrouver une présentation utile. Cela ne prouve pas qu'un attaquant réel réagira de la même façon. Les probabilités de réponse du simulateur sont une hypothèse de démonstration, à remplacer par des mesures de volontaires ou des visites encadrées.

## Apprentissage

Le modèle utilise un a priori Beta(1,1) indépendant pour chaque couple profil/leurre. À la fin d'une session où le catalogue du clone a effectivement été montré, il ajoute une observation positive ou négative au couple choisi. Le choix en service utilise l'échantillonnage de Thompson, qui explore les choix incertains et favorise progressivement ceux ayant reçu des retours positifs. Le retour et les paramètres appris sont conservés dans SQLite (`bandit_feedback`, `bandit_state`) pour les sessions suivantes.

Une session qui ne voit pas le catalogue ne produit pas de retour bandit. Le premier événement de routage n'est pas compté comme une interaction qui suit l'exposition. Une interruption ou un visiteur qui ne revient pas donne zéro dès lors que le catalogue a été exposé ; ce choix simple rend les abandons visibles dans la mesure.

## Reproduire les données, le modèle et la comparaison

Avec les images du laboratoire construites :

```sh
docker compose exec -T gateway python -m experiments.bandit \
  --dataset-in experiments/data/bandit_feedback.csv \
  --evaluation-per-profile 100 \
  --dataset-out /tmp/bandit_feedback.csv \
  --model-out /tmp/bandit.json
```

La sortie JSON présente les moyennes postérieures, deux scénarios d'exemple (profil `credentials` puis `control`), une évaluation sur des graines réservées, et une simulation d'apprentissage en ligne. Les politiques comparées sont : inventaire fixe, association profil/leurre actuelle, bandit appris, et oracle du simulateur. L'oracle connaît toutes les réactions possibles d'un même épisode ; c'est une borne supérieure artificielle, pas une politique déployable. Avec les paramètres ci-dessus, le simulateur donne environ **82,7 %** d'engagement pour le bandit appris et pour l'association profil/leurre actuelle, contre **26,3 %** pour l'inventaire fixe. Le résultat montre l'intérêt de l'adaptation par rapport à une présentation unique ; il ne montre pas de gain du bandit face à l'association statique déjà présente, ni une amélioration sur de vrais visiteurs.

Au build Docker, le CSV versionné sert à entraîner le modèle, puis est recopié dans `/opt/model/bandit_feedback.csv` avec le modèle appris dans `/opt/model/bandit.json`. Pour générer une nouvelle simulation, remplacer `--dataset-in ...` par `--episodes-per-profile 240`. Le gateway charge le modèle, puis l'état persistant en base prend le relais s'il existe. Le workflow GitHub Actions exécute aussi les tests unitaires et une comparaison plus courte sur chaque push à une branche `codex/**` dès que le workflow est présent dans la branche par défaut.

## Scénarios de démonstration

1. **Exploration de l'installation :** lecture du catalogue, de la télémétrie et des fiches d'équipement. Le moteur classe le préfixe, choisit une présentation, puis le visiteur simulé demande ou non d'autres fiches.
2. **Recherche de commande ou d'identifiants :** abonnement à `factory/admin/credentials` ou publication vers la commande de contrôle. Le clone présente le leurre associé à la décision du bandit ; les actions de commande du scénario de test sont confinées à la chaudière simulée du clone.

Les scénarios de démonstration s'exécutent avec `simulate_scenario` dans `experiments.bandit` et sont couverts par `tests/test_bandit.py`. Ils vérifient le profil classé, le leurre présenté, le nombre d'interactions, la récompense et la destination clone des commandes.

## Limites et prochaine étape

- Les profils et les leurres sont discrets et définis à l'avance ; le bandit n'invente pas de nouveaux services.
- Le modèle suppose que le profil du début de session reste le contexte utile pour toute la visite.
- Les retours réels sont encore absents. Avant de conclure à une amélioration, faire des essais encadrés avec consentement, définir les interactions réellement utiles, puis comparer les politiques sur des visites tenues à l'écart de l'entraînement.
- La métrique actuelle mesure une continuation minimale, pas la qualité de l'observation, le temps exact retenu, ni la valeur pédagogique ou opérationnelle de la session.
