"""Fournisseur simulé : aucune IA, aucun réseau, aucun coût.

Sert aux tests et à vérifier l'orchestration du débat.
"""

from __future__ import annotations

from .base import Provider, ProviderCancelledError, Reply


class MockProvider(Provider):
    name = "mock"

    def __init__(self, label: str):
        self.label = label
        self.calls: list[dict] = []

    def preflight(self) -> dict:
        return {"provider": self.name, "label": self.label, "billing": "aucune (simulation)"}

    def generate(self, system_prompt: str, prompt: str) -> Reply:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise ProviderCancelledError("Arrêt demandé.")
        self.calls.append({"system_prompt": system_prompt, "prompt": prompt})
        n = len(self.calls)
        text = (
            f"[Réponse simulée de {self.label}, appel n°{n}] "
            f"J'ai reçu un prompt de {len(prompt)} caractères."
        )
        return Reply(text=text, meta={"provider": self.name, "call": n})
