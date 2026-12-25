# Design

Calm: flat surfaces, soft ink, one thing asking for attention. The console is a page of plain
text, and the only strong colour on it is what you can press or have to answer.

![The console in dark](window-dark.png)

## Rules

- **Two colours mean something.** Amber is what to press, or what needs you. Teal is what worked.
  There is no red: stopping and failing are normal and are said in words.
- **One weight.** Hierarchy comes from size (13, 15, 17, 26 px) and from two inks. The fonts ship
  in regular only.
- **One radius**, 12 px. A corner inside another corner shares its centre: outer radius = inner
  radius + the gap.
- **Fills, not strokes or shadows.** A filled button for the one thing to do, a tonal one for the
  next, text for the rest. Titled cards sit on a tinted band.
- **Mono only for what lines up in columns or is read letter by letter**: what a command printed,
  keys, addresses.
- **Sentence case**, and sentences that say what to do next.
- **Icons are Lucide**, sized with the text beside them and centred on its line. Only the mark is
  our own.
- **Tooltips** are the one in `ui.tsx`. Every icon button has one.
- **An approval shows everything it approves**, uncut, and its button never has the focus.
- **A control exists only if it works.** An unknown state is called unknown.

Colours, sizes and radii are in `src/tokens.css`, and components use only those names. Check
contrast in light mode, where it is hardest: 4.5:1 for text.

## The mark

An oval with three strokes: a mask with eyes and a mouth, which are also a voice's levels. The
source is `src/public/mark.svg`; the app icons in `src-tauri/icons` put it on `#231e1a`.

## Looking at it

`npm run dev`, then `http://localhost:5173/?scene=asking&theme=dark`. The scenes are listed in
`src/demo.ts`: `setup`, `welcome`, `running`, `asking`, `stopped`, `listening`, `transcribing`,
`failed`, `notice`. Add `&page=memory` or `&page=settings`; the chip is at `/chip.html`.

A change is done when it has been looked at in light and dark, in the real app too:
`scripts/virtual-desktop`, because WebKitGTK is not Chrome.
