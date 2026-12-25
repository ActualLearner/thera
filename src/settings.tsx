import {
  AudioLines,
  Check,
  CircleAlert,
  CircleDashed,
  ExternalLink,
  Info,
  Keyboard,
  KeyRound,
  LoaderCircle,
  Palette,
  Power,
  Shield,
  Workflow,
} from "lucide-preact";
import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import type { Bridge, ShellState } from "./bridge";
import type { OpenLink, ProviderStatus, SetKey, Settings, Status } from "./protocol";
import { isGroq } from "./state";
import { Button, Card, Row, Segmented, Select, Switch, TextField } from "./ui";

interface SettingsProps {
  bridge: Bridge;
  status: Status;
  shell: ShellState;
}

const SHORTCUTS = [
  ["Ctrl+Space", "Ctrl+Space"],
  ["Ctrl+Alt+Space", "Ctrl+Alt+Space"],
  ["Super+Space", "Super+Space"],
  ["Alt+Space", "Alt+Space"],
  ["F9", "F9"],
  ["none", "No shortcut"],
] as const;

const THEMES = [
  ["system", "System"],
  ["light", "Light"],
  ["dark", "Dark"],
] as const;

export function SettingsPage({ bridge, status, shell }: SettingsProps) {
  const { settings, providers } = status;
  const change = <Name extends keyof Settings>(name: Name, value: Settings[Name]) =>
    bridge.send({ type: "change_setting", name, value });
  const groq = isGroq(settings.planner_url);
  const hasDeepgram = providers.speech.source !== "none";
  const speechModel = hasDeepgram ? "deepgram_model" : "whisper_model";

  // Opening this page is the moment to find out whether the keys work and which models there
  // are. Both questions are free.
  // biome-ignore lint/correctness/useExhaustiveDependencies: once per visit
  useEffect(() => {
    if (providers.planner.source !== "none" || !groq)
      bridge.send({ type: "test_key", provider: "planner" });
    if (providers.speech.source !== "none") bridge.send({ type: "test_key", provider: "speech" });
  }, []);

  const models = [...new Set([settings.planner_model, ...status.models])].sort();
  return (
    <div class="page">
      <header class="page-head">
        <h1>Settings</h1>
      </header>

      <Card icon={Workflow} title="Planner">
        <KeyRow
          bridge={bridge}
          provider="planner"
          label={groq ? "Groq key" : "Server key"}
          status={providers.planner}
          variable="GROQ_API_KEY"
          {...(groq ? { link: "groq_keys" as const } : {})}
        >
          {groq
            ? "Turns your goals into steps. A free account is enough."
            : "Sent only to the server below. Leave it empty if the server needs none."}
        </KeyRow>
        <Row label="Model" hint="If it is full or gone, Thera asks another Groq model.">
          {(labelled) => (
            <Select
              value={settings.planner_model}
              options={models.map((model) => [model, model] as const)}
              onChange={(model) => change("planner_model", model)}
              {...labelled}
            />
          )}
        </Row>
        <Row label="Server" hint="Any server that speaks OpenAI’s chat API, such as Ollama.">
          {(labelled) => (
            <TextField
              value={settings.planner_url}
              onSave={(url) => change("planner_url", url)}
              {...labelled}
            />
          )}
        </Row>
      </Card>

      <Card icon={AudioLines} title="Voice">
        <KeyRow
          bridge={bridge}
          provider="speech"
          label="Deepgram key"
          status={providers.speech}
          variable="DEEPGRAM_API_KEY"
          link="deepgram_keys"
        >
          Optional. Without it, Groq writes down what you say.
        </KeyRow>
        <Row label="Speech model" hint={`The one ${hasDeepgram ? "Deepgram" : "Groq"} uses.`}>
          {(labelled) => (
            <TextField
              value={settings[speechModel]}
              onSave={(model) => change(speechModel, model)}
              {...labelled}
            />
          )}
        </Row>
        <Row
          label="Listen when the shortcut is pressed"
          hint={status.no_voice || "The microphone is open only while Thera says it is listening."}
        >
          {(labelled) => (
            <Switch on={settings.voice} onChange={(on) => change("voice", on)} {...labelled} />
          )}
        </Row>
      </Card>

      <Card icon={Keyboard} title="Getting to Thera">
        <Row
          label="Shortcut"
          hint={
            shell.shortcut_problem ? (
              <span class="attention">{shell.shortcut_problem}</span>
            ) : (
              "Works from any window."
            )
          }
        >
          {(labelled) => (
            <Select
              value={settings.shortcut}
              options={SHORTCUTS}
              onChange={(shortcut) => change("shortcut", shortcut)}
              {...labelled}
            />
          )}
        </Row>
        <Row label="Start when you log in" hint="Thera starts hidden and waits for the shortcut.">
          {(labelled) => (
            <Switch
              on={status.starts_on_login}
              onChange={(on) => bridge.send({ type: "start_on_login", on })}
              {...labelled}
            />
          )}
        </Row>
      </Card>

      <Card icon={Shield} title="Privacy">
        <Row
          label="Share window titles with the planner"
          hint="Lets you say “the window with the invoice”. Without it, the planner sees only which apps are open."
        >
          {(labelled) => (
            <Switch
              on={settings.share_titles}
              onChange={(on) => change("share_titles", on)}
              {...labelled}
            />
          )}
        </Row>
        <p class="hint row">
          With each goal the planner also gets the names of your apps and main folders, and a few
          earlier goals with what came of them. Files and what commands print stay on this computer.
        </p>
      </Card>

      <Card icon={Palette} title="Appearance">
        <Row label="Theme">
          {(labelled) => (
            <Segmented
              value={settings.theme}
              options={THEMES}
              onChange={(theme) => change("theme", theme)}
              {...labelled}
            />
          )}
        </Row>
      </Card>

      <Card icon={Info} title="About">
        <Row label="Version">{() => status.version}</Row>
        <Row label="Settings, memory and log">{() => status.folder}</Row>
        <Row label="Quit" hint="Closing the window only hides it: the shortcut and the tray stay.">
          {() => (
            <Button icon={Power} onClick={bridge.quit}>
              Quit Thera
            </Button>
          )}
        </Row>
      </Card>
    </div>
  );
}

const KEY_STATES = {
  untested: [CircleDashed, "quiet", "Saved"],
  testing: [LoaderCircle, "busy", "Trying the key"],
  working: [Check, "good", "Working"],
  failing: [CircleAlert, "attention", ""],
} as const;

interface KeyRowProps {
  bridge: Bridge;
  provider: SetKey["provider"];
  label: string;
  status: ProviderStatus;
  /** The environment variable that wins over a stored key. */
  variable: string;
  link?: OpenLink["link"];
  children: ComponentChildren;
}

function KeyRow({ bridge, provider, label, status, variable, link, children }: KeyRowProps) {
  const [key, setKey] = useState("");
  const [Icon, tone, words] = KEY_STATES[status.state];
  const isSet = status.source !== "none" || status.state !== "untested";
  const origin = status.source === "environment" ? `, from ${variable}` : "";
  const ending = status.hint && `, ends in ${status.hint}`;
  return (
    <div class="row key-row">
      <div class="row-text">
        <div>{label}</div>
        <div class="hint">{children}</div>
        {isSet && (
          <div class={`key-state ${tone}`} role="status">
            <Icon size={16} class={tone === "busy" ? "spin" : ""} aria-hidden="true" />
            {status.detail || `${words}${ending}${origin}`}
          </div>
        )}
      </div>
      {status.source !== "environment" && (
        <form
          class="row-control key-form"
          onSubmit={(event) => {
            event.preventDefault();
            bridge.send({ type: "set_key", provider, key });
            setKey("");
          }}
        >
          <input
            class="field"
            type="password"
            autocomplete="off"
            aria-label={label}
            placeholder={status.source === "file" ? "Paste a new key" : "Paste your key"}
            value={key}
            onInput={(event) => setKey(event.currentTarget.value)}
          />
          <div class="buttons">
            <Button type="submit" kind="filled" icon={KeyRound} disabled={!key.trim()}>
              Save key
            </Button>
            {status.source === "file" && (
              <Button
                kind="text"
                onClick={() => bridge.send({ type: "set_key", provider, key: "" })}
              >
                Remove
              </Button>
            )}
            {status.source === "none" && link && (
              <Button
                kind="text"
                icon={ExternalLink}
                onClick={() => bridge.send({ type: "open_link", link })}
              >
                Get a key
              </Button>
            )}
          </div>
        </form>
      )}
    </div>
  );
}
