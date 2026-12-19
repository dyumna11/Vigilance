import districtGraphSeed from "../data/district_graph.json";
import protocolsSeed from "../data/protocols.json";
import sheltersSeed from "../data/shelters.json";
import type {
  AuditEntry,
  DistrictGraph,
  GuardDecision,
  Incident,
  ListEnvelope,
  LlmStatusResponse,
  ModelMode,
  ProtocolNote,
  Resource,
  Shelter,
  SurgeResponse,
  TranscribeResponse,
  TranslateResponse,
  VoiceIntakePayload,
  VoiceIntakeResponse,
  VoiceLanguageOption,
  VoiceVerifyResponse,
} from "../types";
import { forecast_supply } from "../utils/supplyForecast";

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim();
export const API_BASE_URL = RAW_BASE ? RAW_BASE.replace(/\/+$/, "") : "/api";

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const errMsg =
      (data && (data.reason || data.error || data.details)) ||
      `HTTP ${res.status} on ${path}`;
    const err = new Error(String(errMsg)) as Error & { status?: number; payload?: unknown };
    err.status = res.status;
    err.payload = data;
    throw err;
  }
  return data as T;
}

export async function fetchIncidents(status?: string): Promise<ListEnvelope<Incident>> {
  const q = status ? `?status=${encodeURIComponent(status)}` : "";
  return requestJson<ListEnvelope<Incident>>(`/incidents${q}`);
}

export async function fetchResources(kind?: string, status?: string): Promise<ListEnvelope<Resource>> {
  const params = new URLSearchParams();
  if (kind) params.set("kind", kind);
  if (status) params.set("status", status);
  const q = params.toString() ? `?${params.toString()}` : "";
  return requestJson<ListEnvelope<Resource>>(`/resources${q}`);
}

export async function fetchAuditLog(cedarResult?: string): Promise<ListEnvelope<AuditEntry>> {
  const q = cedarResult ? `?cedar_result=${encodeURIComponent(cedarResult)}` : "";
  return requestJson<ListEnvelope<AuditEntry>>(`/audit${q}`);
}

export async function triggerSurge(options?: {
  mode?: ModelMode;
  limit?: number;
  reset?: boolean;
}): Promise<SurgeResponse> {
  const payload = {
    mode: options?.mode ?? "replay",
    reset: options?.reset ?? true,
    ...(options?.limit ? { limit: options.limit } : {}),
  };
  return requestJson<SurgeResponse>("/surge", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function submitSupervisorApproval(payload: {
  assignment_id: string;
  supervisor_id?: string;
  approved: boolean;
  notes?: string;
}): Promise<GuardDecision> {
  const res = await fetch(`${API_BASE_URL}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      assignment_id: payload.assignment_id,
      supervisor_id: payload.supervisor_id ?? "supervisor-duty-1",
      approved: payload.approved,
      ...(payload.notes ? { notes: payload.notes } : {}),
    }),
  });
  const data = (await res.json()) as GuardDecision & { error?: string; details?: string };
  if (res.status >= 400 && !data.audit_id) {
    throw new Error(data.error || data.details || `Approval failed (${res.status})`);
  }
  return data;
}

export async function fetchDistrictGraph(): Promise<DistrictGraph> {
  try {
    return await requestJson<DistrictGraph>("/district-graph");
  } catch {
    return districtGraphSeed as DistrictGraph;
  }
}

export async function fetchShelters(): Promise<ListEnvelope<Shelter>> {
  try {
    const resp = await requestJson<ListEnvelope<Shelter>>("/shelters");
    return {
      ...resp,
      items: resp.items.map((s) => ({
        ...s,
        forecast: s.forecast ?? forecast_supply(s),
      })),
    };
  } catch {
    const fallback = (sheltersSeed as Shelter[]).map((s) => ({
      ...s,
      forecast: forecast_supply(s),
    }));
    return { is_simulation: true, count: fallback.length, items: fallback };
  }
}

export async function get_protocol(topic: string): Promise<ProtocolNote> {
  const cleanTopic = topic.trim();
  if (!cleanTopic) {
    return {
      found: false,
      topic,
      disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
      is_simulation: true,
    };
  }
  try {
    return await requestJson<ProtocolNote>(`/protocols/${encodeURIComponent(cleanTopic)}`);
  } catch {
    const all = protocolsSeed as ProtocolNote[];
    const lower = cleanTopic.toLowerCase();
    const exact = all.find(
      (p) => p.topic.toLowerCase() === lower || (p.id ?? "").toLowerCase() === lower
    );
    if (exact) return { found: true, ...exact };
    const partial = all.find((p) =>
      `${p.topic} ${p.title ?? ""} ${p.text ?? ""}`.toLowerCase().includes(lower)
    );
    if (partial) return { found: true, ...partial };
    return {
      found: false,
      topic: cleanTopic,
      disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
      is_simulation: true,
    };
  }
}

export async function transcribeAudio(
  audioBlob: Blob,
  options?: {
    filename?: string;
    selectedLanguage?: VoiceLanguageOption;
  }
): Promise<TranscribeResponse> {
  const formData = new FormData();
  const filename = options?.filename || "recording.webm";
  formData.append("file", audioBlob, filename);
  formData.append("selected_language", options?.selectedLanguage ?? "auto");

  const res = await fetch(`${API_BASE_URL}/transcribe`, {
    method: "POST",
    body: formData,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const errMsg =
      (data && (data.details || data.error || data.reason)) ||
      `HTTP ${res.status} on /transcribe`;
    throw new Error(String(errMsg));
  }
  return data as TranscribeResponse;
}

export async function translateTranscript(
  text: string,
  selectedLanguage: VoiceLanguageOption = "auto",
  options?: {
    villageHint?: string | null;
    provider?: string;
    model?: string | null;
  }
): Promise<TranslateResponse> {
  return requestJson<TranslateResponse>("/translate", {
    method: "POST",
    body: JSON.stringify({
      text,
      selected_language: selectedLanguage,
      ...(options?.villageHint ? { village_hint: options.villageHint } : {}),
      ...(options?.provider ? { provider: options.provider } : {}),
      ...(options?.model ? { model: options.model } : {}),
    }),
  });
}

export async function submitVoiceIntake(
  payload: VoiceIntakePayload
): Promise<VoiceIntakeResponse> {
  return requestJson<VoiceIntakeResponse>("/voice-intake", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function verifyVoiceIncident(payload: {
  incident_id: string;
  confirmed_village?: string | null;
  confirmed_people_affected?: number | null;
  location_consent?: boolean;
  notes?: string;
}): Promise<VoiceVerifyResponse> {
  return requestJson<VoiceVerifyResponse>("/voice-intake/verify", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchLlmStatus(): Promise<LlmStatusResponse> {
  return requestJson<LlmStatusResponse>("/llm-status");
}
