import { workspacePaths } from "@/components/SiteHeader.jsx";

const key = "oryveta:sign-in-destination";

// The callback can open in a new tab. Store navigation only, never identity.
export function workspaceDestination(value) {
  if (typeof value !== "string") return "/workspace";
  const [path, query] = value.split("?");
  if (!Object.values(workspacePaths).includes(path)) return "/workspace";
  const tab = new URLSearchParams(query).get("tab");
  return ["brief", "local", "demo"].includes(tab) ? path + "?tab=" + tab : path;
}
export function rememberDestination(value) {
  try {
    localStorage.setItem(
      key,
      JSON.stringify({
        path: workspaceDestination(value),
        expires: Date.now() + 3600000,
      }),
    );
  } catch {
    /* The current tab still has the destination in its URL. */
  }
}
export function takeDestination() {
  try {
    const pending = JSON.parse(localStorage.getItem(key));
    localStorage.removeItem(key);
    if (pending?.expires > Date.now())
      return workspaceDestination(pending.path);
  } catch {
    /* Storage may be unavailable. */
  }
  return "/workspace";
}
