# ADR-0013: The window is built with Vite, Preact and TypeScript

**Status:** Accepted
**Date:** 2026-12-25

## Context

The old window was plain JavaScript that put HTML strings together, without a build step. It had
grown to thousands of lines, escaped text by hand in many places, and knew the backend's messages
only from memory.

## Decision

Preact components in TypeScript, bundled by Vite, with the message types generated from the
backend. Icons come from Lucide, fonts are bundled, and nothing is loaded from the network.

## Consequences

- There is a build step and about ten development dependencies, all locked. Preact is the only
  framework that ships: the whole window is about 75 kB of JavaScript.
- Text from a model, a window title or a command cannot become HTML.
- A changed message breaks `tsc`, not the running app.
- `npm run dev` plays every state in a browser, so the UI can be worked on without Rust.
