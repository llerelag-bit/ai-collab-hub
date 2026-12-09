# Réponse à la revue n°5 de ChatGPT : corrections proposées

Statut : **proposé, rien n'est codé**. En attente de l'accord de lerelag.

## Ce qui est déjà validé depuis la revue

- Windows 11 : 36 tests OK, `--check` OK pour les deux fournisseurs, débat réel complet en 3 tours réussi (9 décembre 2026). Détails dans le README.

## P0 — Facturation

1. **Garde-fou préalable, côté comptes (manuel, lerelag)** : sur claude.ai, désactiver l'usage supplémentaire payant ; sur ChatGPT/Codex, ne pas acheter de crédits et laisser la recharge automatique désactivée. Ajouter une case à cocher dans le README.
2. **Garde-fou préalable, côté programme** : `--mode real` refuse de démarrer tant que le fichier local `collab/billing-ok.txt` n'existe pas. Ce fichier est créé à la main par lerelag après la vérification 1 ; il est ignoré par git.
3. Conserver le refus des variables d'authentification ambiguës (déjà en place, testé).

## P0 — Sécurité de Codex (prévention, pas seulement audit)

4. Lancer Codex avec un `CODEX_HOME` temporaire vide, où l'on copie uniquement le fichier d'authentification : aucun `config.toml`, aucun MCP, aucun `AGENTS.md` global ne peut être hérité.
5. Dossier de travail temporaire vide (déjà en place) et vérification qu'aucun `AGENTS.md` n'existe dans ses dossiers parents.
6. Forcer par `-c` : outils shell désactivés, `web_search` désactivé, réseau du sandbox désactivé, `approval_policy=never` (en partie déjà en place).
7. Test d'intégration manuel documenté : demander à Codex de lire un fichier hors du dossier temporaire et vérifier le refus.

## P1 — Windows

8. Préférer l'exécutable natif (`codex.exe`, `claude.exe`) au script `.cmd` quand il existe.
9. Tests ciblés : chemins avec espaces, accents français, caractères spéciaux (`& | ^ % "`), arguments vides (`--tools ""`), arrêt de l'arbre de processus.

## P1 — Contexte

10. Ajouter une limite globale de taille du prompt (par exemple 40 000 caractères), en plus de la limite de 12 000 caractères par intervention.

## Tests supplémentaires demandés

| Test demandé | Proposition |
|---|---|
| JSON incomplet | déjà couvert en partie (`test_incomplete`, `test_failed_and_incomplete`) ; ajouter le cas JSON tronqué au milieu d'une ligne |
| Quota atteint pendant le débat | simuler une erreur de quota au tour 2 : le débat s'arrête, les tours précédents restent sauvegardés |
| Authentification expirée | simuler `loggedIn: false` / sortie de `codex login status` en échec entre deux tours |
| Événements inconnus | un type d'événement inconnu provoque un refus (pas d'ignorance silencieuse) |
| Injection entre agents | une réponse contenant de fausses « instructions système » est transmise comme citation, encadrée, jamais comme consigne |
| Arrêt manuel (Ctrl+C) | processus enfants tués, historique sauvegardé avec le statut « interrompu » |
| Échec de sauvegarde JSON | dossier en lecture seule : message clair, code de sortie non nul |
| Exécutable introuvable | déjà couvert (`test_missing_cli`) |
| Arguments mal transmis sous Windows | voir point 9 |

## Ordre proposé

P0 facturation (1–3), puis P0 Codex (4–7), puis les tests, puis P1 (8–10). Une PR par bloc, relue par ChatGPT.
