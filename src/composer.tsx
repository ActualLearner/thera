import { CircleStop, Mic, SendHorizontal, X } from "lucide-preact";
import { useCallback, useEffect, useRef } from "preact/hooks";
import type { Bridge } from "./bridge";
import type { Microphone, Status } from "./protocol";
import { needsKey } from "./state";
import { Button, IconButton } from "./ui";

interface ComposerProps {
  bridge: Bridge;
  status: Status;
  microphone: Microphone;
  isBusy: boolean;
  draft: string;
  setDraft: (text: string) => void;
}

export function Composer({ bridge, status, microphone, isBusy, draft, setDraft }: ComposerProps) {
  const field = useRef<HTMLTextAreaElement>(null);
  const isListening = microphone.state !== "off";

  const canPlan = !needsKey(status);
  useEffect(() => {
    if (!isListening && canPlan) field.current?.focus();
  }, [isListening, canPlan]);

  // The field grows with its text, up to the limit in the style sheet.
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new draft needs a new height
  useEffect(() => {
    if (!field.current) return;
    field.current.style.height = "auto";
    field.current.style.height = `${field.current.scrollHeight}px`;
  }, [draft, isListening]);

  const answersByVoice = status.settings.voice && !status.no_voice;
  useEffect(
    () =>
      bridge.onSummon(() => {
        if (answersByVoice) bridge.send({ type: "listen" });
        else field.current?.focus();
      }),
    [bridge, answersByVoice],
  );

  const backOut = useCallback(() => {
    if (isListening) bridge.send({ type: "cancel_listening" });
    else if (isBusy) bridge.send({ type: "stop" });
  }, [bridge, isListening, isBusy]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && backOut();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [backOut]);

  const submit = () => {
    if (!draft.trim()) return;
    bridge.send({ type: "submit", goal: draft });
    setDraft("");
  };

  return (
    <>
      <form
        class="composer"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        {isListening ? (
          <Listening bridge={bridge} microphone={microphone} />
        ) : (
          <>
            <textarea
              ref={field}
              rows={1}
              aria-label="Goal"
              placeholder={isBusy ? "What next?" : "Tell Thera what to do"}
              value={draft}
              onInput={(event) => setDraft(event.currentTarget.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
                event.preventDefault();
                submit();
              }}
            />
            <div class="buttons">
              <IconButton
                icon={Mic}
                label={status.no_voice || "Speak"}
                disabled={status.no_voice !== ""}
                onClick={() => bridge.send({ type: "listen" })}
              />
              {isBusy && (
                <Button icon={CircleStop} onClick={() => bridge.send({ type: "stop" })}>
                  Stop
                </Button>
              )}
              <Button kind="filled" type="submit" icon={SendHorizontal} disabled={!draft.trim()}>
                {isBusy ? "Queue" : "Send"}
              </Button>
            </div>
          </>
        )}
      </form>
      <p class="hint composer-hint">{microphone.problem || shortcutHint(status)}</p>
    </>
  );
}

function shortcutHint({ settings, no_voice }: Status): string {
  const line = "Shift+Enter starts a new line.";
  if (settings.shortcut === "none") return line;
  const does = settings.voice && !no_voice ? "listens" : "opens Thera";
  return `${line} ${settings.shortcut} ${does} from anywhere.`;
}

function Listening({ bridge, microphone }: { bridge: Bridge; microphone: Microphone }) {
  const isWriting = microphone.state === "transcribing";
  return (
    <>
      <div class="listening" role="status">
        <Meter level={isWriting ? 0 : microphone.level} />
        {isWriting ? "Writing down what you said" : "Listening"}
      </div>
      <div class="buttons">
        <IconButton
          icon={X}
          label="Cancel (Escape)"
          onClick={() => bridge.send({ type: "cancel_listening" })}
        />
        {!isWriting && (
          <Button
            kind="filled"
            icon={SendHorizontal}
            onClick={() => bridge.send({ type: "listen" })}
          >
            Done
          </Button>
        )}
      </div>
    </>
  );
}

const BARS = [0.45, 0.8, 1, 0.7, 0.4];

/** The bars of the mark, moving with the voice. */
export function Meter({ level }: { level: number }) {
  return (
    <span class="meter" aria-hidden="true">
      {BARS.map((share) => (
        <span key={share} style={{ transform: `scaleY(${0.2 + 0.8 * level * share})` }} />
      ))}
    </span>
  );
}
