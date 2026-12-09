"""API du Hub (FastAPI). Usage LOCAL uniquement : écoute sur 127.0.0.1.

Lancement (depuis la racine du projet) :
    python -m uvicorn --factory hub.backend.app:create_app --host 127.0.0.1 --port 8642
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlmodel import Session, select

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from poc_debate import BILLING_CONFIRMATION_FILE, check_billing_confirmation  # noqa: E402
from providers import ProviderError  # noqa: E402

from .db import DEFAULT_DB_PATH, Debate, Decision, Message, Project, make_engine  # noqa: E402
from .orchestrator import AGENTS, MAX_TURNS_LIMIT, DebateManager, default_provider_factory  # noqa: E402

FRONTEND_DIST = os.path.join(ROOT, "hub", "frontend", "dist")


# --------------------------------------------------------------------------- schémas
class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: str = Field(default="mock", pattern="^(mock|real)$")


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)


class DebateIn(BaseModel):
    question: str = Field(min_length=1, max_length=20_000)
    agent_a: str = "chatgpt"
    agent_b: str = "claude"
    max_turns: int = Field(default=4, ge=1, le=MAX_TURNS_LIMIT)


class DecisionIn(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)
    message_id: int | None = None


# --------------------------------------------------------------------------- application
def create_app(db_path: str = DEFAULT_DB_PATH, provider_factory=None, billing_file: str = BILLING_CONFIRMATION_FILE) -> FastAPI:
    engine = make_engine(db_path)
    factory = provider_factory or default_provider_factory
    manager = DebateManager(engine, factory, billing_check=lambda: check_billing_confirmation(billing_file))
    pool = ThreadPoolExecutor(max_workers=4)

    # Débats restés « en cours » après un arrêt brutal du serveur : on les clôt.
    with Session(engine) as s:
        for d in s.exec(select(Debate).where(Debate.status.in_(("running", "stopping")))).all():
            d.status, d.error = "failed", "Serveur arrêté pendant le débat."
            s.add(d)
        s.commit()

    app = FastAPI(title="ai-collab-hub", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.engine, app.state.manager = engine, manager

    def get_project(s: Session, project_id: int) -> Project:
        p = s.get(Project, project_id)
        if not p:
            raise HTTPException(404, "Projet introuvable.")
        return p

    # -- état des fournisseurs --------------------------------------------
    @app.get("/api/status")
    async def status():
        def check():
            out = {"agents": AGENTS, "max_turns": MAX_TURNS_LIMIT, "providers": {}, "billing": {}}
            try:
                out["billing"] = {"ok": True, **check_billing_confirmation(billing_file)}
            except ProviderError as exc:
                out["billing"] = {"ok": False, "error": str(exc)}
            for agent in AGENTS:
                try:
                    info = factory(agent, "real").preflight()
                    out["providers"][agent] = {"ok": True, "info": {k: str(v) for k, v in info.items()}}
                except ProviderError as exc:
                    out["providers"][agent] = {"ok": False, "error": str(exc)}
            out["real_ready"] = out["billing"]["ok"] and all(p["ok"] for p in out["providers"].values())
            return out
        return await asyncio.get_running_loop().run_in_executor(pool, check)

    # -- projets ------------------------------------------------------------
    @app.get("/api/projects")
    def list_projects():
        with Session(engine) as s:
            projects = s.exec(select(Project).order_by(Project.id.desc())).all()
            return [p.model_dump() for p in projects]

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectIn):
        with Session(engine) as s:
            p = Project(name=body.name.strip(), mode=body.mode)
            s.add(p)
            s.commit()
            s.refresh(p)
            return p.model_dump()

    @app.get("/api/projects/{project_id}")
    def project_detail(project_id: int):
        with Session(engine) as s:
            p = get_project(s, project_id)
            return {
                "project": p.model_dump(),
                "messages": [m.model_dump() for m in s.exec(
                    select(Message).where(Message.project_id == project_id).order_by(Message.id)).all()],
                "debates": [d.model_dump() for d in s.exec(
                    select(Debate).where(Debate.project_id == project_id).order_by(Debate.id)).all()],
                "decisions": [d.model_dump() for d in s.exec(
                    select(Decision).where(Decision.project_id == project_id).order_by(Decision.id)).all()],
            }

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: int):
        with Session(engine) as s:
            p = get_project(s, project_id)
            if s.exec(select(Debate).where(Debate.project_id == project_id,
                                           Debate.status.in_(("running", "stopping")))).first():
                raise HTTPException(409, "Arrête d'abord le débat en cours.")
            for model in (Decision, Message, Debate):
                for row in s.exec(select(model).where(model.project_id == project_id)).all():
                    s.delete(row)
                s.flush()
            s.delete(p)
            s.commit()
            return {"ok": True}

    @app.get("/api/projects/{project_id}/export.md")
    def export_markdown(project_id: int):
        names = {"user": "lerelag", "system": "Hub", **AGENTS}
        with Session(engine) as s:
            p = get_project(s, project_id)
            msgs = s.exec(select(Message).where(Message.project_id == project_id).order_by(Message.id)).all()
            decisions = s.exec(select(Decision).where(Decision.project_id == project_id).order_by(Decision.id)).all()
        lines = [f"# {p.name}", "", f"_Mode : {'réel' if p.mode == 'real' else 'simulation'} · exporté depuis ai-collab-hub_", ""]
        if decisions:
            lines += ["## Décisions validées", ""] + [f"- {d.content.strip()}" for d in decisions] + [""]
        lines += ["## Conversation", ""]
        current_debate = None
        for m in msgs:
            if m.debate_id != current_debate and m.debate_id is not None:
                current_debate = m.debate_id
                lines += ["---", ""]
            if m.author == "system":
                lines += [f"> _{m.content}_", ""]
                continue
            turn = f" — tour {m.turn}" if m.turn else ""
            lines += [f"### {names.get(m.author, m.author)}{turn}", "", m.content.strip(), ""]
        safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in p.name)[:60] or "projet"
        return Response("\n".join(lines), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{safe}.md"'})

    # -- messages (intervention de l'utilisateur) ---------------------------
    @app.post("/api/projects/{project_id}/messages", status_code=201)
    def post_message(project_id: int, body: MessageIn):
        with Session(engine) as s:
            get_project(s, project_id)
            running = s.exec(select(Debate).where(Debate.project_id == project_id,
                                                  Debate.status == "running")).first()
            m = Message(project_id=project_id, debate_id=running.id if running else None,
                        author="user", content=body.content.strip())
            s.add(m)
            s.commit()
            s.refresh(m)
            return m.model_dump()

    # -- débats -------------------------------------------------------------
    @app.post("/api/projects/{project_id}/debates", status_code=201)
    def start_debate(project_id: int, body: DebateIn):
        with Session(engine) as s:
            p = get_project(s, project_id)
            mode = p.mode
        try:
            d = manager.start(project_id, body.question, body.agent_a, body.agent_b, body.max_turns, mode)
        except ProviderError as exc:
            raise HTTPException(409, str(exc))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return d.model_dump()

    @app.post("/api/debates/{debate_id}/stop")
    def stop_debate(debate_id: int):
        if not manager.stop(debate_id):
            raise HTTPException(409, "Ce débat n'est pas en cours.")
        return {"ok": True}

    # -- décisions ----------------------------------------------------------
    @app.post("/api/projects/{project_id}/decisions", status_code=201)
    def add_decision(project_id: int, body: DecisionIn):
        with Session(engine) as s:
            get_project(s, project_id)
            if body.message_id is not None:
                m = s.get(Message, body.message_id)
                if not m or m.project_id != project_id:
                    raise HTTPException(404, "Message introuvable dans ce projet.")
            d = Decision(project_id=project_id, message_id=body.message_id, content=body.content.strip())
            s.add(d)
            s.commit()
            s.refresh(d)
            return d.model_dump()

    @app.delete("/api/decisions/{decision_id}")
    def delete_decision(decision_id: int):
        with Session(engine) as s:
            d = s.get(Decision, decision_id)
            if not d:
                raise HTTPException(404, "Décision introuvable.")
            s.delete(d)
            s.commit()
            return {"ok": True}

    # -- flux en direct (SSE) -----------------------------------------------
    @app.get("/api/projects/{project_id}/stream")
    async def stream(project_id: int, request: Request, after: int = 0):
        with Session(engine) as s:
            get_project(s, project_id)

        async def events():
            last_id = after
            last_status: dict[int, str] = {}
            idle = 0
            while not await request.is_disconnected():
                with Session(engine) as s:
                    msgs = s.exec(select(Message).where(Message.project_id == project_id,
                                                        Message.id > last_id).order_by(Message.id)).all()
                    debates = s.exec(select(Debate).where(Debate.project_id == project_id)).all()
                for m in msgs:
                    last_id = m.id
                    yield f"event: message\ndata: {json.dumps(m.model_dump(), ensure_ascii=False)}\n\n"
                for d in debates:
                    if last_status.get(d.id) != d.status:
                        last_status[d.id] = d.status
                        yield f"event: debate\ndata: {json.dumps(d.model_dump(), ensure_ascii=False)}\n\n"
                idle += 1
                if idle % 30 == 0:
                    yield ": ping\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # -- interface compilée -------------------------------------------------
    if os.path.isdir(FRONTEND_DIST):
        app.mount("/assets", StaticFiles(directory=os.path.join(FRONTEND_DIST, "assets")), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            return FileResponse(os.path.join(FRONTEND_DIST, "index.html"))

    return app
