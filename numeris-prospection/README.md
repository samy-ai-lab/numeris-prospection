# Numeris Prospection (V1)

Outil interne de démarchage de la Numeris : l'IA cherche des entreprises la nuit, le bureau règle la recherche avec des nœuds (comme n8n), les démarcheurs appellent depuis l'appli et transmettent en un clic au chargé de contrat. L'outil apprend de nos anciens clients, des missions signées, des refus et des notes d'appel.

```
 PC Numeris (22h-6h)                         Serveur (appli web + base)
 ┌──────────────────────────┐   API + clé   ┌───────────────────────────────┐
 │ worker/run_nightly.py    │ ────────────▶ │ FastAPI + SQLite              │
 │  • exécute les pipelines │ ◀──────────── │  • cahier commun, appels      │
 │  • Ollama (IA locale)    │  pipelines,   │  • éditeur de nœuds           │
 │  • lit les sites publics │  références   │  • apprentissage, RGPD        │
 └──────────────────────────┘               └───────────────────────────────┘
```

Le PC ne touche jamais la base : il demande le travail à l'appli et lui renvoie les résultats.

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

## 2. Préparer le PC de nuit (Windows, RTX 5070)

1. Installer Python 3.11+, puis dans le dossier du projet : `python -m venv .venv`, `.venv\Scripts\activate`, `pip install -r requirements.txt`.
2. Installer Ollama (ollama.com) puis télécharger le modèle : `ollama pull qwen2.5:14b` (environ 9 Go, tient dans les 12 Go de la carte). Le modèle se change dans chaque nœud IA.
3. Copier `worker/.env.example` en `worker/.env` et remplir `NUMERIS_URL` (l'adresse Vercel, `https://…vercel.app`) et `NUMERIS_WORKER_KEY` (la même valeur que sur Vercel).
4. Tester à la main : `python -m worker.run_nightly`. Le journal est dans `worker/nuit.log` et dans l'appli (Recherche automatique > Dernières exécutions).
5. Programmer la nuit (invite de commandes en administrateur) :
   ```
   schtasks /create /tn "Numeris nuit" /tr "C:\chemin\vers\projet\worker\nuit.bat" /sc daily /st 22:00
   ```
   Le script s'arrête de lui-même à 6h (`--until 06:00`).

Options : `--only recherche` ou `--only fiches`.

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

## 6. Sources de données

| Source | Clé | État |
|---|---|---|
| API Recherche d'entreprises (SIRENE, dirigeants) | aucune | branchée |
| BODACC (annonces légales) | aucune | branchée |
| Sites web publics des entreprises | aucune | branchée (pages accueil, contact, équipe) |
| Offres d'emploi France Travail | `FT_CLIENT_ID`, `FT_CLIENT_SECRET` (francetravail.io) | branchée, nœud ignoré sans clé |
| Google Places (standard, site, note) | `GOOGLE_PLACES_KEY` (payant au-delà du quota gratuit) | branchée, nœud ignoré sans clé |

Ces connecteurs ont été testés avec des réponses simulées. Le premier vrai passage se fera sur le PC : vérifier le journal de la première nuit, surtout BODACC et France Travail.

## 7. Pour la DSI

```
app/
  main.py           routes web et API du PC
  db.py             schéma, SQLite en local
  pg.py             adaptation PostgreSQL (Neon sur Vercel)
  services.py       ingestion des résultats, appels, fiches résumé
  learning.py       statistiques, points proposés, leçons pour l'IA
  pipeline/         moteur (engine.py), nœuds (nodes.py), conditions
  connectors/       SIRENE, BODACC, France Travail, Places, sites web, Ollama
  templates/ static/  écrans (Jinja2), éditeur (Drawflow, licence MIT, inclus)
worker/run_nightly.py  travail de nuit
tests/              53 tests (pytest), aucun appel réseau réel
vercel.json         région Paris, durée max 120 s
```

Ajouter un type de nœud : écrire une fonction décorée par `@node(...)` dans `app/pipeline/nodes.py` (paramètres décrits en liste : `text`, `number`, `bool`, `textarea`, `field`, `op`, `rules`). Elle apparaît automatiquement dans la palette.

Lancer les tests : `pip install -r requirements-dev.txt` puis `pytest`. Sur PostgreSQL : définir `NUMERIS_TEST_PG` et `NUMERIS_TEST_PG_UNIT` (deux bases vides) avant `pytest`.
