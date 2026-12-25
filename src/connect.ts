import { isTauri } from "@tauri-apps/api/core";
import type { Bridge } from "./bridge";

/** The shell, or in a browser under `npm run dev` a pretend one with a scene to look at. */
export async function connect(): Promise<Bridge> {
  if (import.meta.env.DEV && !isTauri()) {
    const { demo } = await import("./demo");
    return demo(new URLSearchParams(location.search));
  }
  const { tauri } = await import("./tauri");
  return tauri;
}
