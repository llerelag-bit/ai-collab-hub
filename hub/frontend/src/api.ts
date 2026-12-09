export type Agent = "chatgpt" | "claude";
export type Author = Agent | "user" | "system";

export interface Project { id: number; name: string; mode: "mock" | "real"; created_at: string }
export interface Message {
  id: number; project_id: number; debate_id: number | null; author: Author; content: string;
  turn: number | null; provider: string | null; duration_s: number | null; created_at: string;
}
export interface Debate {
  id: number; project_id: number; question: string; agent_a: Agent; agent_b: Agent; max_turns: number;
  mode: string; status: "running" | "stopping" | "completed" | "stopped" | "failed";
  error: string | null; created_at: string; finished_at: string | null;
}
export interface Decision { id: number; project_id: number; message_id: number | null; content: string; created_at: string }
export interface ProjectDetail { project: Project; messages: Message[]; debates: Debate[]; decisions: Decision[] }
export interface ProviderState { ok: boolean; error?: string; info?: Record<string, string> }
export interface Status {
  agents: Record<Agent, string>; max_turns: number; real_ready: boolean;
  billing: { ok: boolean; error?: string };
  providers: Record<Agent, ProviderState>;
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const data = await res.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch { /* corps non JSON */ }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  status: () => call<Status>("GET", "/api/status"),
  projects: () => call<Project[]>("GET", "/api/projects"),
  createProject: (name: string, mode: "mock" | "real") => call<Project>("POST", "/api/projects", { name, mode }),
  project: (id: number) => call<ProjectDetail>("GET", `/api/projects/${id}`),
  deleteProject: (id: number) => call<{ ok: boolean }>("DELETE", `/api/projects/${id}`),
  exportUrl: (id: number) => `/api/projects/${id}/export.md`,
  send: (id: number, content: string) => call<Message>("POST", `/api/projects/${id}/messages`, { content }),
  startDebate: (id: number, question: string, agent_a: Agent, agent_b: Agent, max_turns: number) =>
    call<Debate>("POST", `/api/projects/${id}/debates`, { question, agent_a, agent_b, max_turns }),
  stopDebate: (debateId: number) => call<{ ok: boolean }>("POST", `/api/debates/${debateId}/stop`),
  addDecision: (id: number, content: string, message_id?: number) =>
    call<Decision>("POST", `/api/projects/${id}/decisions`, { content, message_id }),
  deleteDecision: (id: number) => call<{ ok: boolean }>("DELETE", `/api/decisions/${id}`),
};
