import {
  ArrowRight,
  CircleX,
  ExternalLink,
  KeyRound,
  Mic,
  SendHorizontal,
  Settings,
  X,
} from "lucide-preact";
import { useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "./bridge";
import { Composer } from "./composer";
import type { Queue, Status } from "./protocol";
import { isRunning, needsKey, type State, type useBackend } from "./state";
import { GoalLine, Questions, TurnDetails } from "./turn";
import { Button, Card, IconButton } from "./ui";

interface ConsoleProps {
  bridge: Bridge;
  state: State;
  dispatch: ReturnType<typeof useBackend>["dispatch"];
  openSettings: () => void;
}

export function Console({ bridge, state, dispatch, openSettings }: ConsoleProps) {
  const { status, turns, queue } = state;
  const end = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState("");
  const running = turns.find(isRunning);

  // Follow the newest goal, also while its steps come in.
  useEffect(() => {
    if (turns.length > 0) end.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  if (!status) return null;
  const isEmpty = turns.length === 0;
  return (
    <div class="console">
      <div class={`transcript ${isEmpty ? "empty" : ""}`}>
        {status.no_control && (
          <Card icon={CircleX} title="Windows and keys are out of reach">
            <p>{status.no_control}</p>
          </Card>
        )}
        {isEmpty &&
          (needsKey(status) ? (
            <Setup bridge={bridge} status={status} />
          ) : (
            <Welcome bridge={bridge} status={status} onPick={setDraft} />
          ))}
        {turns.map((turn) => (
          <article key={turn.id} class="turn" aria-label={turn.goal}>
            <GoalLine turn={turn} />
            {turn.state === "asking" ? (
              <Questions
                turn={turn}
                onAnswer={(allow) => bridge.send({ type: "answer", turn: turn.id, allow })}
              />
            ) : (
              <TurnDetails turn={turn} />
            )}
          </article>
        ))}
        {!isEmpty && needsKey(status) && (
          <div>
            <Button kind="filled" icon={Settings} onClick={openSettings}>
              Add a key in Settings
            </Button>
          </div>
        )}
        <div ref={end} />
      </div>
      <div class="dock">
        {state.notice && (
          <div class="notice" role="status">
            {state.notice}
            <IconButton
              icon={X}
              label="Dismiss"
              onClick={() => dispatch({ type: "dismiss_notice" })}
            />
          </div>
        )}
        <QueueList bridge={bridge} queue={queue} />
        <Composer
          bridge={bridge}
          status={status}
          microphone={state.microphone}
          isBusy={running !== undefined}
          draft={draft}
          setDraft={setDraft}
        />
      </div>
    </div>
  );
}

const EXAMPLES = [
  "Open YouTube and look for lofi music",
  "Put my browser on the left half of the screen",
  "How full is my disk?",
];

interface WelcomeProps {
  bridge: Bridge;
  status: Status;
  onPick: (goal: string) => void;
}

function Welcome({ bridge, status, onPick }: WelcomeProps) {
  return (
    <div class="welcome">
      <h1>What should Thera do?</h1>
      {!status.no_voice && (
        <Button kind="filled" icon={Mic} onClick={() => bridge.send({ type: "listen" })}>
          Say it
        </Button>
      )}
      <p class="quiet">Or type it below, for example:</p>
      <div class="examples">
        {EXAMPLES.map((goal) => (
          <Button key={goal} icon={ArrowRight} onClick={() => onPick(goal)}>
            {goal}
          </Button>
        ))}
      </div>
    </div>
  );
}

function Setup({ bridge, status }: { bridge: Bridge; status: Status }) {
  const [key, setKey] = useState("");
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  const { state, detail } = status.providers.planner;
  return (
    <div class="welcome">
      <h1>One key to start</h1>
      <p>
        Thera plans with a model on Groq, and uses the same key to understand your voice. A free
        account is enough.
      </p>
      <form
        class="setup-form"
        onSubmit={(event) => {
          event.preventDefault();
          bridge.send({ type: "set_key", provider: "planner", key });
        }}
      >
        <input
          ref={field}
          class="field"
          type="password"
          autocomplete="off"
          placeholder="Paste your Groq key"
          aria-label="Groq key"
          value={key}
          onInput={(event) => setKey(event.currentTarget.value)}
        />
        <Button
          kind="filled"
          type="submit"
          icon={KeyRound}
          disabled={!key.trim() || state === "testing"}
        >
          Save key
        </Button>
      </form>
      {detail && <p class="attention">{detail}</p>}
      <Button
        kind="text"
        icon={ExternalLink}
        onClick={() => bridge.send({ type: "open_link", link: "groq_keys" })}
      >
        Get a free key
      </Button>
    </div>
  );
}

function QueueList({ bridge, queue }: { bridge: Bridge; queue: Queue }) {
  if (queue.goals.length === 0) return null;
  return (
    <section class="queue" aria-label="Queue">
      <div class="queue-head">
        <span>{queue.waiting ? "Stopped. These goals wait for you." : "Next"}</span>
        <Button kind="text" icon={SendHorizontal} onClick={() => bridge.send({ type: "run_next" })}>
          {queue.waiting ? "Go on" : "Run now instead"}
        </Button>
      </div>
      <ol>
        {queue.goals.map(({ id, goal }) => (
          <li key={id}>
            <span>{goal}</span>
            <IconButton
              icon={X}
              label="Remove"
              onClick={() => bridge.send({ type: "unqueue", id })}
            />
          </li>
        ))}
      </ol>
    </section>
  );
}
