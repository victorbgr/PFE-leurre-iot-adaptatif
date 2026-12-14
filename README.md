# Leurre IIoT adaptatif

**Le visiteur voit une chaudière s'arrêter. Le défenseur voit que seule la copie s'est arrêtée.** Ce laboratoire étudie comment continuer à observer une interaction suspecte sans donner au visiteur de pouvoir sur le procédé de référence. Les deux chaudières sont **simulées** ; les connexions et les messages MQTT sont **réels et locaux**. Aucun équipement industriel, GPU ou compte Gemini n'est nécessaire.

**Pour reprendre le projet :** [dossier de passation en ligne](docs/passation.md) · [version Word](docs/passation.docx) · [version PDF](docs/passation.pdf). Il explique les choix, les héritages du prototype de Matéo, l'entraînement de XGBoost et les fichiers à modifier.

## Démarrer depuis un autre ordinateur

Installer **Git** et démarrer **Docker Desktop en mode conteneurs Linux** (ou Docker Engine avec Compose v2 sur Linux). Le premier démarrage nécessite Internet pour construire les images. Pas besoin d'installer Python sur l'hôte, de créer un `.env` ou de cloner le dépôt de Matéo.

```sh
git clone https://github.com/Baptiste-Seitz/PFE-leurre-iot-adaptatif.git
cd PFE-leurre-iot-adaptatif
docker compose up -d --build
docker compose logs -f demo
```

Si le dépôt est déjà cloné, commencer à `docker compose up` depuis sa racine. Une scène automatique démarre une fois les services prêts. Attendre la ligne **« Contrôles réussis »** ; `Ctrl+C` quitte le suivi des logs, pas le laboratoire. `docker compose ps -a` affiche normalement `demo` en **Exited (0)** : les serveurs restent actifs. Une fois les images construites, la démo standard fonctionne hors ligne.

## Deux écrans, deux rôles

| Ouvrir sur la machine qui exécute Docker | Première chose à faire | Ce que l'écran montre |
|---|---|---|
| [Pupitre visiteur — port 8502](http://127.0.0.1:8502) | **Prendre le poste**, ouvrir **Équipements**, puis la fiche de la pompe. | Un seul atelier. Les rubriques sont libres ; lire les instruments peut ne provoquer **aucune** bascule. |
| [Poste du défenseur — port 8501](http://127.0.0.1:8501) | **Suivre la dernière séance**. | La source servie au visiteur, la lecture qui a déclenché la bascule, les choix suivants et les deux courbes. Cet écran ne commande rien. |

**Pour voir la différence soi-même :** dans le pupitre, passer en **Conduite** et demander **Mise en veille de B-01**. La pompe s'arrête et le débit tombe à zéro sur cet écran. Côté défenseur, vérifier que la référence reste en marche pendant que le clone refroidit. Terminer avec **Quitter le poste**. Un seul atelier interactif est disponible à la fois. Pour tester une personne sans lui révéler le mécanisme, employer plutôt le [protocole de visite libre](docs/essai-visiteur.md).

**« Suivre » n'est pas « lancer ».** Si le bandeau indique une fin, c'est le résultat de la dernière séance. **Revoir une séance** relit l'historique sans créer de trafic. Dans **Rapport d'incident**, **Figer le rapport** puis **Télécharger le rapport (.md)** emportent la fenêtre observée.

## Rejouer, diagnostiquer, arrêter

| Besoin | Commande à la racine |
|---|---|
| Refaire la scène avec ses deux clients MQTT et ses contrôles, poste visiteur libre | `docker compose exec -T gateway python -m lab.demo` |
| Ajouter un exemple au journal **sans MQTT** (origine `replay`) | `docker compose exec -T gateway python -m lab.replay` |
| Lire le rapport local de la dernière séance | `docker compose exec -T gateway python -m lab.report` |
| Reproduire l'évaluation du classifieur, sans changer le modèle actif | `docker compose exec -T gateway python -m experiments.brain_eval --seed 2026` |
| Comprendre un écran vide ou un lancement incomplet | `docker compose ps -a` puis `docker compose logs --tail 40 gateway workshop dashboard demo` |
| Arrêter le banc en conservant le journal, y compris les pupitres optionnels | `docker compose --profile hmi stop` |

« Poste occupé » signifie généralement qu'une autre visite ou la scène automatique utilise le clone. Quitter le poste ou attendre la fin de la scène. Les adresses `127.0.0.1` désignent **son propre ordinateur**, pas un site hébergé par GitHub ; ne pas publier ces ports sur Internet.

## Ce qui est livré et ce qui est mesuré

- **Par défaut :** Docker Compose lance deux brokers Mosquitto privés, les deux procédés, la passerelle, le pupitre visiteur, le poste défenseur et le client de démonstration. Les événements et mesures sont conservés dans le volume SQLite `journal`.
- **Décision de routage :** XGBoost est entraîné au build sur **640 traces synthétiques** ; ce ne sont pas des visites capturées. TreeSHAP explique certains scores. Les règles décident si l'on bascule ; les écritures vers la référence sont interdites, quel que soit le score.
- **Choix du leurre :** un bandit contextuel de Thompson choisit entre inventaire, archives et console d'après le profil repéré au début de la session. Il apprend à partir d'une récompense simple : au moins deux interactions utiles après l'affichage du leurre. Le prototype est entraîné et évalué avec des visiteurs scriptés, pas avec des attaquants observés. [Méthode, export du jeu synthétique et résultats comparatifs](docs/bandit.md).
- **Résultat sur 320 autres traces synthétiques :** à trois lectures, le modèle avec règles signale 186/240 sessions non normales contre 37/240 avec les règles seules, **mais aussi 16/80 sessions normales contre 3/80**. Ce n'est pas un taux de détection sur un réseau industriel.
- **Options distinctes :** Node-RED compare les deux zones en lecture seule ; Chronos-2 prolonge une trajectoire sans commande ; Gemini peut reformuler des compteurs sur demande explicite. [Choix et commandes des options](docs/passation.md#6-ce-que-décide-chaque-brique).

## Pour aller directement au bon document

| Question | Ressource |
|---|---|
| Comment cela fonctionne, que doit-on à Matéo et où intervenir ? | [Dossier de passation](docs/passation.md) · [architecture et isolation](docs/architecture.md) |
| D'où viennent les 640 exemples ? Comment reproduire les chiffres ? | [Protocole XGBoost et TreeSHAP](docs/evaluation.md) · [figure des résultats](docs/resultats.svg) |
| Comment le projet choisit-il un leurre et apprend-il des visites ? | [Bandit contextuel, données synthétiques et scénarios](docs/bandit.md) |
| Quel format utilisent les événements ? Que lit l'écran ? | [Contrat MQTT/SQLite](docs/interfaces.md) · [guide du poste défenseur](docs/demonstration-visuelle.md) |
| Que montrer en trois minutes sans rien installer ? | [Vidéo d'une séance](docs/demo-jury.webm) · [rapport de cette même séance](docs/exemple-incident.md) · [guide jury](docs/jury.md) |

Point de départ : [prototype `iot-simulator` de Matéo](https://github.com/matderoubaix/iot-simulator). La contribution de ce dépôt est la bascule **sur la connexion en cours**, le clone réactif, la décision explicable et l'évaluation ; pas l'invention du principe des deux réseaux.
