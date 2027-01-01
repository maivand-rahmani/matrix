export const AGENT_LIMIT = 4000;

export const emptyAgentDraft = () => ({ task: "", effort: "normal", agent: "", model: "", variant: "" });

export function normalizeOptions(raw) {
  const list = (value) => (Array.isArray(value) ? value : []);
  const agents = [], models = [], seenAgents = new Set(), seenModels = new Set();
  for (const item of list(raw.agents)) {
    if (!item || typeof item !== "object" || typeof item.id !== "string" || !item.id.trim() || seenAgents.has(item.id)) continue;
    seenAgents.add(item.id);
    agents.push({ id: item.id, name: typeof item.name === "string" && item.name.trim() ? item.name : item.id });
  }
  for (const item of list(raw.models)) {
    if (!item || typeof item !== "object" || typeof item.key !== "string" || !item.key.trim() || seenModels.has(item.key)) continue;
    seenModels.add(item.key);
    const variants = [];
    for (const variant of list(item.variants)) {
      if (typeof variant === "string" && variant.trim() && !variants.includes(variant)) variants.push(variant);
    }
    models.push({ key: item.key, name: typeof item.name === "string" && item.name.trim() ? item.name : item.key, variants });
  }
  const workingDir = typeof raw.working_dir === "string" ? raw.working_dir.trim() : "";
  return { available: raw.available === true, working_dir: workingDir, agents, models };
}

const MODEL_PART = /^[A-Za-z0-9_.:-]{1,128}$/;

export function parseModelKey(raw) {
  if (typeof raw !== "string") return null;
  if (raw === "") return { base: "", variant: "" };
  const parts = raw.split("/");
  if (parts.length !== 2 && parts.length !== 3) return null;
  if (!parts.every((part) => MODEL_PART.test(part))) return null;
  return { base: parts[0] + "/" + parts[1], variant: parts.length === 3 ? parts[2] : "" };
}

export function validPreview(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return null;
  const token = body.token;
  const expiresAt = body.expires_at;
  const task = body.task;
  const effort = body.effort;
  const agent = body.agent;
  const model = body.model;
  const reason = body.reason;
  const workingDir = body.working_dir;
  if (typeof token !== "string" || !token.trim()) return null;
  if (typeof expiresAt !== "number" || !Number.isFinite(expiresAt)) return null;
  if (typeof task !== "string" || !task.trim()) return null;
  if (effort !== "normal" && effort !== "deep") return null;
  if (typeof agent !== "string") return null;
  if (typeof model !== "string") return null;
  if (typeof reason !== "string") return null;
  if (typeof workingDir !== "string" || !workingDir.trim()) return null;
  const parsed = parseModelKey(model);
  if (!parsed) return null;
  return {
    token,
    expires_at: expiresAt,
    task,
    effort,
    agent,
    model,
    modelBase: parsed.base,
    variant: parsed.variant,
    working_dir: workingDir,
    reason,
  };
}

export function errorCode(body) {
  if (!body || typeof body !== "object") return "";
  if (typeof body.code === "string" && body.code) return body.code;
  return typeof body.say === "string" ? body.say : "";
}

export function prepareErrorText(code, t) {
  if (code === "off") return t("agent_off");
  if (code === "empty") return t("agent_empty_task");
  if (code === "too_long") return t("agent_too_long");
  if (code === "stale" || code === "gone" || code === "expired") return t("agent_prepare_stale");
  if (code === "invalid_request" || code === "bad_request") return t("agent_invalid_request");
  if (code === "invalid_task") return t("agent_invalid_task");
  if (code === "invalid_effort") return t("agent_invalid_effort");
  if (code === "invalid_agent") return t("agent_invalid_agent");
  if (code === "invalid_model") return t("agent_invalid_model");
  if (code === "unavailable") return t("agent_unavailable");
  return t("agent_prepare_error");
}

export function retryErrorText(code, t) {
  if (code === "not_found") return t("run_not_found");
  if (code === "not_retryable") return t("run_not_retryable");
  if (code === "unavailable") return t("run_retry_unavailable");
  if (code === "bad_request" || code === "invalid_id" || code === "gone" || code === "stale") return t("run_retry_failed");
  return t("run_retry_failed");
}

export function confirmationFailure(code, t) {
  if (code === "confirmation_expired") return { mode: "edit", text: t("agent_preview_expired") };
  if (code === "confirmation_changed") return { mode: "edit", text: t("agent_confirm_changed") };
  if (code === "confirmation_failed") return { mode: "edit", text: t("agent_confirm_failed") };
  if (code === "start_failed") return { mode: "edit", text: t("agent_start_failed") };
  if (code === "off") return { mode: "closed", text: t("agent_off") };
  return { mode: "uncertain", text: t("agent_uncertain") };
}
