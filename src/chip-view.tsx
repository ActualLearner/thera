// The chip: one small window above everything else, for a goal on the way past.

import { CircleStop, Maximize2, Mic, SendHorizontal, X } from "lucide-preact";
import type { ComponentChildren } from "preact";
import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "./bridge";
import { Meter } from "./composer";
import type { Turn } from "./protocol";
import { isRunning, type State, useBackend } from "./state";
import { hasOutput, Questions, stateLabel, TurnIcon } from "./turn";
import { Button, IconButton, Mark } from "./ui";

/** How long an outcome stays, so that it can be read without having to be closed. */
const LINGER_MS = 6000;
/** The same for what a command printed, which takes longer to read. */
const LINGER_WITH_OUTPUT_MS = 20_000;

export function Chip({ bridge }: { bridge: Bridge }) {
  const { state } = useBackend(bridge);
  const { status, microphone } = state;
  const [isOpen, setOpen] = useState(false);
  /** A goal is being typed, so the outcome of the last one makes room. */
  const [isTyping, setTyping] = useState(false);
  const turn = state.turns.at(-1);
  const isListening = microphone.state !== "off";
  const isWorking = turn !== undefined && isRunning(turn);
  const answersByVoice = status?.settings.voice && !status.no_voice;

  useEffect(
    () =>
      bridge.onSummon(() => {
        setOpen(true);
        setTyping(!answersByVoice);
        if (answersByVoice) bridge.send({ type: "listen" });
      }),
    [bridge, answersByVoice],
  );

  const close = useCallback(() => {
    if (isListening) bridge.send({ type: "cancel_listening" });
    setOpen(false);
  }, [bridge, isListening]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && close();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [close]);

  // Out of the way again once there is nothing left to do or read.
  const isResting = !isListening && !isWorking && !isTyping;
  const last = turn?.steps.at(-1);
  const linger = last && hasOutput(last) ? LINGER_WITH_OUTPUT_MS : LINGER_MS;
  useEffect(() => {
    if (!isOpen || !isResting) return;
    const timer = setTimeout(() => setOpen(false), linger);
    return () => clearTimeout(timer);
  }, [isOpen, isResting, linger]);

  const isAsking = turn?.state === "asking";
  const frame = useShownFrame(bridge, isOpen || isAsking, !isOpen);
  return (
    <div ref={frame} class="chip">
      <Content
        bridge={bridge}
        state={state}
        turn={turn}
        isTyping={isTyping}
        stopTyping={() => setTyping(false)}
        // Whoever answers here wants to see what comes of it here.
        stay={() => setOpen(true)}
      />
      <div class="chip-tools">
        <IconButton icon={Maximize2} label="Open the window" onClick={bridge.openWindow} />
        <IconButton icon={X} label="Close (Escape)" onClick={close} />
      </div>
    </div>
  );
}

/** Keeps the chip's window as visible and as tall as its content. */
function useShownFrame(bridge: Bridge, isShown: boolean, isPolite: boolean) {
  const frame = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    if (!isShown) {
      bridge.hideChip();
      return;
    }
    const show = () => bridge.showChip(Math.ceil(element.getBoundingClientRect().height), isPolite);
    show();
    const observer = new ResizeObserver(show);
    observer.observe(element);
    return () => observer.disconnect();
  }, [bridge, isShown, isPolite]);
  return frame;
}

interface ContentProps {
  bridge: Bridge;
  state: State;
  turn: Turn | undefined;
  isTyping: boolean;
  stopTyping: () => void;
  stay: () => void;
}

function Content({ bridge, state, turn, isTyping, stopTyping, stay }: ContentProps) {
  const { microphone } = state;
  if (microphone.state === "listening") {
    return (
      <Line icon={<Meter level={microphone.level} />} title="Listening">
        <IconButton
          icon={SendHorizontal}
          label="Done"
          onClick={() => bridge.send({ type: "listen" })}
        />
      </Line>
    );
  }
  if (microphone.state === "transcribing") {
    return <Line icon={<Meter level={0} />} title="Writing down what you said" />;
  }
  if (turn?.state === "asking") {
    return (
      <div>
        <p class="hint chip-goal">{turn.goal}</p>
        <Questions
          turn={turn}
          onAnswer={(allow) => {
            stay();
            bridge.send({ type: "answer", turn: turn.id, allow });
          }}
        />
      </div>
    );
  }
  if (turn && isRunning(turn)) {
    const step = turn.steps.find((step) => step.state === "running");
    return (
      <Line
        icon={<TurnIcon turn={turn} />}
        title={step?.label ?? stateLabel(turn)}
        detail={turn.goal}
      >
        <IconButton icon={CircleStop} label="Stop" onClick={() => bridge.send({ type: "stop" })} />
      </Line>
    );
  }
  if (microphone.problem && !isTyping) {
    return (
      <Line
        icon={<Mic size={18} class="attention" aria-hidden="true" />}
        title={microphone.problem}
      />
    );
  }
  if (turn && !isTyping) {
    const title = turn.error || turn.reply || stateLabel(turn);
    const last = turn.steps.at(-1);
    return (
      <div>
        <Line icon={<TurnIcon turn={turn} />} title={title} detail={turn.goal} />
        {last && hasOutput(last) && <pre class="output">{last.detail}</pre>}
      </div>
    );
  }
  return <GoalField bridge={bridge} onSubmit={stopTyping} />;
}

interface LineProps {
  icon: ComponentChildren;
  title: string;
  detail?: string;
  children?: ComponentChildren;
}

function Line({ icon, title, detail, children }: LineProps) {
  return (
    <div class="chip-line">
      {icon}
      <div class="chip-text" role="status">
        <div>{title}</div>
        {detail && <div class="hint">{detail}</div>}
      </div>
      {children}
    </div>
  );
}

function GoalField({ bridge, onSubmit }: { bridge: Bridge; onSubmit: () => void }) {
  const [goal, setGoal] = useState("");
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  return (
    <form
      class="chip-line"
      onSubmit={(event) => {
        event.preventDefault();
        if (!goal.trim()) return;
        bridge.send({ type: "submit", goal });
        onSubmit();
      }}
    >
      <Mark size={20} />
      <input
        ref={field}
        class="chip-field"
        aria-label="Goal"
        placeholder="Tell Thera what to do"
        value={goal}
        onInput={(event) => setGoal(event.currentTarget.value)}
      />
      <Button kind="filled" type="submit" icon={SendHorizontal} disabled={!goal.trim()}>
        Send
      </Button>
    </form>
  );
}
