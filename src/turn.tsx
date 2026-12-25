// One goal and what came of it, as the console and the memory page show it.

import {
  Check,
  CircleAlert,
  CircleDashed,
  CircleHelp,
  CircleStop,
  LoaderCircle,
  type LucideIcon,
  Mic,
  Minus,
} from "lucide-preact";
import type { StepView, Turn } from "./protocol";
import { Button, Mark, Tooltip } from "./ui";

const STEP_ICONS: Record<StepView["state"], [LucideIcon, string, string]> = {
  pending: [CircleDashed, "quiet", "Not started"],
  running: [LoaderCircle, "busy", "Running"],
  done: [Check, "good", "Done"],
  failed: [CircleAlert, "attention", "Failed"],
  skipped: [Minus, "quiet", "Not run"],
};

const TURN_ICONS: Record<Turn["state"], [LucideIcon, string, string]> = {
  planning: [LoaderCircle, "busy", "Planning"],
  asking: [CircleHelp, "attention", "Waiting for you"],
  running: [LoaderCircle, "busy", "Running"],
  retrying: [LoaderCircle, "busy", "Trying another way"],
  done: [Check, "good", "Done"],
  failed: [CircleAlert, "attention", "Not done"],
  stopped: [CircleStop, "quiet", "Stopped"],
};

function StatusIcon({ of: [Icon, tone, label] }: { of: [LucideIcon, string, string] }) {
  return (
    <span class={`status-icon ${tone}`} role="img" aria-label={label}>
      <Icon size={16} aria-hidden="true" />
    </span>
  );
}

export const TurnIcon = ({ turn }: { turn: Turn }) => <StatusIcon of={TURN_ICONS[turn.state]} />;

export const stateLabel = (turn: Turn): string => TURN_ICONS[turn.state][2];

function seconds(milliseconds: number): string {
  const value = milliseconds / 1000;
  return value < 10 ? `${value.toFixed(1)} s` : `${Math.round(value)} s`;
}

function outcome(turn: Turn): string {
  const took =
    turn.took_ms === null
      ? ""
      : ` ${turn.state === "done" ? "in" : "after"} ${seconds(turn.took_ms)}`;
  if (turn.first_action_ms === null || turn.state !== "done") return `${stateLabel(turn)}${took}`;
  return `${stateLabel(turn)}${took}, first action after ${seconds(turn.first_action_ms)}`;
}

export function GoalLine({ turn }: { turn: Turn }) {
  return (
    <h2 class="goal">
      {turn.goal}
      {turn.spoken && (
        <Tooltip text="Spoken">
          <Mic size={14} class="quiet" role="img" aria-label="Spoken" />
        </Tooltip>
      )}
    </h2>
  );
}

export function TurnDetails({ turn }: { turn: Turn }) {
  const isExplained = !turn.error || turn.steps.some((step) => step.detail === turn.error);
  return (
    <div class="turn-details">
      {turn.reply && (
        <p class="reply">
          <Mark size={16} />
          {turn.reply}
        </p>
      )}
      {turn.steps.length > 0 && (
        <ol class="steps">
          {turn.steps.map((step, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: steps never move
            <li key={index} class={step.state}>
              <StatusIcon of={STEP_ICONS[step.state]} />
              <span>{step.label}</span>
              {step.detail && <StepDetail step={step} />}
            </li>
          ))}
        </ol>
      )}
      <div class="outcome">
        <TurnIcon turn={turn} />
        <span>{isExplained ? outcome(turn) : turn.error}</span>
      </div>
    </div>
  );
}

/** Whether the detail is what a command printed. It lines up in columns; the rest is prose. */
export function hasOutput(step: StepView): boolean {
  return step.state === "done" && step.label.startsWith("Run ") && step.detail !== "";
}

function StepDetail({ step }: { step: StepView }) {
  if (hasOutput(step)) {
    return <pre class="output">{step.detail}</pre>;
  }
  return <p class="hint">{step.detail}</p>;
}

interface QuestionsProps {
  turn: Turn;
  onAnswer: (allow: boolean) => void;
}

/** What the plan needs a yes for. Neither button takes the focus: a stray Enter must not agree. */
export function Questions({ turn, onAnswer }: QuestionsProps) {
  return (
    <div class="question" role="alertdialog" aria-label="Thera needs a yes">
      <ul>
        {turn.questions.map((question) => (
          <li key={question.label + question.reason}>
            <div class="question-label">{question.label}</div>
            <div class="hint">{question.reason}</div>
          </li>
        ))}
      </ul>
      <div class="buttons">
        <Button kind="filled" icon={Check} onClick={() => onAnswer(true)}>
          Allow
        </Button>
        <Button onClick={() => onAnswer(false)}>Don’t</Button>
      </div>
    </div>
  );
}
