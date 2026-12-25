# Glossary

The words this project uses for its own things, in code, docs, tickets and PRs.

## A goal and what comes of it

- **Goal**: what the user wants, in their own words, typed or spoken. "Open my notes."
- **Turn**: one goal from the first word to the outcome. The window shows turns, and the history
  keeps them.
- **Plan**: the planner's answer to a goal: a reply and up to twelve steps.
- **Step**: one action and the one thing it acts on, as the planner wrote it. A proposal.
- **Move**: a step the policy has admitted, checked and spelled out. Only moves are carried out.
- **Question**: a move the user has to say yes to, and the reason.
- **Situation**: what the policy knows while it goes through a goal: the window in front, whether
  that is a terminal, whether a key has opened a command line, what has been closed.
- **Queue**: goals waiting for the current one to end, first in, first out.
- **History**: the finished turns, in `~/.thera/history.db`. The window calls it Memory.

## The parts

- **Planner**: the hosted model that turns a goal into a plan, and the client that asks it.
- **Policy**: the rules that admit, refuse or question a step. The security boundary.
- **Engine**: takes goals one at a time through planning, policy, questions and moves.
- **Snapshot**: what is installed and open right now, taken fresh for every plan.
- **Backend**: the Python process with all of the above.
- **Shell**: the Rust process around it: windows, tray, shortcut, and the backend's keeper.
- **Window**: the main window, with the pages Console, Memory and Settings.
- **Chip**: the small window above everything else that the shortcut brings up.
- **Summon**: to call Thera with the shortcut, the tray or `thera --listen`.
- **Provider**: a hosted service: Groq for plans and speech, Deepgram for speech.
