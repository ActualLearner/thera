// The window's only way out: to the backend, through the shell, and to the shell itself.

import type { BackendEvent, Command } from "./protocol";

/** What the shell says about itself. */
export interface ShellState {
  type: "shell";
  backend: "starting" | "running" | "failed";
  /** Why the shortcut does not work, or "". */
  shortcut_problem: string;
}

export type BridgeEvent = BackendEvent | ShellState;

export interface Bridge {
  send(command: Command): void;
  /** Calls the listener with every event until the returned function is called. */
  listen(listener: (event: BridgeEvent) => void): () => void;
  /** Calls the listener when the user presses the shortcut and this window should answer. */
  onSummon(listener: () => void): () => void;
  /** Shows the chip, sized to its content. Polite: not while the main window has the focus. */
  showChip(height: number, polite: boolean): void;
  hideChip(): void;
  openWindow(): void;
  quit(): void;
}
