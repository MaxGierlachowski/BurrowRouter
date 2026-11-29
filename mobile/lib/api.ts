import type { components } from './api-types';
import { cacheGet, cacheSet, getConnection } from './storage';

type S = components['schemas'];
export type Plan = S['Plan'];
export type Stop = S['Stop'];
export type VehicleStatus = S['VehicleStatus'];
export type PlanRequest = S['PlanRequest'];
export type PlanDiff = S['PlanDiff'];
export type LiveState = S['LiveState'];
export type Charger = S['Charger'];
export type Availability = S['Availability'];
export type NamedPoint = S['NamedPoint'];
export type ProviderStatus = S['ProviderStatus'];
export type MapsLinks = S['MapsLinks'];
export type ChargerDetail = S['ChargerDetail'];
export type Preferences = S['Preferences'];

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number | null,
  ) {
    super(message);
  }
  get offline(): boolean {
    return this.status === null;
  }
}

async function request<T>(path: string, init: RequestInit = {}, timeoutMs = 20000): Promise<T> {
  const { baseUrl, token } = getConnection();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...init,
      signal: controller.signal,
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', ...(init.headers ?? {}) },
    });
  } catch {
    throw new ApiError(`Backend nicht erreichbar (${baseUrl}).`, null);
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    let detail = `Fehler ${response.status}`;
    try {
      const body = await response.json();
      if (typeof body.detail === 'string') detail = body.detail;
    } catch {
      // keep the status text
    }
    if (response.status === 401) detail = 'Token ungültig. Bitte in den Einstellungen prüfen.';
    throw new ApiError(detail, response.status);
  }
  return (await response.json()) as T;
}

const post = <T>(path: string, body?: unknown, timeoutMs?: number) =>
  request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }, timeoutMs);

export const api = {
  health: () => request<{ ok: boolean; providers: string }>('/health', {}, 5000),
  status: async (refresh = false) => {
    const st = await request<VehicleStatus>(`/vehicle/status${refresh ? '?refresh=true' : ''}`);
    await cacheSet('status', st);
    return st;
  },
  setManualSoc: (soc: number) => post<VehicleStatus>('/vehicle/status/manual', { soc_percent: soc }),
  profile: () => request<Record<string, unknown>>('/vehicle/profile'),
  createPlan: (req: PlanRequest) => post<Plan>('/plans', req, 45000),
  plan: async (id: string) => {
    const plan = await request<Plan>(`/plans/${id}`);
    await cacheSet(`plan:${id}`, plan);
    await cacheSet('lastPlanId', id);
    return plan;
  },
  replan: (id: string, phone?: { lat: number; lon: number }) =>
    post<Plan>(`/plans/${id}/replan`, { from_current_position: true, phone_location: phone ?? null }, 45000),
  activate: (id: string) => post<Plan>(`/plans/${id}/activate`),
  deactivate: (id: string) => post<Plan>(`/plans/${id}/deactivate`),
  pin: (id: string, index: number) => post<Plan>(`/plans/${id}/stops/${index}/pin`, {}, 45000),
  unpin: (id: string, index: number) => post<Plan>(`/plans/${id}/stops/${index}/unpin`, undefined, 45000),
  exclude: (id: string, chargerId: string) =>
    post<Plan>(`/plans/${id}/chargers/${encodeURIComponent(chargerId)}/exclude`, undefined, 45000),
  accept: (id: string) => post<Plan>(`/plans/${id}/accept`),
  discard: (id: string) => post<Plan>(`/plans/${id}/discard`),
  diff: (id: string, base: string) => request<PlanDiff>(`/plans/${id}/diff?base=${base}`),
  live: (id: string) => request<LiveState>(`/plans/${id}/live`),
  mapsLinks: (id: string) => request<MapsLinks>(`/maps-link/${id}`),
  charger: (id: string) => request<ChargerDetail>(`/chargers/${encodeURIComponent(id)}`),
  geocode: (q: string) => request<NamedPoint[]>(`/geocode?q=${encodeURIComponent(q)}`),
  recentDestinations: () => request<{ name: string; lat: number; lon: number }[]>('/destinations/recent'),
  providers: () => request<ProviderStatus[]>('/providers/status'),
  conversation: (planId: string) =>
    request<{ role: string; text: string; proposed_plan_id: string | null }[]>(`/assistant/conversations/${planId}`),
};

export async function cachedStatus() {
  return cacheGet<VehicleStatus>('status');
}

export async function cachedPlan(id: string) {
  return cacheGet<Plan>(`plan:${id}`);
}
