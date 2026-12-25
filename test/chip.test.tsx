import { act, cleanup, render, screen } from "@testing-library/preact";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Chip } from "../src/chip-view";
import { Pretend, running, status, turn } from "./pretend";

let backend: Pretend;
const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

beforeEach(async () => {
  vi.useFakeTimers();
  backend = new Pretend();
  render(<Chip bridge={backend} />);
  await backend.says(running, status());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const wait = (milliseconds: number) =>
  act(() => {
    vi.advanceTimersByTime(milliseconds);
  });

test("the chip listens when it is called, follows the goal and leaves again", async () => {
  expect(backend.isShown).toBe(false);
  await backend.summon();
  expect(backend.isShown).toBe(true);
  expect(backend.sent).toEqual([{ type: "listen" }]);
  await backend.says({ type: "microphone", state: "listening", level: 0.4, problem: "" });
  expect(screen.getByText("Listening")).toBeTruthy();
  await wait(20_000);
  expect(backend.isShown).toBe(true);

  await backend.says(
    { type: "microphone", state: "off", level: 0, problem: "" },
    turn("1", "open notes", {
      state: "running",
      took_ms: null,
      steps: [{ label: "Open Notes", state: "running", detail: "" }],
    }),
  );
  expect(screen.getByText("Open Notes")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Stop" }));
  expect(backend.sent.at(-1)).toEqual({ type: "stop" });

  await backend.says(turn("1", "open notes", { reply: "Your notes are open." }));
  expect(screen.getByText("Your notes are open.")).toBeTruthy();
  await wait(5000);
  expect(backend.isShown).toBe(true);
  await wait(2000);
  expect(backend.isShown).toBe(false);
});

test("without voice the chip takes a typed goal", async () => {
  await backend.says(status({ no_voice: "Voice needs a key." }), turn("0", "an old goal"));
  await backend.summon();
  expect(backend.sent).toEqual([]);
  expect(document.activeElement).toBe(screen.getByLabelText("Goal"));
  await wait(20_000);
  expect(backend.isShown).toBe(true);
  await user.keyboard("open notes{Enter}");
  expect(backend.sent).toEqual([{ type: "submit", goal: "open notes" }]);
});

test("a question brings the chip up, politely", async () => {
  await backend.says(
    turn("1", "tidy up", {
      state: "asking",
      took_ms: null,
      questions: [{ label: "Press Delete", reason: "This may delete something." }],
    }),
  );
  expect(backend.isShown).toBe(true);
  expect(backend.shown.at(-1)?.polite).toBe(true);
  expect(screen.getByText("tidy up")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Allow" }));
  expect(backend.sent).toEqual([{ type: "answer", turn: "1", allow: true }]);
  await backend.says(turn("1", "tidy up", { reply: "Tidied up." }));
  expect(screen.getByText("Tidied up.")).toBeTruthy();
  await wait(7000);
  expect(backend.isShown).toBe(false);
});

test("Escape closes the chip and the microphone", async () => {
  await backend.summon();
  await backend.says({ type: "microphone", state: "listening", level: 0, problem: "" });
  await user.keyboard("{Escape}");
  expect(backend.sent.at(-1)).toEqual({ type: "cancel_listening" });
  expect(backend.isShown).toBe(false);
});

test("a sentence that was not understood is explained", async () => {
  await backend.summon();
  await backend.says({
    type: "microphone",
    state: "off",
    level: 0,
    problem: "Thera heard nothing.",
  });
  expect(screen.getByText("Thera heard nothing.")).toBeTruthy();
});

test("what a command printed is there to read, for longer than a sentence", async () => {
  await backend.summon();
  await backend.says(
    turn("1", "how full is my disk", {
      reply: "Checking the disk.",
      steps: [{ label: "Run df -h", state: "done", detail: "/dev/sda1  80G  41%" }],
    }),
  );
  expect(screen.getByText(/80G/)).toBeTruthy();
  await wait(15_000);
  expect(backend.isShown).toBe(true);
  await wait(6000);
  expect(backend.isShown).toBe(false);
});
