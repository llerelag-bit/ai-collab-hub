import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Agent, Debate, Decision, Message, Project, Status } from "./api";

const EXAMPLES = [
  "Quelle architecture choisir pour une appli web de prise de notes collaborative, avec un budget de 0 € ?",
  "Comment organiser 3 mois d'apprentissage pour devenir développeur React junior ?",
  "Quels sont les risques d'une app qui fait dialoguer deux IA, et comment les limiter ?",
];

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

const NAMES: Record<string, string> = { chatgpt: "ChatGPT", claude: "Claude", user: "Toi", system: "Hub" };
const STATUS_LABEL: Record<Debate["status"], string> = {
  running: "en cours", stopping: "arrêt en cours", completed: "terminé", stopped: "arrêté", failed: "échec",
};

function time(iso: string) {
  return new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

export default function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [current, setCurrent] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refreshStatus = useCallback(async () => {
    setStatusLoading(true);
    try { setStatus(await api.status()); } catch (e) { setError(String((e as Error).message)); }
    finally { setStatusLoading(false); }
  }, []);

  const refreshProjects = useCallback(async () => {
    const list = await api.projects();
    setProjects(list);
    return list;
  }, []);

  useEffect(() => {
    refreshStatus();
    refreshProjects().then((list) => { if (list.length) setCurrent(list[0].id); });
  }, [refreshStatus, refreshProjects]);

  return (
    <div className="layout">
      <Sidebar
        projects={projects}
        current={current}
        onSelect={setCurrent}
        onCreate={async (name, mode) => {
          try {
            const p = await api.createProject(name, mode);
            await refreshProjects();
            setCurrent(p.id);
          } catch (e) { setError((e as Error).message); }
        }}
        status={status}
        statusLoading={statusLoading}
        onRefreshStatus={refreshStatus}
      />
      <main className="main">
        {error && <div className="toast" onClick={() => setError(null)}>{error}<span>×</span></div>}
        {current ? (
          <ProjectView key={current} projectId={current} status={status} onError={setError}
            onDeleted={async () => {
              const list = await refreshProjects();
              setCurrent(list.length ? list[0].id : null);
            }} />
        ) : (
          <div className="empty">
            <h1>ai-collab-hub</h1>
            <p>Crée un projet à gauche pour faire discuter ChatGPT et Claude.</p>
          </div>
        )}
      </main>
    </div>
  );
}

/* ------------------------------------------------------------------ barre latérale */

function Sidebar(props: {
  projects: Project[]; current: number | null; onSelect: (id: number) => void;
  onCreate: (name: string, mode: "mock" | "real") => void;
  status: Status | null; statusLoading: boolean; onRefreshStatus: () => void;
}) {
  const [name, setName] = useState("");
  const [mode, setMode] = useState<"mock" | "real">("mock");
  const { status } = props;
  return (
    <aside className="sidebar">
      <div className="brand"><span className="logo">◆</span> ai-collab-hub</div>

      <form className="new-project" onSubmit={(e) => {
        e.preventDefault();
        if (name.trim()) { props.onCreate(name.trim(), mode); setName(""); }
      }}>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nouveau projet…" />
        <div className="row">
          <select value={mode} onChange={(e) => setMode(e.target.value as "mock" | "real")}>
            <option value="mock">Simulation (gratuit)</option>
            <option value="real">Réel (abonnements)</option>
          </select>
          <button type="submit" className="primary">Créer</button>
        </div>
      </form>

      <nav className="project-list">
        {props.projects.map((p) => (
          <button key={p.id} className={"project-item" + (p.id === props.current ? " active" : "")}
            onClick={() => props.onSelect(p.id)}>
            <span className="project-name">{p.name}</span>
            <span className={"tag " + p.mode}>{p.mode === "real" ? "réel" : "simulation"}</span>
          </button>
        ))}
        {!props.projects.length && <p className="muted small">Aucun projet pour l'instant.</p>}
      </nav>

      <section className="status">
        <div className="status-head">
          <span>État des IA</span>
          <button className="ghost small" onClick={props.onRefreshStatus} disabled={props.statusLoading}>
            {props.statusLoading ? "…" : "Vérifier"}
          </button>
        </div>
        {status ? (
          <>
            {(Object.keys(status.providers) as Agent[]).map((a) => (
              <div key={a} className="status-line" title={status.providers[a].error ?? ""}>
                <span className={"dot " + (status.providers[a].ok ? "ok" : "ko")} />
                <span className={"agent-name " + a}>{status.agents[a]}</span>
                <span className="muted small">{status.providers[a].ok ? "connecté" : "non prêt"}</span>
              </div>
            ))}
            <div className="status-line" title={status.billing.error ?? ""}>
              <span className={"dot " + (status.billing.ok ? "ok" : "ko")} />
              <span>Facturation</span>
              <span className="muted small">{status.billing.ok ? "confirmée" : "billing-ok.txt manquant"}</span>
            </div>
          </>
        ) : <p className="muted small">Vérification…</p>}
      </section>
    </aside>
  );
}

/* ------------------------------------------------------------------ vue projet */

function ProjectView({ projectId, status, onError, onDeleted }: {
  projectId: number; status: Status | null; onError: (e: string) => void; onDeleted: () => void;
}) {
  const [project, setProject] = useState<Project | null>(null);
  const [seed, setSeed] = useState<{ text: string; n: number }>({ text: "", n: 0 });
  const [messages, setMessages] = useState<Message[]>([]);
  const [debates, setDebates] = useState<Debate[]>([]);
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const feedRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let source: EventSource | null = null;
    let cancelled = false;
    api.project(projectId).then((d) => {
      if (cancelled) return;
      setProject(d.project); setMessages(d.messages); setDebates(d.debates); setDecisions(d.decisions);
      const after = d.messages.length ? d.messages[d.messages.length - 1].id : 0;
      source = new EventSource(`/api/projects/${projectId}/stream?after=${after}`);
      source.addEventListener("message", (ev) => {
        const m: Message = JSON.parse((ev as MessageEvent).data);
        setMessages((prev) => (prev.some((x) => x.id === m.id) ? prev : [...prev, m]));
      });
      source.addEventListener("debate", (ev) => {
        const deb: Debate = JSON.parse((ev as MessageEvent).data);
        setDebates((prev) => {
          const i = prev.findIndex((x) => x.id === deb.id);
          if (i < 0) return [...prev, deb];
          const copy = prev.slice(); copy[i] = deb; return copy;
        });
      });
    }).catch((e) => onError((e as Error).message));
    return () => { cancelled = true; source?.close(); };
  }, [projectId, onError]);

  useEffect(() => {
    feedRef.current?.scrollTo({ top: feedRef.current.scrollHeight, behavior: "smooth" });
  }, [messages.length]);

  const active = useMemo(() => debates.find((d) => d.status === "running" || d.status === "stopping"), [debates]);
  const waitingFor = useMemo(() => {
    if (!active || active.status !== "running") return null;
    const done = messages.filter((m) => m.debate_id === active.id && (m.author === "chatgpt" || m.author === "claude")).length;
    if (done >= active.max_turns) return null;
    const turn = done + 1;
    const last = messages.filter((m) => m.debate_id === active.id).at(-1);
    return {
      agent: turn % 2 === 1 ? active.agent_a : active.agent_b, turn, max: active.max_turns,
      since: last ? new Date(last.created_at).getTime() : Date.now(),
    };
  }, [active, messages]);
  const now = useNow(!!waitingFor);

  if (!project) return <div className="empty"><p className="muted">Chargement…</p></div>;

  const decided = new Set(decisions.map((d) => d.message_id));

  return (
    <div className="project">
      <header className="project-head">
        <div>
          <h2>{project.name}</h2>
          <span className={"tag " + project.mode}>{project.mode === "real" ? "réel : utilise tes abonnements" : "simulation : aucune IA appelée"}</span>
        </div>
        <div className="head-actions">
          {active ? (
            <div className="live">
              <span className="pulse" /> Débat {STATUS_LABEL[active.status]}
              <button className="danger" disabled={active.status === "stopping"}
                onClick={() => api.stopDebate(active.id).catch((e) => onError(e.message))}>Arrêter</button>
            </div>
          ) : (
            <>
              <a className={"button ghost small" + (messages.length ? "" : " disabled")} href={api.exportUrl(projectId)}
                download title="Télécharger toute la conversation en Markdown">Exporter</a>
              <button className="ghost small" title="Supprimer ce projet et son historique"
                onClick={() => {
                  if (confirm(`Supprimer « ${project.name} » et tout son historique ? C'est définitif.`)) {
                    api.deleteProject(projectId).then(onDeleted).catch((e) => onError(e.message));
                  }
                }}>Supprimer</button>
            </>
          )}
        </div>
      </header>

      <div className="columns">
        <section className="feed" ref={feedRef}>
          {!messages.length && (
            <div className="empty small-empty">
              <p>Pose une question en bas et lance le débat.</p>
              <p className="muted small">Les IA se répondent à tour de rôle (6 tours maximum). Tu peux intervenir à tout moment.</p>
              <div className="examples">
                {EXAMPLES.map((q) => (
                  <button key={q} className="example" onClick={() => setSeed((s) => ({ text: q, n: s.n + 1 }))}>{q}</button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <MessageBubble key={m.id} m={m} decided={decided.has(m.id)}
              onDecide={() => api.addDecision(projectId, m.content, m.id)
                .then((d) => setDecisions((prev) => [...prev, d])).catch((e) => onError(e.message))} />
          ))}
          {waitingFor && (
            <div className={"bubble typing " + waitingFor.agent}>
              <div className="bubble-head"><span className={"agent-name " + waitingFor.agent}>{NAMES[waitingFor.agent]}</span>
                <span className="muted small">tour {waitingFor.turn}/{waitingFor.max}</span>
                <span className="muted small">réfléchit depuis {Math.max(0, Math.round((now - waitingFor.since) / 1000))} s</span></div>
              <div className="dots"><span /><span /><span /></div>
            </div>
          )}
        </section>

        <aside className="decisions">
          <h3>Décisions validées</h3>
          {!decisions.length && <p className="muted small">Clique sur « Valider » sous une réponse pour la garder ici.</p>}
          {decisions.map((d) => (
            <div key={d.id} className="decision">
              <p>{d.content.length > 400 ? d.content.slice(0, 400) + "…" : d.content}</p>
              <div className="decision-foot">
                <span className="muted small">{time(d.created_at)}</span>
                <button className="ghost small" onClick={() => api.deleteDecision(d.id)
                  .then(() => setDecisions((prev) => prev.filter((x) => x.id !== d.id))).catch((e) => onError(e.message))}>Retirer</button>
              </div>
            </div>
          ))}
          <h3 className="history-title">Historique des débats</h3>
          {debates.slice().reverse().map((d) => (
            <div key={d.id} className="history-item">
              <span className={"tag status-" + d.status}>{STATUS_LABEL[d.status]}</span>
              <span className="small">{d.question.length > 70 ? d.question.slice(0, 70) + "…" : d.question}</span>
            </div>
          ))}
        </aside>
      </div>

      <Composer projectId={projectId} active={active} realReady={project.mode === "mock" || !!status?.real_ready}
        status={status} onError={onError} seed={seed} />
    </div>
  );
}

function MessageBubble({ m, decided, onDecide }: { m: Message; decided: boolean; onDecide: () => void }) {
  if (m.author === "system") return <div className="system-note">{m.content}</div>;
  return (
    <div className={"bubble " + m.author}>
      <div className="bubble-head">
        <span className={"agent-name " + m.author}>{NAMES[m.author]}</span>
        {m.turn && <span className="muted small">tour {m.turn}</span>}
        {m.duration_s != null && <span className="muted small">{m.duration_s} s</span>}
        <span className="muted small">{time(m.created_at)}</span>
      </div>
      {m.author === "user" ? (
        <div className="bubble-body plain">{m.content}</div>
      ) : (
        <div className="bubble-body md">
          <ReactMarkdown remarkPlugins={[remarkGfm]}
            components={{ a: ({ node: _n, ...props }) => <a {...props} target="_blank" rel="noreferrer noopener" /> }}>
            {m.content}
          </ReactMarkdown>
        </div>
      )}
      {(m.author === "chatgpt" || m.author === "claude") && (
        <div className="bubble-foot">
          <button className="ghost small" disabled={decided} onClick={onDecide}>{decided ? "✓ Validé" : "Valider comme décision"}</button>
          <button className="ghost small" onClick={() => navigator.clipboard?.writeText(m.content)}>Copier</button>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ zone de saisie */

function Composer({ projectId, active, realReady, status, onError, seed }: {
  projectId: number; active?: Debate; realReady: boolean; status: Status | null; onError: (e: string) => void;
  seed: { text: string; n: number };
}) {
  const [text, setText] = useState("");
  useEffect(() => { if (seed.n) setText(seed.text); }, [seed]);
  const [agentA, setAgentA] = useState<Agent>("chatgpt");
  const [agentB, setAgentB] = useState<Agent>("claude");
  const [turns, setTurns] = useState(4);
  const [busy, setBusy] = useState(false);
  const max = status?.max_turns ?? 6;

  const submit = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      if (active) await api.send(projectId, text.trim());
      else await api.startDebate(projectId, text.trim(), agentA, agentB, turns);
      setText("");
    } catch (e) { onError((e as Error).message); }
    finally { setBusy(false); }
  };

  return (
    <footer className="composer">
      {!active && (
        <div className="debate-options">
          <label>Commence<select value={agentA} onChange={(e) => setAgentA(e.target.value as Agent)}>
            <option value="chatgpt">ChatGPT</option><option value="claude">Claude</option></select></label>
          <span className="muted">puis</span>
          <label><select value={agentB} onChange={(e) => setAgentB(e.target.value as Agent)}>
            <option value="claude">Claude</option><option value="chatgpt">ChatGPT</option></select></label>
          <label>Tours<input type="number" min={1} max={max} value={turns}
            onChange={(e) => setTurns(Math.max(1, Math.min(max, Number(e.target.value) || 1)))} /></label>
          {!realReady && <span className="warn small">Mode réel pas prêt : vérifie l'état des IA à gauche.</span>}
        </div>
      )}
      <div className="composer-row">
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2}
          placeholder={active ? "Intervenir dans le débat en cours (pris en compte au prochain tour)…" : "Pose ta question ou le sujet du débat…"}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit(); }} />
        <button className="primary big" onClick={submit} disabled={busy || !text.trim() || (!active && !realReady)}>
          {active ? "Intervenir" : "Lancer le débat"}
        </button>
      </div>
      <p className="muted small hint">Ctrl + Entrée pour envoyer · usage local uniquement</p>
    </footer>
  );
}
