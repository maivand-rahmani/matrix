export const AGENT_LIMIT = 4000;

export const emptyAgentDraft = () => ({
  task: "",
  target: "server",
  working_dir: "",
  agent: "",
  model: "",
  effort: "",
});

function normalizeVariants(raw) {
  const list = Array.isArray(raw) ? raw : [];
  const out = [];
  for (const item of list) {
    if (typeof item === "string" && item.trim() && !out.includes(item)) out.push(item);
  }
  return out;
}

export function normalizeOptions(raw) {
  const list = (value) => (Array.isArray(value) ? value : []);
  const agents = [], models = [], targets = [];
  const seenAgents = new Set(), seenModels = new Set(), seenTargets = new Set();
  for (const item of list(raw.agents)) {
    if (!item || typeof item !== "object" || typeof item.id !== "string" || !item.id.trim() || seenAgents.has(item.id)) continue;
    seenAgents.add(item.id);
    agents.push({ id: item.id, name: typeof item.name === "string" && item.name.trim() ? item.name : item.id });
  }
  for (const item of list(raw.models)) {
    if (!item || typeof item !== "object" || typeof item.key !== "string" || !item.key.trim() || seenModels.has(item.key)) continue;
    seenModels.add(item.key);
    models.push({
      key: item.key,
      name: typeof item.name === "string" && item.name.trim() ? item.name : item.key,
      variants: normalizeVariants(item.variants),
    });
  }
  for (const item of list(raw.targets)) {
    if (!item || typeof item !== "object" || typeof item.id !== "string" || !item.id.trim() || seenTargets.has(item.id)) continue;
    seenTargets.add(item.id);
    targets.push({
      id: item.id,
      name: typeof item.name === "string" && item.name.trim() ? item.name : item.id,
      online: item.online === true,
      working_dir: typeof item.working_dir === "string" ? item.working_dir.trim() : "",
    });
  }
  const outdatedNodes = [];
  for (const item of list(raw.outdated_nodes)) {
    if (typeof item !== "string" || !item.trim() || outdatedNodes.includes(item.trim())) continue;
    outdatedNodes.push(item.trim());
  }
  let autoModel = null;
  if (raw.auto_model && typeof raw.auto_model === "object" && !Array.isArray(raw.auto_model)) {
    const key = typeof raw.auto_model.key === "string" ? raw.auto_model.key.trim() : "";
    if (key) {
      autoModel = {
        key,
        name: typeof raw.auto_model.name === "string" && raw.auto_model.name.trim() ? raw.auto_model.name : key,
        variants: normalizeVariants(raw.auto_model.variants),
        default_variant: typeof raw.auto_model.default_variant === "string" ? raw.auto_model.default_variant : "",
      };
    }
  }
  const workingDir = typeof raw.working_dir === "string" ? raw.working_dir.trim() : "";
  return {
    available: raw.available === true,
    working_dir: workingDir,
    agents,
    models,
    targets,
    auto_model: autoModel,
    outdated_nodes: outdatedNodes,
  };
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
  const target = body.target;
  const targetName = body.target_name;
  if (typeof token !== "string" || !token.trim()) return null;
  if (typeof expiresAt !== "number" || !Number.isFinite(expiresAt)) return null;
  if (typeof task !== "string" || !task.trim()) return null;
  if (typeof effort !== "string") return null;
  if (typeof agent !== "string") return null;
  if (typeof model !== "string") return null;
  if (typeof reason !== "string") return null;
  if (typeof workingDir !== "string" || !workingDir.trim() || !workingDir.trim().startsWith("/")) return null;
  if (typeof target !== "string" || !target.trim()) return null;
  if (typeof targetName !== "string" || !targetName.trim()) return null;
  const parsed = parseModelKey(model);
  if (!parsed || parsed.variant) return null;
  return {
    token,
    expires_at: expiresAt,
    task,
    effort,
    agent,
    model,
    modelBase: parsed.base,
    working_dir: workingDir,
    target,
    target_name: targetName,
    reason,
  };
}

export function normalizeBrowse(raw, expectedTarget) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw) || raw.ok !== true) return null;
  const target = raw.target;
  if (typeof target !== "string" || !target.trim()) return null;
  if (expectedTarget !== undefined && target !== expectedTarget) return null;
  const path = raw.path, directory = raw.directory;
  if (typeof path !== "string" || !path.trim() || !path.startsWith("/")) return null;
  if (typeof directory !== "string" || !directory.trim() || !directory.startsWith("/")) return null;
  if (typeof raw.exists !== "boolean") return null;
  const rows = (value) => {
    if (!Array.isArray(value)) return null;
    const out = [], seen = new Set();
    for (const item of value) {
      if (!item || typeof item !== "object") continue;
      const name = item.name, itemPath = item.path;
      if (typeof name !== "string" || !name.trim() || typeof itemPath !== "string" || !itemPath.trim() || !itemPath.startsWith("/")) continue;
      if (seen.has(itemPath)) continue;
      seen.add(itemPath);
      out.push({ name: name.trim(), path: itemPath.trim() });
    }
    return out;
  };
  const entries = rows(raw.entries);
  const suggestions = rows(raw.suggestions);
  if (!entries || !suggestions) return null;
  return { target, path, exists: raw.exists, directory, entries, suggestions };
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
  if (code === "invalid_target") return t("agent_invalid_target");
  if (code === "invalid_working_dir" || code === "invalid_path") return t("agent_invalid_working_dir");
  if (code === "unavailable") return t("agent_unavailable");
  return t("agent_prepare_error");
}

export function browseErrorText(code, t) {
  if (code === "node_offline") return t("browse_node_offline");
  if (code === "browse_timeout") return t("browse_timeout");
  if (code === "invalid_path" || code === "invalid_working_dir") return t("agent_invalid_working_dir");
  if (code === "invalid_target") return t("agent_invalid_target");
  if (code === "off") return t("agent_off");
  if (code === "unavailable") return t("agent_unavailable");
  return t("browse_failed");
}

export function retryErrorText(code, t) {
  if (code === "not_found") return t("run_not_found");
  if (code === "not_retryable") return t("run_not_retryable");
  if (code === "unavailable") return t("run_retry_unavailable");
  if (code === "invalid_effort") return t("agent_invalid_effort");
  if (code === "invalid_agent") return t("agent_invalid_agent");
  if (code === "invalid_model") return t("agent_invalid_model");
  if (code === "invalid_target") return t("agent_invalid_target");
  if (code === "invalid_working_dir") return t("agent_invalid_working_dir");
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
