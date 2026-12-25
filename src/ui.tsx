// The shared pieces every page is made of.

import type { LucideIcon } from "lucide-preact";
import type { ComponentChildren, InputHTMLAttributes, Ref } from "preact";
import { createPortal } from "preact/compat";
import { useId, useLayoutEffect, useRef, useState } from "preact/hooks";

/** The theta: a ring with a voice across it. It also marks what the planner wrote. */
export function Mark({ size = 20 }: { size?: number }) {
  return (
    <svg class="mark" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <ellipse cx="12" cy="12" rx="8.5" ry="10" />
      <path d="M8 11.25v1.5M12 8.5v7M16 11.25v1.5" />
    </svg>
  );
}

interface ButtonProps {
  children: ComponentChildren;
  onClick?: () => void;
  icon?: LucideIcon;
  kind?: "filled" | "tonal" | "text";
  type?: "button" | "submit";
  disabled?: boolean;
}

export function Button(props: ButtonProps) {
  const { children, icon: Icon, kind = "tonal", type = "button", ...rest } = props;
  return (
    <button type={type} class={`button ${kind}`} {...rest}>
      {Icon && <Icon size={16} aria-hidden="true" />}
      {children}
    </button>
  );
}

interface IconButtonProps {
  icon: LucideIcon;
  /** Read out, and shown on hover. */
  label: string;
  onClick: () => void;
  pressed?: boolean;
  disabled?: boolean;
}

export function IconButton({ icon: Icon, label, pressed, ...rest }: IconButtonProps) {
  return (
    <Tooltip text={label}>
      <button type="button" class="icon-button" aria-label={label} aria-pressed={pressed} {...rest}>
        <Icon size={18} aria-hidden="true" />
      </button>
    </Tooltip>
  );
}

const TOOLTIP_GAP = 8;

export function Tooltip({ text, children }: { text: string; children: ComponentChildren }) {
  const anchor = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const show = () => setOpen(true);
  const hide = () => setOpen(false);
  return (
    <span
      ref={anchor}
      class="tooltip-anchor"
      onPointerEnter={show}
      onPointerLeave={hide}
      onFocusCapture={show}
      onBlurCapture={hide}
      onClickCapture={hide}
    >
      {children}
      {open && createPortal(<TooltipLabel text={text} anchor={anchor} />, document.body)}
    </span>
  );
}

function TooltipLabel({ text, anchor }: { text: string; anchor: Ref<HTMLSpanElement> }) {
  const label = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const target = anchor && "current" in anchor ? anchor.current?.getBoundingClientRect() : null;
    const box = label.current;
    if (!target || !box) return;
    const above = target.top - box.offsetHeight - TOOLTIP_GAP;
    const centred = target.left + (target.width - box.offsetWidth) / 2;
    const rightmost = window.innerWidth - box.offsetWidth - TOOLTIP_GAP;
    box.style.top = `${above < TOOLTIP_GAP ? target.bottom + TOOLTIP_GAP : above}px`;
    box.style.left = `${Math.max(TOOLTIP_GAP, Math.min(centred, rightmost))}px`;
  }, [anchor]);
  // The control already has this text as its name, so it is not read out twice.
  return (
    <div ref={label} class="tooltip" aria-hidden="true">
      {text}
    </div>
  );
}

interface CardProps {
  icon: LucideIcon;
  title: string;
  children: ComponentChildren;
}

export function Card({ icon: Icon, title, children }: CardProps) {
  const heading = useId();
  return (
    <section class="card" aria-labelledby={heading}>
      <h2 id={heading} class="card-title">
        <Icon size={16} aria-hidden="true" />
        {title}
      </h2>
      <div class="card-body">{children}</div>
    </section>
  );
}

interface RowProps {
  label: string;
  hint?: ComponentChildren;
  /** Gets the id of the label, for the control to name itself with. */
  children: (labelled: { "aria-labelledby": string }) => ComponentChildren;
}

export function Row({ label, hint, children }: RowProps) {
  const id = useId();
  return (
    <div class="row">
      <div class="row-text">
        <div id={id}>{label}</div>
        {hint && <div class="hint">{hint}</div>}
      </div>
      <div class="row-control">{children({ "aria-labelledby": id })}</div>
    </div>
  );
}

interface SwitchProps {
  on: boolean;
  onChange: (on: boolean) => void;
  "aria-labelledby": string;
}

export function Switch({ on, onChange, ...rest }: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      class="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      {...rest}
    >
      <span class="switch-thumb" />
    </button>
  );
}

interface ChoiceProps<Value extends string> {
  value: Value;
  options: readonly (readonly [Value, string])[];
  onChange: (value: Value) => void;
  "aria-labelledby": string;
}

export function Segmented<Value extends string>(props: ChoiceProps<Value>) {
  const { value, options, onChange, ...rest } = props;
  return (
    <div role="radiogroup" class="segmented" {...rest}>
      {options.map(([option, label]) => (
        <label key={option}>
          <input
            type="radio"
            name={rest["aria-labelledby"]}
            checked={option === value}
            onChange={() => onChange(option)}
          />
          <span>{label}</span>
        </label>
      ))}
    </div>
  );
}

export function Select<Value extends string>(props: ChoiceProps<Value>) {
  const { value, options, onChange, ...rest } = props;
  return (
    <select
      class="field select"
      value={value}
      onChange={(event) => onChange(event.currentTarget.value as Value)}
      {...rest}
    >
      {options.map(([option, label]) => (
        <option key={option} value={option}>
          {label}
        </option>
      ))}
    </select>
  );
}

type TextFieldProps = InputHTMLAttributes<HTMLInputElement> & {
  /** Called on Enter and when the field is left, if the text has changed. */
  onSave: (text: string) => void;
  value: string;
};

export function TextField({ value, onSave, ...rest }: TextFieldProps) {
  return (
    <input
      type="text"
      class="field"
      spellcheck={false}
      autocomplete="off"
      // A new saved value replaces what is in the field.
      key={value}
      defaultValue={value}
      onKeyDown={(event) => event.key === "Enter" && event.currentTarget.blur()}
      onBlur={(event) => {
        if (event.currentTarget.value.trim() !== value) onSave(event.currentTarget.value);
      }}
      {...rest}
    />
  );
}
