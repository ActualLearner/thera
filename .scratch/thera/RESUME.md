# Resume note

Nothing is in progress. Thera 1.0 is finished, and there is no open ticket.

The release `v1.0.0` is a draft on GitHub, made and tested by the Release workflow. The README's
download link works once the owner publishes it.

- What it does and what was cut: `docs/adr/0010-scope-of-1.0.md`.
- How the work to get there went: [ticket 31](issues/31-finish-1.0.md).
- New work: write a ticket in `issues/`, numbered from 37, and say here what is in progress.

## Not tested, and why

- **A real microphone and a real desktop session.** The work was done by an agent, which had to
  keep its hands off the user's screen and microphone. Everything ran on virtual desktops (KWin
  and Openbox) with generated speech.
- **Wayland.** The code says what does not work there, but nobody has looked at it.
- **More than one screen, and high-density screens.** The chip's position has a unit test only.

## Ideas, none of them promised

- Clicking buttons in apps, through the accessibility tree, with a question that names the button.
- Other languages: the speech setting and the phrases in `hearing.py` are English.
