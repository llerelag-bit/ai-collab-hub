# ai-collab-hub — Preuve de concept (PoC)

Débat automatique en **3 tours** entre ChatGPT (via le CLI **Codex**) et Claude (via le CLI **Claude Code**),
en utilisant uniquement les abonnements **ChatGPT Plus** et **Claude Pro**, sans clé API et sans frais supplémentaires.

| Tour | Intervenant | Rôle |
|------|-------------|------|
| 1 | ChatGPT | propose une solution |
| 2 | Claude | critique et améliore |
| 3 | ChatGPT | répond aux critiques et fait la synthèse |

L'historique complet est enregistré dans `debates/debate-AAAAMMJJ-HHMMSS-<mode>-<uuid>.json`.

Pas de dépendance externe : **Python 3.10+ et sa bibliothèque standard uniquement**.

---

## L'application Hub (interface graphique)

Une interface sombre, en local, pour faire discuter ChatGPT et Claude sans copier-coller :

- créer des **projets** (mode *simulation* gratuit, ou *réel* avec vos abonnements) ;
- lancer un **débat** : qui commence, puis qui répond, de 1 à **6 tours maximum** ;
- lire les réponses **en direct** (flux SSE) ;
- **intervenir** pendant le débat : votre message est pris en compte au tour suivant ;
- **arrêter** à tout moment : le CLI en cours est tué immédiatement ;
- **valider une décision** à partir d'une réponse, garder l'**historique** ;
- voir l'**état des IA** (connexion Codex / Claude Code, confirmation de facturation).

Lancement (Windows, PowerShell normal, depuis le dossier du projet) :
```powershell
.\start-hub.ps1
```
La première fois, le script installe FastAPI/SQLModel (`pip --user`) et compile l'interface (`npm`). Il ouvre ensuite
<http://127.0.0.1:8642>. Le serveur n'écoute que sur votre PC (127.0.0.1).

Mêmes garde-fous que le prototype : mêmes fournisseurs (`providers/`), vérification de la connexion avant **chaque**
appel, `billing-ok.txt` obligatoire en mode réel, un seul débat réel à la fois, réponses de l'autre IA transmises
comme **données** (jamais comme consignes), limite de 12 000 caractères par message et de 40 000 pour le prompt entier.

Technique : `hub/backend` (FastAPI + SQLModel, base `hub/data/hub.db`), `hub/frontend` (React + TypeScript + Vite).
Développement : `python -m uvicorn --factory hub.backend.app:create_app --port 8642` et `npm run dev` dans `hub/frontend`.

---

## Structure

```
ai-collab-hub/
├── poc_debate.py          # orchestrateur du débat (point d'entrée)
├── providers/
│   ├── base.py            # interface Provider, contrôles facturation, timeout + arrêt de l'arbre de processus
│   ├── mock.py            # fournisseur simulé (tests)
│   ├── codex.py           # ChatGPT via `codex exec`
│   └── claude.py          # Claude via `claude -p`
├── tests/                 # tests unittest (aucun appel réel)
├── debates/               # historiques JSON (ignorés par git)
├── collab/decisions.md    # décisions de conception
└── README.md
```

---

## Guide d'installation Windows, étape par étape

Toutes les commandes se tapent dans **PowerShell** (menu Démarrer → « PowerShell »).
Après chaque installation, **fermez et rouvrez PowerShell** pour que le PATH soit mis à jour.

### Étape 1 — Python

1. Téléchargez Python 3.12 ou plus récent sur <https://www.python.org/downloads/windows/>.
2. Pendant l'installation, **cochez « Add python.exe to PATH »**.
3. Vérifiez :
   ```powershell
   python --version
   ```
   (Si la commande ouvre le Microsoft Store, utilisez `py --version` et remplacez `python` par `py` dans la suite.)

### Étape 2 — Node.js (nécessaire pour Codex)

1. Installez la version **LTS** depuis <https://nodejs.org/>.
2. Vérifiez :
   ```powershell
   node --version
   npm --version
   ```
   Si PowerShell refuse `npm` (« l'exécution de scripts est désactivée »), lancez une fois :
   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```

### Étape 3 — Git pour Windows (nécessaire pour Claude Code)

Installez-le depuis <https://git-scm.com/download/win> (options par défaut), puis `git --version`.

### Étape 4 — Claude Code (abonnement Claude Pro)

1. Installez :
   ```powershell
   irm https://claude.ai/install.ps1 | iex
   ```
   (alternative : `npm install -g @anthropic-ai/claude-code`)
2. Rouvrez PowerShell, puis : `claude --version`
3. Connectez-vous **avec votre compte Claude Pro** (pas avec une clé API ni « Console ») :
   ```powershell
   claude
   ```
   Choisissez la connexion avec l'abonnement Claude, validez dans le navigateur, puis tapez `/exit`.
4. Vérifiez :
   ```powershell
   claude auth status
   ```
   Attendu : `"loggedIn": true` et `"authMethod": "claude.ai"`.
5. Sur <https://claude.ai>, dans les réglages d'utilisation/facturation, vérifiez que **l'usage
   supplémentaire payant (« extra usage ») est désactivé**. Le programme refuse aussi de continuer s'il le détecte.

### Étape 5 — Codex CLI (abonnement ChatGPT Plus)

1. Installez :
   ```powershell
   npm install -g @openai/codex
   ```
2. Rouvrez PowerShell, puis : `codex --version`
3. Connectez-vous **avec ChatGPT** (choisissez « Sign in with ChatGPT », pas « API key ») :
   ```powershell
   codex login
   ```
4. Vérifiez :
   ```powershell
   codex login status
   ```
   Attendu : un message indiquant une connexion **ChatGPT**.
5. N'achetez pas de crédits Codex supplémentaires et n'activez pas de recharge automatique.

> Si Codex pose problème en natif Windows, la documentation OpenAI propose WSL. Ce PoC n'a pas encore été testé sous WSL.

### Étape 6 — Vérifier les variables d'environnement

Ces variables font basculer les CLI vers une facturation API. Le programme **refuse** de lancer un débat si l'une d'elles est définie :
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK`,
`CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`, `AWS_BEARER_TOKEN_BEDROCK`, `CODEX_API_KEY`, `OPENAI_API_KEY`,
`OPENAI_BASE_URL`, `CODEX_ACCESS_TOKEN`, `AZURE_OPENAI_API_KEY`.

Pour voir si l'une est présente :
```powershell
Get-ChildItem Env: | Where-Object Name -match 'ANTHROPIC|OPENAI|CODEX|CLAUDE_CODE|BEDROCK'
```
Pour en supprimer une définitivement (exemple) puis rouvrir PowerShell :
```powershell
[Environment]::SetEnvironmentVariable("OPENAI_API_KEY", $null, "User")
```

### Étape 6 bis — Confirmer vous-même les réglages de facturation

Avant tout débat réel, vérifiez **vous-même** dans vos comptes :

- [ ] claude.ai → réglages d'utilisation/facturation : l'usage supplémentaire payant (« extra usage ») est **désactivé** ;
- [ ] ChatGPT / Codex : aucun crédit Codex acheté, aucune **recharge automatique** active.

Puis créez le fichier `billing-ok.txt` à la racine du projet, avec une phrase datée, par exemple :
```powershell
Set-Content -Encoding utf8 billing-ok.txt "Vérifié le 2026-12-09 : extra usage désactivé, pas de crédits Codex."
```
Sans ce fichier (ou s'il est vide), `--mode real` refuse de démarrer et `--check` affiche `[REFUS] billing`.

**Important :** ce fichier est une **confirmation manuelle**, pas une preuve technique. Le programme ne peut pas lire
vos réglages de facturation ; il vérifie seulement que vous avez déclaré les avoir contrôlés. Le fichier est ignoré par git.

### Étape 7 — Récupérer le projet et lancer les tests

1. Décompressez `ai-collab-hub.zip`, par exemple dans `C:\Users\<vous>\Documents\ai-collab-hub`.
2. Dans PowerShell :
   ```powershell
   cd $HOME\Documents\ai-collab-hub
   python -m unittest discover -s tests -t . -v
   ```
   Attendu : `OK` (aucun appel réel, aucune consommation).

### Étape 8 — Débat simulé

```powershell
python poc_debate.py
```
Crée `debates\debate-...-mock.json` avec 3 réponses factices.

### Étape 9 — Vérifications réelles sans appeler de modèle

```powershell
python poc_debate.py --check
```
Vérifie : CLI trouvés, connexion par abonnement, variables interdites absentes. **Aucun prompt n'est envoyé.**
Code de sortie 0 = prêt, 2 = refus (le message dit quoi corriger).

### Étape 10 — Premier débat réel

```powershell
python poc_debate.py --mode real
```
Le programme refait les vérifications, demande confirmation (`oui`), puis lance les 3 tours.
Chaque tour peut prendre une à plusieurs minutes. Le résultat s'affiche et est enregistré dans `debates\`.

Options utiles : `--timeout 600` (délai par tour), `--question "..."`, `--codex-model ...`, `--claude-model ...`.

---

## Sécurité et facturation : ce que fait le programme

- **Refus en cas de doute** : variable sensible présente, connexion non reconnue comme abonnement, sortie illisible → pas de débat.
- **Vérification de l'authentification avant tout appel** : `claude auth status --json` et `codex login status`.
- **Aucun outil pour Claude** : `--tools ""`, aucun MCP (`--strict-mcp-config` + config vide), aucun réglage
  utilisateur/projet (`--setting-sources ""`), `--safe-mode` (pas de CLAUDE.md, hooks, plugins, skills),
  `--disable-slash-commands`, `--no-session-persistence`, `--permission-mode dontAsk`. `--bare` n'est **pas** utilisé
  (il impose une clé API).
- **Codex en lecture seule et sans outils** : `--sandbox read-only`, `--ignore-user-config` (ignore vos MCP/profils/apps),
  `--ignore-rules`, `approval_policy=never`, `web_search=disabled`, `project_doc_max_bytes=0` (aucun AGENTS.md),
  `skills.bundled.enabled=false`, `--ephemeral`, et `--disable` (option officielle) pour le shell, le navigateur,
  l'ordinateur, les images, les plugins, les apps et les sous-agents. Refus préalable si un `AGENTS.md` global
  (dans `CODEX_HOME`) ou au-dessus du dossier de travail existe. Les identifiants ne sont **jamais copiés**.
- **Sortie stricte** : ligne JSON illisible, événement inconnu ou code de retour non nul → réponse refusée.
- **Taille de sortie limitée pendant la lecture** (stdout + stderr, 5 Mo) : au-delà, le processus est arrêté.
- **Arrêt de tous les descendants** : sous Windows, chaque CLI tourne dans un « Job Object » ; même si le processus
  principal est déjà terminé, ses enfants encore actifs sont arrêtés.
- **Audit de chaque réponse** : la réponse est rejetée si Claude annonce des outils/MCP actifs, une clé API, de
  l'usage supplémentaire, ou tente un appel d'outil ; si Codex produit une commande, une modification de fichier,
  un appel MCP ou une recherche web.
- **Prompts transmis par l'entrée standard**, jamais en argument (protection contre l'interprétation par `cmd.exe`).
- **Dossier de travail temporaire vide** pour chaque appel. Ce n'est **pas** une isolation complète (pas de bac à sable système).
- **Timeout** : arrêt du processus et de ses enfants (Job Object sous Windows, `taskkill /T /F` en secours).
- **Limite dure de 3 tours**, historique sauvegardé après chaque tour.
- Le champ `notional_cost_usd` du journal Claude est un coût **théorique** calculé par le CLI ; il n'est pas facturé avec un abonnement.
- Aucune tentative de contournement des quotas : si un quota est atteint, le débat s'arrête avec une erreur.

## Statut des tests (honnête)

- Tests unitaires : exécutés et réussis **dans l'environnement Linux de Claude**, pas sur votre PC Windows.
- Appel réel de Claude Code : vérifié dans l'environnement de Claude (Linux, Claude Code 2.1.340) — les options
  ci-dessus sont acceptées et l'audit passe. **Non testé sous Windows.**
- Codex CLI : **non installé dans l'environnement de Claude, donc jamais exécuté réellement**. Le format de sortie
  est implémenté d'après la documentation officielle ; à valider sur votre PC.
- Critères restant à valider sur votre PC : CLI reconnues sous Windows, réponses réelles des deux fournisseurs, débat réel complet.

### Mise à jour du 9 décembre 2026 : premier passage sous Windows 11

Sur le PC de lerelag (Windows 11, Python 3.14, Node 24, Claude Code 2.1.337, codex-cli 0.175.0, installés via `npm install -g`) :

- `python -m unittest discover -s tests -t . -v` : 36 tests, **OK**.
- `python poc_debate.py` (mock) : OK.
- `python poc_debate.py --check` : **OK** pour les deux (`Logged in using ChatGPT` ; Claude `authMethod: claude.ai`, `subscriptionType: pro`).
- `python poc_debate.py --mode real --yes` : **débat réel complet en 3 tours réussi** (environ 1 minute).

Points constatés :
- Envoyer `oui` par un tube PowerShell (`"oui" | python ...`) ne passe pas la confirmation : utiliser `--yes` ou répondre au clavier.
- Une fenêtre PowerShell ouverte en administrateur peut ne pas trouver `claude` / `codex` installés par npm pour l'utilisateur : utiliser une fenêtre normale.
- Lancé depuis une session Claude Code, `--check` refuse à cause de variables héritées (`ANTHROPIC_BASE_URL`, `CLAUDE_CODE_*`) : c'est le comportement voulu.

Les tests Windows ciblés demandés en revue (espaces, accents, arguments vides, arrêt des processus enfants) ne sont pas encore écrits.
