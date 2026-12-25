import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWebviewWindow } from "@tauri-apps/api/webviewWindow";
import type { Bridge, BridgeEvent, ShellState } from "./bridge";
import type { Command } from "./protocol";

/** Runs the cleanup of a listener that may still be on its way. */
function later(cleanup: Promise<() => void>): () => void {
  return () => {
    void cleanup.then((stop) => stop());
  };
}

const send = (command: Command) => void invoke("send", { command });

export const tauri: Bridge = {
  send,
  listen(listener) {
    const heard = (event: BridgeEvent) => {
      listener(event);
      // A backend that has just started, or started again, knows nothing of this window.
      if (event.type === "shell" && event.backend === "running") send({ type: "hello" });
    };
    const started = Promise.all([
      listen<BridgeEvent>("backend", ({ payload }) => listener(payload)),
      listen<ShellState>("shell", ({ payload }) => heard(payload)),
    ]);
    void started.then(() => invoke<ShellState>("shell_state")).then(heard);
    return later(started.then((stops) => () => stops.forEach((stop) => void stop())));
  },
  // Without a target, a window also hears what is meant for the other one.
  onSummon: (listener) =>
    later(listen("summon", listener, { target: getCurrentWebviewWindow().label })),
  showChip: (height, polite) => void invoke("show_chip", { height, polite }),
  hideChip: () => void invoke("hide_chip"),
  openWindow: () => void invoke("open_window"),
  quit: () => void invoke("quit"),
};
