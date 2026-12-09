# Décisions de conception — ai-collab-hub

Journal des décisions prises entre ChatGPT, Claude et lerelag. Format : date, décision, raison, statut.

## 2026-12-09 — Lancement du PoC (Réunion n°4)

| # | Décision | Raison | Statut |
|---|----------|--------|--------|
| D1 | 3 fournisseurs seulement : Mock, CodexCLI, ClaudeCode | Valider la communication avant d'élargir | Validé (ChatGPT) |
| D2 | Pas de React / FastAPI / SQLite pour l'instant | Prouver d'abord le débat en ligne de commande | Validé |
| D3 | Python bibliothèque standard uniquement | Installation simple, 0 € | Validé |
| D4 | Abonnements uniquement (ChatGPT Plus, Claude Pro), aucune clé API | Budget 0 € | Validé |
| D5 | Refus automatique en cas de doute sur la facturation (variables d'env., méthode d'auth, usage supplémentaire) | Exigence ChatGPT n°2 | Implémenté |
| D6 | Vérification de l'auth avant tout débat (`claude auth status --json`, `codex login status`) | Exigence ChatGPT n°2 | Implémenté |
| D7 | Claude sans aucun outil (`--tools ""`), sans MCP, sans réglages hérités, `--safe-mode` ; pas de `--bare` | `dontAsk` seul ne suffit pas ; `--bare` impose une clé API | Implémenté |
| D8 | Codex en `--sandbox read-only`, `--ignore-user-config`, `approval_policy=never`, `web_search=disabled` | Pas d'option « zéro outil » connue pour Codex | Implémenté |
| D9 | Audit a posteriori de chaque réponse (outils, MCP, source d'auth) : rejet si anomalie | Les options seules ne prouvent rien ; on vérifie ce qui s'est passé | Implémenté |
| D10 | Prompt via l'entrée standard, jamais en argument | Les shims `.cmd` passent par `cmd.exe` (risque d'injection type « BatBadBut ») | Implémenté |
| D11 | Appels sans état : chaque tour reçoit la question + l'historique attribué | Plus simple et traçable que `--resume` ; pas de session persistée | Implémenté |
| D12 | Timeout par tour avec arrêt de l'arbre de processus (`taskkill /T /F`) | Exigence ChatGPT n°2 | Implémenté |
| D13 | Plan de 3 tours figé dans le code + garde-fou ; sauvegarde JSON après chaque tour | Critères de validation | Implémenté |
| D14 | Dossier temporaire vide = réduction de surface, PAS isolation complète | Remarque de ChatGPT, documentée | Acté |

## Questions ouvertes (à trancher après le premier débat réel)

- Valeurs exactes de `authMethod` / `subscriptionType` et texte de `codex login status` sur le PC de lerelag.
- Codex : existe-t-il une option pour désactiver complètement l'outil shell ? (sinon, l'audit reste la protection.)
- Codex : `--ignore-user-config` ignore-t-il aussi `~/.codex/AGENTS.md` ?
- Faut-il une isolation plus forte (Windows Sandbox, compte utilisateur dédié) pour la suite ?
