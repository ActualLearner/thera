import {
  History,
  type LucideIcon,
  MessageSquareText,
  Settings,
  TriangleAlert,
} from "lucide-preact";
import { useEffect, useState } from "preact/hooks";
import type { Bridge } from "./bridge";
import { Console } from "./console";
import { Memory } from "./memory";
import type { Status } from "./protocol";
import { SettingsPage } from "./settings";
import { needsKey, type State, useBackend } from "./state";
import { Mark } from "./ui";

const PAGES = {
  console: ["Console", MessageSquareText],
  memory: ["Memory", History],
  settings: ["Settings", Settings],
} as const satisfies Record<string, readonly [string, LucideIcon]>;

type Page = keyof typeof PAGES;

export const isPage = (name: string | null): name is Page => name !== null && name in PAGES;

export function App({ bridge, start }: { bridge: Bridge; start: Page }) {
  const { state, dispatch } = useBackend(bridge);
  const [page, setPage] = useState<Page>(start);
  useEffect(() => bridge.onSummon(() => setPage("console")), [bridge]);
  return (
    <div class="app">
      <nav class="sidebar" aria-label="Pages">
        <div class="brand">
          <Mark size={24} />
          Thera
        </div>
        {(Object.keys(PAGES) as Page[]).map((name) => {
          const [label, Icon] = PAGES[name];
          return (
            <button
              key={name}
              type="button"
              class="nav-item"
              aria-current={page === name ? "page" : undefined}
              onClick={() => setPage(name)}
            >
              <Icon size={18} aria-hidden="true" />
              {label}
            </button>
          );
        })}
        {state.status && <Health status={state.status} />}
      </nav>
      <main class="main">
        <BackendProblem state={state} />
        {page === "console" && (
          <Console
            bridge={bridge}
            state={state}
            dispatch={dispatch}
            openSettings={() => setPage("settings")}
          />
        )}
        {page === "memory" && <Memory bridge={bridge} state={state} dispatch={dispatch} />}
        {page === "settings" && state.status && (
          <SettingsPage bridge={bridge} status={state.status} shell={state.shell} />
        )}
      </main>
    </div>
  );
}

/** What works right now, in words, so that a dead key is noticed before the next goal. */
function Health({ status }: { status: Status }) {
  const planner = status.providers.planner.state === "failing" || needsKey(status);
  return (
    <div class="health">
      <p class={planner ? "attention" : ""}>{planner ? "Planner needs a key" : "Planner ready"}</p>
      <p>{status.no_voice ? "Voice off" : "Voice ready"}</p>
      {status.no_control && <p class="attention">Windows out of reach</p>}
    </div>
  );
}

function BackendProblem({ state }: { state: State }) {
  if (state.shell.backend !== "failed") return null;
  return (
    <div class="banner" role="alert">
      <TriangleAlert size={16} aria-hidden="true" />
      Thera’s backend stopped and did not come back. Quit Thera from the tray and start it again.
      {state.status && ` The log is ${state.status.folder}/log.txt.`}
    </div>
  );
}
