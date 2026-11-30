import { readable } from "svelte/store";

/** The business server publishes these routes in addition to the standard SDK API. */
export function supportsEvaluations(document: unknown): boolean {
  if (!document || typeof document !== "object" || !("paths" in document)) return false;
  const paths = document.paths;
  if (!paths || typeof paths !== "object") return false;
  return [
    "/api/evaluations/catalog", "/api/evaluations/skills/{agent}", "/api/evaluations/bindings/{agent}",
    "/api/evaluations/datasets", "/api/evaluations/runs", "/evaluation-guide", "/evaluation-observability/{run_id}"
  ].every(path => Object.hasOwn(paths, path));
}

// One same-origin lookup across the session header, agent picker, and registration dialog.
let probe: Promise<boolean> | undefined;
export const evaluationSupport = readable<boolean | null>(null, set => {
  if (typeof window === "undefined" || new URLSearchParams(window.location?.search).has("mock")) {
    set(false);
    return;
  }
  probe ??= fetch("/openapi.json", { headers: { Accept: "application/json" } })
    .then(async response => response.ok && supportsEvaluations(await response.json()))
    .catch(() => false);
  let subscribed = true;
  void probe.then(supported => { if (subscribed) set(supported); });
  return () => { subscribed = false; };
});
