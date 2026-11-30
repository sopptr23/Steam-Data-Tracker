// Talks to the Python API. Every call goes to /api/..., which Vite passes on to the API while
// developing. Errors come back as ApiError with the API's own message, ready to show.
import type {
  Check,
  CheckRequest,
  CheckRow,
  Actuals,
  GameSummary,
  GroupCard,
  GroupPage,
  SaveGroupRequest,
  SteamTag,
  JobStatus,
} from "./types";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

// Pulls a readable message out of an error response. FastAPI sends either
// {"detail": "message"} or, for bad input, {"detail": [{"msg": "..."}]}.
async function errorMessage(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) return body.detail.map((d: { msg: string }) => d.msg).join(", ");
  } catch {
    // The body wasn't JSON, so fall back to the status text.
  }
  return response.statusText || `Request failed (${response.status})`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!response.ok) throw new ApiError(await errorMessage(response), response.status);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const groupPath = (slug: string) => `/api/groups/${encodeURIComponent(slug)}`;

export const api = {
  groups: () => request<GroupCard[]>("/api/groups"),
  search: (query: string, signal?: AbortSignal) =>
    request<GameSummary[]>(`/api/search?q=${encodeURIComponent(query)}`, { signal }),
  games: (appIds: number[]) => request<GameSummary[]>(`/api/games?ids=${appIds.join(",")}`),
  saveGroup: (body: SaveGroupRequest) =>
    request<{ slug: string }>("/api/groups", { method: "POST", body: JSON.stringify(body) }),
  group: (slug: string) => request<GroupPage>(groupPath(slug)),
  deleteGroup: (slug: string) => request<void>(groupPath(slug), { method: "DELETE" }),
  exportUrl: (slug: string) => `${groupPath(slug)}/export.csv`,
  jobs: () => request<JobStatus>("/api/jobs"),
  tags: () => request<SteamTag[]>("/api/tags"),
  checks: () => request<CheckRow[]>("/api/checks"),
  check: (id: number) => request<Check>(`/api/checks/${id}`),
  startCheck: (body: CheckRequest) =>
    request<{ check_id: number }>("/api/checks", { method: "POST", body: JSON.stringify(body) }),
  actuals: (id: number) => request<Actuals>(`/api/checks/${id}/actuals`),
  deleteCheck: (id: number) => request<void>(`/api/checks/${id}`, { method: "DELETE" }),
};
