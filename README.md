# Thera

Tell your Linux desktop what to do, by typing or by voice.

![Thera's window: a goal, its steps, and a question before the risky one](docs/design/window-light.png)

Press Ctrl+Space anywhere and say or type a goal, such as "open YouTube and look for lofi",
"put my browser on the left half" or "how full is my disk?". Thera asks a hosted language model
for a plan, checks every step against its own rules, asks you about the risky ones, and carries
the rest out.

## What it can do

- **Open** apps, web pages, files and folders.
- **Arrange windows**: focus, close, minimize, maximize, left half, right half.
- **Type and press keys** in the window you are in, or in one it has just opened.
- **Look things up** with a few read-only commands, such as `df`, `ls` and `uptime`.
- **Take the next goal while it is busy**: goals wait in a queue. "Stop" stops, and
  "actually, …" replaces what it is doing.
- **Remember** what you asked and what came of it, in a searchable history on your machine.

## What it asks about first

Text and keys that go to a terminal, text for a launcher or an address bar, sites you did not
name, pressing Enter or closing a window when you did not say so, the Delete key, and system
shortcuts. Programs in your files and commands outside the short list are refused.

The rules are code in [`policy.py`](backend/thera/policy.py), and the model cannot change them.

## Install

You need an X11 session on Ubuntu 24.04, Debian 13 or newer, or another distribution of the same
age, on a 64-bit Intel or AMD machine.

Download a file from the [latest release](https://github.com/ActualLearner/thera/releases/latest):

```bash
sudo apt install ./Thera_1.0.0_amd64.deb      # Debian, Ubuntu, Mint
```

```bash
chmod +x Thera_1.0.0_amd64.AppImage           # any other distribution
./Thera_1.0.0_amd64.AppImage
```

Start Thera from your app menu and paste a Groq key when it asks. A
[free Groq account](https://console.groq.com/keys) is enough: it covers planning and speech,
with a daily limit on both. A [Deepgram](https://console.deepgram.com) key is optional and only
changes who turns your speech into text; in our tests Groq was the quicker one.

Closing the window leaves Thera in the tray. Quit from there or from Settings.

## Good to know

- **Wayland:** Thera opens apps, links and files there, but Wayland does not let it move windows
  or type. It says so when a goal needs that. The shortcut needs a hand too: Settings shows the
  command to bind in your system settings.
- **Voice** is in English. The microphone is open only while Thera shows "Listening", and a pause
  ends the sentence.
- **Thera does not see your screen.** It cannot click buttons or read pages.

## What leaves your machine

With each goal, the planner (Groq) gets the goal, the names of your apps and main folders, the
titles of your open windows, and a few earlier goals with what came of them. A title can contain
anything, so Settings can leave titles out. Speech goes to Deepgram if you gave it a key, otherwise
to Groq. What commands print and what is in your files stay here.

Settings, keys, history and the log are in `~/.thera`. The key and history files are readable
only by you. There is no telemetry.

## When something goes wrong

Thera names the cause and the way out in the window: a missing or rejected key, a used-up limit, a
model that is gone, no connection, no microphone. The log is `~/.thera/log.txt`; it holds no goals
and no keys. [Maintenance](docs/maintenance.md) covers the rest, such as choosing another model or
server.

## Work on it

```bash
scripts/setup       # once per checkout
scripts/dev         # run it from source
scripts/check       # everything CI runs
```

Start with [`docs/README.md`](docs/README.md). Agents start with [`AGENTS.md`](AGENTS.md).

## Licence

Proprietary, see [`LICENSE`](LICENSE).
