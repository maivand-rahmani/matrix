export function createApiClient({
  endpoint,
  getInitData,
  fetchImpl = globalThis.fetch,
  timeoutMs = 20000,
}) {
  async function call(screen, verb, args) {
    const control = new AbortController();
    const timer = setTimeout(() => control.abort(), timeoutMs);
    try {
      const response = await fetchImpl(endpoint, {
        method: "POST",
        signal: control.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ init: getInitData(), screen, verb, args }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || "failed");
      return body;
    } catch (error) {
      const known = ["auth", "expired", "owner", "failed"];
      const message = error && error.message;
      throw new Error(known.includes(message) ? message : "net");
    } finally {
      clearTimeout(timer);
    }
  }

  return { call };
}
