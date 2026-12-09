"""ai-collab-hub — Preuve de concept : débat automatique ChatGPT <-> Claude en 3 tours.

Utilisation (voir README) :
    python poc_debate.py                 # débat simulé (mock), sans IA ni coût
    python poc_debate.py --check         # vérifications réelles SANS appeler de modèle
    python poc_debate.py --mode real     # vrai débat (vérifications + confirmation)

Déroulement fixe :
    Tour 1 : ChatGPT propose une solution.
    Tour 2 : Claude critique et améliore.
    Tour 3 : ChatGPT répond aux critiques et fait la synthèse.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from providers import (
    BillingSafetyError,
    ClaudeCodeProvider,
    CodexCLIProvider,
    MockProvider,
    Provider,
    ProviderError,
)

SCHEMA_VERSION = 2
MAX_TURNS = 3  # Limite dure : le débat ne peut pas dépasser 3 interventions.
MAX_CHARS_PER_TURN_IN_PROMPT = 12_000  # évite des prompts démesurés

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

# Confirmation MANUELLE de l'utilisateur (voir README, étape 6 bis). Ce fichier
# n'est PAS une preuve technique d'absence de facturation : il atteste
# seulement que l'utilisateur a vérifié lui-même, dans ses comptes, que les
# achats de crédits et l'usage supplémentaire payant sont désactivés. Il est
# ignoré par git (propre à chaque PC).
BILLING_CONFIRMATION_FILE = os.path.join(PROJECT_DIR, "billing-ok.txt")


def check_billing_confirmation(path: str) -> dict:
    """Refuse le mode réel tant que l'utilisateur n'a pas confirmé ses réglages de facturation."""
    try:
        with open(path, encoding="utf-8") as f:
            content = f.read().strip()
    except OSError:
        content = ""
    if not content:
        raise BillingSafetyError(
            f"Confirmation de facturation absente ({os.path.basename(path)}). Vérifiez vous-même "
            "que l'usage supplémentaire payant est désactivé sur claude.ai et qu'aucun crédit "
            "Codex ni recharge automatique n'est actif, puis créez ce fichier (voir README, "
            "étape 6 bis). C'est une confirmation manuelle, pas une preuve technique."
        )
    return {"billing_confirmation": "manuelle", "file": os.path.basename(path), "note": content[:200]}

DEFAULT_QUESTION = (
    "Comment concevoir un générateur automatique de vidéos documentaires musicales "
    "pour TikTok, sans dépenses supplémentaires, avec une qualité suffisamment élevée "
    "pour construire une véritable audience ?"
)

SYSTEM_PROMPT = (
    "Tu participes à un débat technique écrit entre deux assistants IA, ChatGPT et Claude, "
    "organisé par un étudiant développeur. Réponds en français, en texte uniquement. "
    "N'exécute aucune commande, ne lis ni n'écris aucun fichier, n'utilise aucun outil ni "
    "recherche web : réponds seulement à partir de tes connaissances. "
    "Sois concret, structuré et honnête sur les limites (droits d'auteur, coûts cachés, "
    "règles de la plateforme). Réponse de 600 mots maximum."
)


@dataclass(frozen=True)
class TurnSpec:
    speaker: str      # nom affiché et attribué dans l'historique
    seat: str         # "chatgpt" ou "claude" : quel fournisseur répond
    role: str         # rôle du tour
    instruction: str  # consigne spécifique


TURNS: tuple[TurnSpec, ...] = (
    TurnSpec("ChatGPT", "chatgpt", "proposition",
             "Tour 1 sur 3. Tu es ChatGPT. Propose une solution complète et réaliste à la question."),
    TurnSpec("Claude", "claude", "critique",
             "Tour 2 sur 3. Tu es Claude. Critique la proposition de ChatGPT ci-dessus : "
             "points forts, faiblesses, risques, puis propose des améliorations concrètes."),
    TurnSpec("ChatGPT", "chatgpt", "synthese",
             "Tour 3 sur 3 (dernier). Tu es ChatGPT. Réponds aux critiques de Claude, indique ce "
             "que tu acceptes ou refuses et pourquoi, puis rédige une synthèse finale avec un plan d'action."),
)
assert len(TURNS) == MAX_TURNS


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_prompt(question: str, history: list[dict], spec: TurnSpec) -> str:
    """Construit le prompt d'un tour : question + historique attribué + consigne."""
    parts = [f"QUESTION DU DÉBAT :\n{question}\n"]
    for turn in history:
        text = turn["text"]
        if len(text) > MAX_CHARS_PER_TURN_IN_PROMPT:
            text = text[:MAX_CHARS_PER_TURN_IN_PROMPT] + "\n[... tronqué ...]"
        parts.append(
            f"=== Intervention n°{turn['index']} — {turn['speaker']} ({turn['role']}) ===\n{text}\n"
        )
    parts.append(f"CONSIGNE :\n{spec.instruction}")
    return "\n".join(parts)


class Debate:
    def __init__(self, question: str, providers: dict[str, Provider], out_dir: str, mode: str):
        missing = {"chatgpt", "claude"} - providers.keys()
        if missing:
            raise ValueError(f"Fournisseurs manquants : {missing}")
        self.question = question
        self.providers = providers
        self.out_dir = out_dir
        self.mode = mode
        # Identifiant unique : deux débats lancés dans la même seconde ne se
        # marchent pas dessus. Le fichier est réservé en création exclusive.
        self.debate_id = str(uuid.uuid4())
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        os.makedirs(out_dir, exist_ok=True)
        self.path = os.path.join(out_dir, f"debate-{stamp}-{mode}-{self.debate_id}.json")
        with open(self.path, "x", encoding="utf-8"):
            pass
        self.log: dict = {
            "schema_version": SCHEMA_VERSION,
            "project": "ai-collab-hub",
            "debate_id": self.debate_id,
            "mode": mode,
            "question": question,
            "max_turns": MAX_TURNS,
            "started_at": now_iso(),
            "finished_at": None,
            "status": "in_progress",
            "error": None,
            "preflight": {},
            "turns": [],
        }

    def save(self) -> None:
        """Écriture atomique : fichier temporaire puis remplacement."""
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.log, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def preflight(self) -> None:
        for seat, provider in self.providers.items():
            self.log["preflight"][seat] = provider.preflight()
        self.save()

    def run(self, echo=print) -> dict:
        try:
            for index, spec in enumerate(TURNS, start=1):
                if len(self.log["turns"]) >= MAX_TURNS:  # garde-fou redondant
                    break
                provider = self.providers[spec.seat]
                prompt = build_prompt(self.question, self.log["turns"], spec)
                echo(f"\n>>> Tour {index}/{MAX_TURNS} : {spec.speaker} ({spec.role}) via {provider.name}...")
                # Revérifie connexion et facturation juste avant CHAQUE appel :
                # une session expirée ou une variable ajoutée en cours de route
                # arrête le débat avant l'envoi du prompt.
                recheck = provider.preflight()
                started = now_iso()
                t0 = time.monotonic()
                reply = provider.generate(SYSTEM_PROMPT, prompt)
                self.log["turns"].append({
                    "index": index,
                    "speaker": spec.speaker,
                    "provider": provider.name,
                    "role": spec.role,
                    "started_at": started,
                    "finished_at": now_iso(),
                    "duration_s": round(time.monotonic() - t0, 2),
                    "prompt_chars": len(prompt),
                    "text": reply.text,
                    "meta": reply.meta,
                    "preflight_before_call": recheck,
                })
                self.save()  # sauvegarde après chaque tour : rien n'est perdu en cas d'échec
                echo(reply.text)
            self.log["status"] = "completed"
        except BaseException as exc:  # inclut Ctrl+C
            self.log["status"] = "failed" if not isinstance(exc, KeyboardInterrupt) else "interrupted"
            self.log["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.log["finished_at"] = now_iso()
            self.save()
        return self.log


def make_providers(mode: str, timeout: float, codex_model: str | None, claude_model: str | None) -> dict[str, Provider]:
    if mode == "mock":
        return {"chatgpt": MockProvider("ChatGPT"), "claude": MockProvider("Claude")}
    return {
        "chatgpt": CodexCLIProvider(timeout=timeout, model=codex_model),
        "claude": ClaudeCodeProvider(timeout=timeout, model=claude_model),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Débat automatique ChatGPT <-> Claude (3 tours).")
    p.add_argument("--mode", choices=("mock", "real"), default="mock",
                   help="mock (défaut) = simulation ; real = vrais CLI Codex et Claude Code")
    p.add_argument("--check", action="store_true",
                   help="vérifie CLI, connexion et facturation SANS appeler de modèle, puis s'arrête")
    p.add_argument("--yes", action="store_true", help="ne pas demander de confirmation (mode real)")
    p.add_argument("--question", default=DEFAULT_QUESTION)
    p.add_argument("--timeout", type=float, default=300, help="délai max par tour, en secondes")
    p.add_argument("--out-dir", default=os.path.join(PROJECT_DIR, "debates"))
    p.add_argument("--billing-file", default=BILLING_CONFIRMATION_FILE,
                   help="fichier de confirmation manuelle de la facturation (mode real)")
    p.add_argument("--codex-model", default=None, help="modèle Codex (défaut : celui du CLI)")
    p.add_argument("--claude-model", default=None, help="modèle Claude (défaut : celui du CLI)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    # Évite les plantages d'affichage d'accents dans certaines consoles Windows.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    args = parse_args(argv)
    mode = "real" if args.check else args.mode
    providers = make_providers(mode, args.timeout, args.codex_model, args.claude_model)

    if args.check:
        ok = True
        try:
            info = check_billing_confirmation(args.billing_file)
            print(f"[OK]    {'billing':8} confirmation manuelle: {info}")
        except BillingSafetyError as exc:
            ok = False
            print(f"[REFUS] {'billing':8} confirmation manuelle: {exc}")
        for seat, provider in providers.items():
            try:
                info = provider.preflight()
                print(f"[OK]    {seat:8} {provider.name}: {info}")
            except ProviderError as exc:
                ok = False
                print(f"[REFUS] {seat:8} {provider.name}: {exc}")
        print("\nRésultat :", "prêt pour un vrai débat." if ok else "débat réel REFUSÉ tant que ces points ne sont pas corrigés.")
        return 0 if ok else 2

    debate = Debate(args.question, providers, args.out_dir, mode)
    try:
        if mode == "real":
            debate.log["preflight"]["billing"] = check_billing_confirmation(args.billing_file)
        debate.preflight()
    except ProviderError as exc:
        debate.log["status"] = "refused"
        debate.log["error"] = str(exc)
        debate.log["finished_at"] = now_iso()
        debate.save()
        print(f"REFUS avant tout appel de modèle : {exc}", file=sys.stderr)
        return 2

    if mode == "real" and not args.yes:
        answer = input(
            "Vérifications OK. Lancer le débat réel (3 appels, quotas de vos abonnements) ? [oui/non] "
        )
        if answer.strip().lower() not in ("o", "oui", "y", "yes"):
            debate.log["status"] = "cancelled"
            debate.log["finished_at"] = now_iso()
            debate.save()
            print("Annulé.")
            return 1

    try:
        debate.run()
    except BillingSafetyError as exc:
        print(f"\nARRÊT (facturation) : {exc}", file=sys.stderr)
        return 3
    except ProviderError as exc:
        print(f"\nARRÊT : {exc}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        print("\nInterrompu.", file=sys.stderr)
        return 130
    finally:
        print(f"\nHistorique : {debate.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
