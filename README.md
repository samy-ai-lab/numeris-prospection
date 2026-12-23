# Numeris Prospection (V1.1)

Outil interne de démarchage de la Numeris : l'IA cherche des entreprises la nuit, le bureau règle la recherche avec des nœuds (comme n8n), les démarcheurs appellent depuis l'appli et transmettent en un clic au chargé de contrat. L'outil apprend de nos anciens clients, des missions signées, des refus et des notes d'appel.

```
 PC de nuit (perso ou Numeris)               Serveur (appli web + base)
 ┌──────────────────────────┐   API + clé   ┌───────────────────────────────┐
 │ python -m worker (veille)│ ────────────▶ │ FastAPI + PostgreSQL (Vercel) │
 │  • exécute les pipelines │ ◀──────────── │  • cahier commun, appels      │
 │  • Ollama (IA locale)    │  pipelines,   │  • éditeur de nœuds           │
 │  • lit les sites publics │  références   │  • apprentissage, RGPD        │
 └──────────────────────────┘               └───────────────────────────────┘
```

Le PC ne touche jamais la base : il demande le travail à l'appli et lui renvoie les résultats.

## Au quotidien

- **Démarcheurs** (téléphone ou ordinateur) : bouton **Appeler** (au centre en bas sur téléphone) : la fiche s'ouvre avec le numéro, le speech et le chrono ; on note le résultat et l'appli passe à l'entreprise suivante. Rappel en un geste (Demain 10 h, Lundi…), transmission au chargé directement depuis « Intéressé ». **Ajouter** : saisie rapide d'une entreprise repérée, avec l'appel déjà passé.
- **Bureau** : **À valider** (une fiche à la fois, touches G / E / P), **Équipe** (appels, intéressées, transmises, signées), **Connexions** (clés, PC de nuit, lancement à distance), **Paramètres** (membres, grille de prix, objectif de la semaine).
- **Chargés de contrat** : les entreprises transmises arrivent sur « Ma journée » ; à la signature, on note la mission et le montant.
- Sur téléphone : menu du navigateur > « Ajouter à l'écran d'accueil » pour l'ouvrir comme une appli.

## 1. Mettre l'appli en ligne sur Vercel (V1)

L'appli tourne sur Vercel (serveurs à Paris, `cdg1`) avec une base PostgreSQL Neon (Francfort). Rien à installer pour les membres : une adresse web suffit.

1. **Mettre le code sur GitHub** dans un dépôt **privé** (bouton « Add file > Upload files » avec le contenu du zip, ou `git push`).
2. Sur vercel.com : **Add New > Project**, importer le dépôt. Vercel reconnaît FastAPI tout seul, ne rien changer.
3. Avant de déployer, onglet **Environment Variables**, ajouter :
   | Variable | Valeur |
   |---|---|
   | `NUMERIS_SECRET` | 64 caractères au hasard (clé des sessions) |
   | `NUMERIS_WORKER_KEY` | 40 caractères au hasard (clé du PC de nuit) |
   | `NUMERIS_SETUP_CODE` | un code que vous seuls connaissez, demandé pour créer le premier compte |

   Pour générer une valeur : `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
4. **Deploy**. Le premier déploiement affiche une erreur tant que la base n'existe pas, c'est normal.
5. Onglet **Storage > Create Database > Neon (Postgres)**, région **Frankfurt (aws-eu-central-1)**, puis **Connect** au projet. Neon ajoute `DATABASE_URL` tout seul.
6. **Deployments > Redeploy**. Les tables se créent au premier passage.
7. Ouvrir l'adresse du projet (`https://…vercel.app`) : créer le compte du bureau avec le code d'installation, puis ajouter les membres dans **Paramètres**.

Chaque `git push` sur le dépôt met l'appli à jour automatiquement.

À savoir :
- Le plan gratuit (Hobby) de Vercel est prévu pour un usage non commercial. Vérifiez ses conditions pour une association qui vend des missions ; sinon le plan Pro est payant.
- Le résultat des recherches lancées depuis l'éditeur (« Tester sur 10 entreprises ») tourne sur Vercel, sans l'IA locale (Ollama n'est que sur le PC) : c'est normal que l'étape IA soit ignorée dans le test.

### En local (développement, ou test sans Internet)

Python 3.12. Sans `DATABASE_URL`, l'appli utilise un fichier SQLite (`data/numeris.db`).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

| Variable | Rôle | Par défaut |
|---|---|---|
| `DATABASE_URL` | base PostgreSQL | absente : SQLite |
| `NUMERIS_DB` | chemin du fichier SQLite | `data/numeris.db` |
| `NUMERIS_SECRET` | clé des sessions | générée et gardée en base |
| `NUMERIS_WORKER_KEY` | clé du PC de nuit | générée, visible dans Paramètres |
| `NUMERIS_SETUP_CODE` | code exigé pour créer le premier compte | aucun |

## 2. Installer le PC de nuit (Windows, Mac ou Linux)

N'importe quel ordinateur convient pour les premiers essais (ton PC perso pendant les vacances, puis le PC Numeris). Tout se pilote depuis l'appli, page **Connexions**.

1. Installer **Ollama** (ollama.com/download) et **Python 3.11+** (python.org ; sur Windows, cocher « Add Python to PATH »).
2. Récupérer le dossier du projet (git clone ou zip) et ouvrir un terminal dedans.
3. Dans l'appli, page Connexions, copier la commande d'installation et la lancer :
   ```
   python -m worker.setup --url https://numeris-prospection.vercel.app --key LA-CLE
   ```
   Ou double-cliquer sur `worker\installer-windows.bat` (Windows) / lancer `sh worker/installer-mac-linux.sh` (Mac, Linux) : ils créent l'environnement Python puis lancent l'assistant.
   L'assistant détecte la mémoire et la carte graphique, conseille un modèle, le télécharge, fait un essai de vitesse, écrit `worker/.env` puis lance le mode veille.
4. Laisser tourner `python -m worker` (mode veille). Le PC envoie un signal chaque minute : l'appli l'affiche « en ligne », lance la recherche toute seule aux heures de nuit réglées dans Connexions, et répond au bouton **Lancer maintenant**.
5. Démarrage automatique sur Windows : Planificateur de tâches > Créer une tâche > déclencheur « À l'ouverture de session » > action `worker\nuit.bat`.

Modèles conseillés (famille qwen2.5, la plus fiable pour répondre en JSON) :

| Machine | Modèle |
|---|---|
| Carte graphique 12 Go et plus, ou Mac 32 Go | `qwen2.5:14b` (9 Go) |
| Carte graphique 8 Go, ou Mac 16 Go | `qwen2.5:7b` (4,7 Go) |
| Sans carte graphique, 8 à 16 Go de RAM | `qwen2.5:3b` (1,9 Go) |

Le modèle se choisit dans Connexions ; un nœud IA peut en forcer un autre (si la machine ne l'a pas, le modèle de Connexions est utilisé et le journal le signale).

Autres commandes : `python -m worker.run_nightly` (une passe puis arrêt), `--only recherche`, `--only fiches`, `--until 06:00`, `--check` (vérifie appli, clé, Ollama et modèle).

## 3. Régler la recherche avec les nœuds

Menu **Recherche automatique**, puis un pipeline. On ajoute des nœuds depuis la palette, on relie les sorties (à droite) aux entrées (à gauche), on règle chaque nœud dans le panneau de droite. **Tester sur 10 entreprises** lance un essai sans rien enregistrer. **Enregistrer** vérifie le pipeline : s'il est incomplet, il reste en brouillon.

| Famille | Nœuds |
|---|---|
| Sources | Annuaire officiel (SIRENE), Sosies des anciens clients |
| Filtres | Condition (sorties oui / non), Exclure connus et refus, Limiter le nombre |
| Enrichir | Site web, Google Places, BODACC, Offres France Travail, Comparer aux anciens clients |
| IA locale | Qualifier et préparer le speech, Écrire la fiche résumé |
| Score | Règles à points (le détail est affiché au démarcheur) |
| Sortie | Ajouter au cahier commun (seuil, relecture humaine par défaut) |

Conditions disponibles : égal, différent, supérieur, inférieur, fait partie de (liste), commence par, contient, vrai, faux, renseigné. Les champs (NAF, effectif, département, informaticien visible, offre d'emploi, BODACC, sosie, avis de l'IA…) sont proposés dans une liste.

## 4. Comment l'outil apprend

- **Anciens clients** : Paramètres > Importer, choisir « anciens clients ». Leurs secteurs et tailles alimentent le nœud « Sosies » et servent d'exemples à l'IA.
- **Résultats** : chaque fiche signée, perdue ou opposée compte. À partir de 8 résultats, la page **Apprentissage** propose de nouveaux points pour chaque règle du score (ce qui distingue les succès des échecs). Le bureau applique ou non.
- **Appels** : motifs de refus et secteurs qui répondent sont résumés en leçons, ajoutées chaque nuit aux consignes de l'IA. Les notes d'appel mettent à jour la fiche résumé.

Rien de personnel n'est donné à l'IA pour apprendre : seulement secteurs, tailles, motifs et statistiques.

## 5. RGPD

- Uniquement des entreprises (B2B) et des données professionnelles.
- Chaque entreprise et chaque contact garde sa **source** et sa **date de collecte**.
- **Liste d'opposition** bloquante : « Ne plus appeler » pendant un appel, ou Paramètres. Ni l'IA ni un import ne peuvent remettre ces entreprises.
- **Conservation** : purge des contacts sans échange depuis 3 ans (Paramètres). La date retenue est le dernier échange réel, pas la dernière mise à jour.
- Pas de LinkedIn automatisé, pas de bases de mobiles nominatifs.

## 6. Sources de données (page Connexions)

Les clés se collent dans l'appli, page **Connexions** (bureau seulement) : elles sont chiffrées en base (clé dérivée de `NUMERIS_SECRET`) et envoyées au PC avec le travail. Chaque source a un bouton **Tester**. Les variables d'environnement restent possibles en secours.

| Source | Clé | Prix |
|---|---|---|
| Annuaire des entreprises (SIRENE, dirigeants) | aucune | gratuit |
| BODACC (annonces légales) | aucune | gratuit |
| Lecture des sites web (accueil, contact, équipe, mentions légales) | aucune, respecte robots.txt | gratuit |
| Trouver le site web (nom.fr / nom.com vérifié par SIREN ou nom) | aucune | gratuit |
| Offres d'emploi France Travail | identifiant + clé secrète (francetravail.io) | gratuit |
| Google Places (standard, site, note) | clé d'API (Google Cloud, Places API New) | 1 000 recherches gratuites par mois, puis payant |

Premier vrai passage à surveiller dans le journal (Recherche de nuit > dernière exécution), surtout BODACC et France Travail.

## 7. Pour la DSI

```
app/
  main.py           point d'entrée (Vercel), page de diagnostic
  web.py            routes web et API du PC (jobs, résultats, fiches, signal du PC)
  connections.py    page Connexions : catalogue, chiffrement des clés, tests
  ui.py             dates en heure de Paris, icônes, raccourcis de rappel
  db.py             schéma et migrations, SQLite en local
  pg.py             adaptation PostgreSQL (Neon sur Vercel)
  services.py       ingestion des résultats, appels, fiches résumé
  learning.py       statistiques, points proposés, leçons pour l'IA
  pipeline/         moteur (engine.py), nœuds (nodes.py), conditions
  connectors/       SIRENE, BODACC, France Travail, Places, sites web, Ollama
  templates/ static/  écrans (Jinja2), éditeur (Drawflow, licence MIT, inclus)
worker/             PC de nuit : run_nightly.py (passe, veille, --check), setup.py (assistant),
                    machine.py (mémoire, carte graphique), installeurs Windows et Mac/Linux
tests/              74 tests (pytest), aucun appel réseau réel
vercel.json         région Paris, durée max 120 s
```

Ajouter un type de nœud : écrire une fonction décorée par `@node(...)` dans `app/pipeline/nodes.py` (paramètres décrits en liste : `text`, `number`, `bool`, `textarea`, `field`, `op`, `rules`). Elle apparaît automatiquement dans la palette.

Lancer les tests : `pip install -r requirements-dev.txt` puis `pytest`. Sur PostgreSQL : définir `NUMERIS_TEST_PG` et `NUMERIS_TEST_PG_UNIT` (deux bases vides) avant `pytest`.
