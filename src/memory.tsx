import { CalendarDays, RotateCcw, Search, Trash2 } from "lucide-preact";
import { useEffect, useRef, useState } from "preact/hooks";
import type { Bridge } from "./bridge";
import type { Turn } from "./protocol";
import { isToday, type State, type useBackend } from "./state";
import { TurnDetails, TurnIcon } from "./turn";
import { Button, Card } from "./ui";

interface MemoryProps {
  bridge: Bridge;
  state: State;
  dispatch: ReturnType<typeof useBackend>["dispatch"];
}

export function Memory({ bridge, state, dispatch }: MemoryProps) {
  const { history } = state;
  // The console shows today's goals, so leaving this page ends the search.
  useEffect(() => () => bridge.send({ type: "search_history" }), [bridge]);
  if (!history) return null;

  const forget = (id: string) => {
    dispatch({ type: "forget", id });
    bridge.send({ type: "delete_turn", id });
  };
  return (
    <div class="page">
      <header class="page-head">
        <h1>Memory</h1>
        <p class="hint">
          {history.total === 1 ? "1 goal" : `${history.total} goals`}, kept only on this computer.
          The planner sees the latest few and any that match a new goal.
        </p>
      </header>
      {history.total === 0 && !history.query ? (
        <p>Goals show up here once you have asked for something.</p>
      ) : (
        <>
          <div class="band">
            <label class="search">
              <Search size={16} aria-hidden="true" />
              <input
                type="search"
                class="field"
                placeholder="Search goals, replies and steps"
                aria-label="Search memory"
                onInput={(event) =>
                  bridge.send({ type: "search_history", query: event.currentTarget.value })
                }
              />
            </label>
            <ClearAll
              onClear={() => {
                dispatch({ type: "forget", id: "all" });
                bridge.send({ type: "clear_history" });
              }}
            />
          </div>
          {history.turns.length === 0 && <p>Nothing matches “{history.query}”.</p>}
          {byDay(history.turns).map(([day, turns]) => (
            <Card key={day} icon={CalendarDays} title={day}>
              <ul class="entries">
                {turns.map((turn) => (
                  <Entry
                    key={turn.id}
                    turn={turn}
                    onRepeat={() => bridge.send({ type: "submit", goal: turn.goal })}
                    onForget={() => forget(turn.id)}
                  />
                ))}
              </ul>
            </Card>
          ))}
        </>
      )}
    </div>
  );
}

interface EntryProps {
  turn: Turn;
  onRepeat: () => void;
  onForget: () => void;
}

function Entry({ turn, onRepeat, onForget }: EntryProps) {
  const at = new Date(turn.started_at * 1000);
  return (
    <li>
      <details class="entry">
        <summary>
          <TurnIcon turn={turn} />
          <span class="entry-goal">{turn.goal}</span>
          <time class="hint" dateTime={at.toISOString()}>
            {at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
          </time>
        </summary>
        <TurnDetails turn={turn} />
        <div class="buttons">
          <Button icon={RotateCcw} onClick={onRepeat}>
            Do it again
          </Button>
          <Button kind="text" icon={Trash2} onClick={onForget}>
            Forget
          </Button>
        </div>
      </details>
    </li>
  );
}

function ClearAll({ onClear }: { onClear: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [isOpen, setOpen] = useState(false);
  useEffect(() => {
    if (isOpen) dialog.current?.showModal();
    else dialog.current?.close();
  }, [isOpen]);
  return (
    <>
      <Button kind="text" icon={Trash2} onClick={() => setOpen(true)}>
        Forget all
      </Button>
      <dialog
        ref={dialog}
        class="dialog"
        aria-label="Forget everything"
        onClose={() => setOpen(false)}
      >
        <p>Forget every goal? This cannot be undone.</p>
        <div class="buttons">
          <Button
            kind="filled"
            icon={Trash2}
            onClick={() => {
              setOpen(false);
              onClear();
            }}
          >
            Forget all
          </Button>
          <Button onClick={() => setOpen(false)}>Keep them</Button>
        </div>
      </dialog>
    </>
  );
}

function byDay(turns: Turn[]): [string, Turn[]][] {
  const days = new Map<string, Turn[]>();
  for (const turn of turns) {
    const day = isToday(turn.started_at)
      ? "Today"
      : new Date(turn.started_at * 1000).toLocaleDateString([], {
          weekday: "long",
          day: "numeric",
          month: "long",
          year: "numeric",
        });
    days.set(day, [...(days.get(day) ?? []), turn]);
  }
  return [...days];
}
