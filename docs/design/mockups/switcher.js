// Thera mockup chrome. Every interaction here is a promise the shipped HUD
// must keep — so the mockup only shows behaviours that ship.
(function () {
  const root = document.documentElement;
  const params = new URLSearchParams(location.search);

  // --- theme, persisted across pages -------------------------------
  const forcedTheme = params.get("theme");
  root.dataset.theme =
    forcedTheme === "light" || forcedTheme === "dark"
      ? forcedTheme
      : localStorage.getItem("thera-mock-theme") || "dark";

  function paintTheme() {
    const light = root.dataset.theme === "light";
    const btn = document.querySelector("[data-theme-toggle]");
    if (!btn) return;
    const label = btn.querySelector("[data-theme-label]");
    if (label) label.textContent = light ? "Dark" : "Light";
    btn.setAttribute("aria-label", light ? "Switch to dark theme" : "Switch to light theme");
  }

  function onReady(fn) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", fn, { once: true });
    } else {
      fn();
    }
  }

  paintTheme();

  onReady(function () {
    const themeBtn = document.querySelector("[data-theme-toggle]");
    if (themeBtn) {
      themeBtn.addEventListener("click", function () {
        root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
        localStorage.setItem("thera-mock-theme", root.dataset.theme);
        paintTheme();
      });
    }

    // --- current page in the rail ----------------------------------
    const here = location.pathname.split("/").pop() || "console.html";
    document.querySelectorAll(".nav a").forEach(function (a) {
      if (a.getAttribute("href") === here) a.setAttribute("aria-current", "page");
    });

    // --- open the transcript on the live turn, not on old history ---
    const chatScroll = document.querySelector(".chat-scroll");
    if (chatScroll && params.get("scroll") !== "top") {
      const pinToLive = function () {
        chatScroll.scrollTop = chatScroll.scrollHeight;
      };
      const markScrolled = function () {
        chatScroll.classList.toggle("is-scrolled", chatScroll.scrollTop > 4);
      };
      chatScroll.addEventListener("scroll", markScrolled, { passive: true });
      pinToLive();
      requestAnimationFrame(pinToLive);
      setTimeout(function () {
        pinToLive();
        markScrolled();
      }, 450);
    }

    // --- copy: copies the real export line or path, confirms in place
    document.querySelectorAll("[data-copy]").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const original = btn.innerHTML;
        try {
          await navigator.clipboard.writeText(btn.getAttribute("data-copy"));
          btn.textContent = "Copied";
        } catch (err) {
          btn.textContent = "Copy failed";
        }
        btn.classList.add("copied");
        setTimeout(function () {
          btn.innerHTML = original;
          btn.classList.remove("copied");
        }, 1600);
      });
    });

    // --- dialogs ----------------------------------------------------
    document.querySelectorAll("[data-open-dialog]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const dlg = document.querySelector(btn.getAttribute("data-open-dialog"));
        if (!dlg) return;
        const gate = btn.getAttribute("data-gate-target");
        if (gate) dlg._trigger = document.querySelector(gate);
        dlg.showModal();
      });
    });
    document.querySelectorAll("[data-close-dialog]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const dlg = btn.closest("dialog");
        if (dlg) dlg.close();
      });
    });

    // --- vision switch is gated behind its disclosure ---------------
    document.querySelectorAll("input[data-gate-dialog]").forEach(function (box) {
      box.addEventListener("click", function () {
        if (!box.checked) return; // turning off needs no ceremony
        box.checked = false;
        const dlg = document.querySelector(box.getAttribute("data-gate-dialog"));
        if (!dlg) return;
        dlg._trigger = box;
        dlg.showModal();
      });
    });
    document.querySelectorAll("[data-confirm-gate]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const dlg = btn.closest("dialog");
        if (dlg && dlg._trigger) dlg._trigger.checked = true;
        if (dlg) dlg.close();
      });
    });

    // --- run cards expand and collapse ------------------------------
    document.querySelectorAll("[data-run-toggle]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const run = btn.closest(".run");
        if (!run) return;
        const open = run.dataset.open !== "true";
        run.dataset.open = open ? "true" : "false";
        btn.setAttribute("aria-expanded", String(open));
      });
    });

    // --- stop aborts the running turn -------------------------------
    // --- composer follows the run: Queue while a turn runs, Send when idle
    const sendBtn = document.querySelector("[data-send]");
    const enterHint = document.querySelector("[data-enter-hint]");
    const goalArea = document.querySelector(".composer textarea");
    const queueHint = document.querySelector("[data-queue-hint]");
    const queueNote = document.querySelector(".queue-note");

    function setRunning(running) {
      if (sendBtn) sendBtn.textContent = running ? "Queue" : "Send";
      if (enterHint) enterHint.textContent = running ? "to queue" : "to send";
      if (goalArea) {
        goalArea.placeholder = running
          ? "Queue a goal for after this turn…"
          : "Type a goal…";
      }
      if (queueHint) queueHint.hidden = !running;
      if (queueNote) queueNote.textContent = running ? "runs after this turn" : "runs next";
    }

    function stopRun(btn) {
      const run = btn.closest(".run");
      if (!run) return;
      btn.disabled = true;
      btn.textContent = "Stopping…";
      setTimeout(function () {
        const icon = run.querySelector(".run-icon");
        if (icon) {
          icon.className = "run-icon";
          icon.innerHTML =
            '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="6" cy="6" r="3.4"/></svg>';
        }
        const title = run.querySelector(".run-title");
        if (title) title.innerHTML = 'Stopped by you <span class="of">· 2 of 3 steps</span>';
        const meta = run.querySelector(".run-meta");
        if (meta) meta.textContent = "09:52";
        const running = run.querySelector(".step.running");
        if (running) {
          running.classList.remove("running");
          running.classList.add("pending");
          const mark = running.querySelector(".mark");
          if (mark) mark.innerHTML = "";
          const dur = running.querySelector(".dur");
          if (dur) dur.textContent = "not run";
        }
        btn.remove();
        const hint = run.parentElement.querySelector(".run-hint");
        if (hint) hint.remove();
        setRunning(false);
      }, 700);
    }

    document.querySelectorAll("[data-stop]").forEach(function (btn) {
      btn.addEventListener("click", function () { stopRun(btn); });
    });

    // review hook: the idle composer (Send, no interrupt hint)
    if (params.get("state") === "idle") {
      const live = document.querySelector("[data-stop]");
      if (live) stopRun(live);
      const partial = document.querySelector(".prompt.live");
      if (partial) partial.closest(".turn").remove();
    }

    // Alt+M is the interrupt contract shown in the queue. The HUD promotes the
    // first queued goal; the mockup stops at the interrupt.
    document.addEventListener("keydown", function (e) {
      if (!e.altKey || e.key.toLowerCase() !== "m") return;
      const stop = document.querySelector("[data-stop]");
      if (stop && !stop.disabled) {
        e.preventDefault();
        stopRun(stop);
      }
    });

    // --- queue: remove one, or add from the composer ----------------
    const queue = document.querySelector("[data-queue]");
    const queueList = document.querySelector("[data-queue-list]");
    const queueCount = document.querySelector("[data-queue-count]");

    function wireRemove(btn) {
      btn.addEventListener("click", function () {
        const item = btn.closest(".queue-item");
        if (!item || !queueList) return;
        item.classList.add("removing");
        setTimeout(function () {
          item.remove();
          const left = queueList.querySelectorAll(".queue-item").length;
          if (queueCount) queueCount.textContent = String(left);
          if (left === 0 && queue) queue.hidden = true;
        }, 160);
      });
    }
    document.querySelectorAll("[data-queue-remove]").forEach(wireRemove);

    function addQueuedGoal(text) {
      if (!queue || !queueList) return;
      const item = document.createElement("div");
      item.className = "queue-item";
      const goal = document.createElement("span");
      goal.className = "q-goal";
      goal.textContent = text;
      const remove = document.createElement("button");
      remove.className = "q-remove";
      remove.type = "button";
      remove.setAttribute("aria-label", "Remove queued goal: " + text);
      remove.innerHTML =
        '<svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6"/></svg>';
      wireRemove(remove);
      item.appendChild(goal);
      item.appendChild(remove);
      queueList.appendChild(item);
      queue.hidden = false;
      if (queueCount) queueCount.textContent = String(queueList.querySelectorAll(".queue-item").length);
    }

    // --- composer grows with its content ----------------------------
    document.querySelectorAll(".composer textarea").forEach(function (area) {
      function grow() {
        area.style.height = "auto";
        area.style.height = Math.min(area.scrollHeight, 132) + "px";
      }
      area.addEventListener("input", grow);
      area.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          const form = area.closest("form");
          if (form) form.requestSubmit();
        }
      });
      grow();
    });

    document.querySelectorAll("[data-composer]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        const area = form.querySelector("textarea");
        if (!area) return;
        const text = area.value.trim();
        if (!text) return;
        addQueuedGoal(text);
        area.value = "";
        area.style.height = "auto";
        area.focus();
      });
    });

    // --- episode search filters the visible log ----------------------
    document.querySelectorAll("[data-filter]").forEach(function (input) {
      const items = Array.from(document.querySelectorAll("[data-filter-item]"));
      const count = document.querySelector("[data-filter-count]");
      const empty = document.querySelector("[data-filter-empty]");
      const clear = document.querySelector("[data-filter-clear]");
      function apply() {
        const q = input.value.trim().toLowerCase();
        let shown = 0;
        items.forEach(function (item) {
          const hit = !q || (item.getAttribute("data-text") || "").toLowerCase().includes(q);
          item.hidden = !hit;
          if (hit) shown += 1;
        });
        if (count) count.textContent = shown + (shown === 1 ? " episode" : " episodes");
        if (empty) empty.hidden = shown !== 0;
        document.querySelectorAll(".day").forEach(function (day) {
          const any = day.querySelector("[data-filter-item]:not([hidden])");
          day.hidden = !any;
        });
      }
      input.addEventListener("input", apply);
      if (clear) {
        clear.addEventListener("click", function () {
          input.value = "";
          apply();
          input.focus();
        });
      }
    });

    // --- episode detail ---------------------------------------------
    const epDlg = document.getElementById("episode-dialog");
    document.querySelectorAll("[data-episode]").forEach(function (row) {
      row.addEventListener("click", function () {
        if (!epDlg) return;
        const d = row.dataset;
        epDlg.querySelector("[data-ep-time]").textContent = d.time || "";
        epDlg.querySelector("[data-ep-quote]").textContent = d.quote || "";
        epDlg.querySelector("[data-ep-result]").textContent = d.result || "";
        const resultTag = epDlg.querySelector("[data-ep-tag]");
        resultTag.textContent = d.tag || "result";
        resultTag.className = "tag " + (d.tone || "stop");
        epDlg.querySelector("[data-ep-detail]").textContent = d.detail || "";
        const list = epDlg.querySelector("[data-ep-steps]");
        list.innerHTML = "";
        (d.steps || "").split("|").filter(Boolean).forEach(function (step) {
          const li = document.createElement("li");
          li.textContent = step;
          list.appendChild(li);
        });
        epDlg.showModal();
      });
    });

    // --- chip state preview -----------------------------------------
    const stage = document.querySelector("[data-chip-stage]");
    if (stage) {
      const live = document.getElementById("chip-status");
      const buttons = document.querySelectorAll("[data-chip-state]");
      const stateParam = params.get("state");
      if (stateParam && stage.querySelector('.chip[data-state="' + stateParam + '"]')) {
        stage.dataset.chip = stateParam;
        buttons.forEach(function (b) {
          b.setAttribute("aria-pressed", String(b.getAttribute("data-chip-state") === stateParam));
        });
      }
      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () {
          const state = btn.getAttribute("data-chip-state");
          stage.dataset.chip = state;
          buttons.forEach(function (b) {
            b.setAttribute("aria-pressed", String(b === btn));
          });
          if (live) live.textContent = "Previewing " + btn.getAttribute("data-chip-label") + " state.";
        });
      });

      const toggle = document.querySelector("[data-toggle-composer]");
      function setComposer(open) {
        stage.dataset.composer = open ? "open" : "closed";
        if (toggle) {
          toggle.setAttribute("aria-expanded", String(open));
          const label = toggle.querySelector("span");
          if (label) label.textContent = open ? "Collapse composer" : "Expand composer";
        }
      }
      if (toggle) {
        toggle.addEventListener("click", function () {
          setComposer(stage.dataset.composer !== "open");
        });
      }
      stage.querySelectorAll(".chip").forEach(function (chip) {
        chip.addEventListener("click", function () {
          setComposer(true);
          const input = stage.querySelector(".mini-composer input");
          if (input) input.focus();
        });
      });
      document.addEventListener("keydown", function (e) {
        if (e.ctrlKey && e.code === "Space") {
          e.preventDefault();
          setComposer(stage.dataset.composer !== "open");
        } else if (e.key === "Escape" && stage.dataset.composer === "open") {
          setComposer(false);
        }
      });
      if (params.get("composer") === "open") setComposer(true);
    }

    // --- settings index follows the scroll position -----------------
    const tocLinks = Array.from(document.querySelectorAll(".settings-toc a"));
    const scroller = document.querySelector(".main-scroll");
    if (tocLinks.length && scroller) {
      const sections = tocLinks
        .map(function (a) { return document.querySelector(a.getAttribute("href")); })
        .filter(Boolean);
      function spy() {
        const threshold = scroller.getBoundingClientRect().top + 110;
        let current = sections[0];
        sections.forEach(function (section) {
          if (section.getBoundingClientRect().top <= threshold) current = section;
        });
        tocLinks.forEach(function (a) {
          const on = current && a.getAttribute("href") === "#" + current.id;
          if (on) a.setAttribute("aria-current", "location");
          else a.removeAttribute("aria-current");
        });
      }
      scroller.addEventListener("scroll", spy, { passive: true });
      spy();
    }

    // --- provider keys: connect, test, replace, remove ---------------
    const keyCard = document.querySelector("[data-keys]");
    const keyDialog = document.getElementById("key-dialog");
    const keyInput = document.getElementById("key-input");
    const keySave = keyDialog ? keyDialog.querySelector("[data-save-key]") : null;
    const keyTitle = keyDialog ? keyDialog.querySelector("[data-key-title]") : null;
    const keySub = keyDialog ? keyDialog.querySelector("[data-key-sub]") : null;
    const removeDialog = document.getElementById("key-remove-dialog");
    const removeSub = removeDialog ? removeDialog.querySelector("[data-key-remove-sub]") : null;
    const removeConfirm = removeDialog ? removeDialog.querySelector("[data-confirm-key-remove]") : null;

    if (keyCard && keyDialog) {
      let activeRow = null;
      const keyRows = function () {
        return Array.from(document.querySelectorAll("[data-key-leg]"));
      };

      function clockLabel() {
        const now = new Date();
        return String(now.getHours()).padStart(2, "0") + ":" + String(now.getMinutes()).padStart(2, "0");
      }
      function tailOf(row) {
        if (row.dataset.tail) return row.dataset.tail;
        const text = row.querySelector("[data-key-mask]").textContent || "";
        return text.replace(/^[^a-z0-9]+/i, "").slice(-4) || "key";
      }
      function absentLine(row) {
        const label = row.getAttribute("data-label");
        if (label === "speech to text") return "voice turns end stopped until a key is added";
        if (label === "classifier") return "labels fall back to the VAD floor until a key is added";
        return "goals end stopped until a key is added";
      }
      function countKeys() {
        const rows = keyRows();
        const isStored = (row) => row.querySelector("[data-key-tag]").textContent !== "absent";
        const isUp = (row) => {
          const tag = row.querySelector("[data-key-tag]").textContent;
          return tag !== "absent" && tag !== "rejected";
        };
        const stored = rows.filter(isStored);
        const up = rows.filter(isUp);
        document.querySelectorAll("[data-key-count]").forEach(function (el) {
          el.textContent = String(stored.length);
        });
        const headCount = document.querySelector("[data-legs-count]");
        const headStatus = document.querySelector("[data-legs-status]");
        if (headCount) {
          headCount.textContent = up.length + (up.length === 1 ? " leg up" : " legs up");
        }
        if (headStatus) {
          headStatus.className = "status " + (up.length === rows.length ? "live" : up.length ? "attention" : "");
        }
        rows.forEach(function (row) {
          const link = document.querySelector('[data-rail-leg="' + row.getAttribute("data-rail") + '"]');
          if (!link) return;
          const tag = row.querySelector("[data-key-tag]").textContent;
          const state = link.querySelector(".leg-state");
          const dot = link.querySelector(".dot");
          if (tag === "absent") {
            state.textContent = "absent";
            dot.className = "dot";
          } else if (tag === "rejected") {
            state.textContent = "rejected";
            dot.className = "dot warn";
          } else if (tag === "fallback") {
            state.textContent = "fallback";
            dot.className = "dot warn";
          } else {
            state.textContent = "live";
            dot.className = "dot live";
          }
        });
      }
      function applyState(row, state, opts) {
        opts = opts || {};
        const tag = row.querySelector("[data-key-tag]");
        const mask = row.querySelector("[data-key-mask]");
        const src = row.querySelector("[data-key-src]");
        const probe = row.querySelector("[data-key-probe]");
        const actions = row.querySelector(".key-actions");
        const tail = opts.tail || tailOf(row);
        if (tail) row.dataset.tail = tail;

        if (state === "absent") {
          tag.className = "tag stop";
          tag.textContent = "absent";
          mask.textContent = "no key";
          mask.classList.add("is-absent");
          src.innerHTML = '<span class="dot"></span>absent';
          probe.textContent = absentLine(row);
          actions.innerHTML =
            '<button class="btn btn-sm btn-primary" type="button" data-key-connect>Connect</button>';
        } else if (state === "testing") {
          tag.className = "tag warn";
          tag.textContent = "testing…";
          mask.textContent = "••••••••" + tail;
          mask.classList.remove("is-absent");
          src.innerHTML = '<span class="dot warn"></span>key file';
          probe.textContent = "testing the key…";
          actions.innerHTML = '<button class="btn btn-sm" type="button" disabled>Testing…</button>';
        } else if (state === "rejected") {
          tag.className = "tag warn";
          tag.textContent = "rejected";
          mask.textContent = "••••••••" + tail;
          mask.classList.remove("is-absent");
          src.innerHTML = '<span class="dot warn"></span>key file';
          probe.textContent = "provider rejected the key";
          actions.innerHTML =
            '<button class="btn btn-sm" type="button" data-key-test>Test</button>' +
            '<button class="btn btn-sm" type="button" data-key-replace>Replace</button>' +
            '<button class="btn btn-sm btn-quiet" type="button" data-key-remove>Remove</button>';
        } else {
          const isFallback = row.getAttribute("data-role") === "fallback";
          tag.className = isFallback ? "tag warn" : "tag ok";
          tag.textContent = isFallback ? "fallback" : "live";
          mask.textContent = "••••••••" + tail;
          mask.classList.remove("is-absent");
          src.innerHTML = '<span class="dot ok"></span>key file';
          probe.textContent = opts.probed || "probed " + clockLabel();
          actions.innerHTML =
            '<button class="btn btn-sm" type="button" data-key-test>Test</button>' +
            '<button class="btn btn-sm" type="button" data-key-replace>Replace</button>' +
            '<button class="btn btn-sm btn-quiet" type="button" data-key-remove>Remove</button>';
        }
        countKeys();
      }
      function openKey(row, mode) {
        activeRow = row;
        keyTitle.textContent =
          (mode === "replace" ? "Replace the " : "Connect the ") +
          row.getAttribute("data-label") +
          " key";
        keySub.textContent = row.getAttribute("data-provider") + " · " + row.getAttribute("data-env");
        keyInput.value = "";
        keySave.disabled = true;
        keyDialog.showModal();
        setTimeout(function () {
          keyInput.focus();
        }, 30);
      }

      keyInput.addEventListener("input", function () {
        keySave.disabled = keyInput.value.trim().length === 0;
      });

      keySave.addEventListener("click", function () {
        const value = keyInput.value.trim();
        if (!value || !activeRow) return;
        const row = activeRow;
        keyDialog.close();
        applyState(row, "testing");
        setTimeout(function () {
          applyState(row, "live", { tail: value.slice(-4), probed: "probed " + clockLabel() });
        }, 900);
      });

      keyCard.addEventListener("click", function (e) {
        const test = e.target.closest("[data-key-test]");
        const replace = e.target.closest("[data-key-replace]");
        const connect = e.target.closest("[data-key-connect]");
        const remove = e.target.closest("[data-key-remove]");
        if (!test && !replace && !connect && !remove) return;
        const row = e.target.closest("[data-key-leg]");
        if (!row) return;
        if (test) {
          applyState(row, "testing");
          setTimeout(function () {
            applyState(row, "live", { probed: "probed " + clockLabel() });
          }, 800);
        } else if (replace || connect) {
          openKey(row, replace ? "replace" : "connect");
        } else if (remove) {
          activeRow = row;
          removeSub.textContent =
            row.getAttribute("data-provider") + " · " + row.getAttribute("data-env");
          removeDialog.showModal();
        }
      });

      if (removeConfirm) {
        removeConfirm.addEventListener("click", function () {
          if (activeRow) {
            delete activeRow.dataset.tail;
            applyState(activeRow, "absent");
          }
          removeDialog.close();
        });
      }

      // review hooks: any key state can be screenshotted without clicking
      if (params.get("keys") === "absent") {
        keyRows().forEach(function (row) { applyState(row, "absent"); });
      } else if (params.get("keys") === "rejected") {
        applyState(keyRows()[0], "rejected", { tail: "7f2a" });
      }
      if (params.get("key") === "connect") {
        applyState(keyRows()[2], "absent");
        openKey(keyRows()[2], "connect");
      } else if (params.get("key") === "remove") {
        activeRow = keyRows()[2];
        removeSub.textContent =
          activeRow.getAttribute("data-provider") + " · " + activeRow.getAttribute("data-env");
        removeDialog.showModal();
      }
      if (params.get("scroll") === "providers") {
        const providers = document.getElementById("providers");
        if (providers) providers.scrollIntoView({ block: "start" });
      }
    }

    // --- hash links land inside the scroll region, not the locked document
    if (location.hash.length > 1) {
      const target = document.getElementById(location.hash.slice(1));
      if (target) {
        target.scrollIntoView({ block: "start" });
      }
    }

    // --- rescan is a real action; the mockup stops at "scanning" ----
    document.querySelectorAll("[data-rescan]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        btn.disabled = true;
        const label = btn.textContent;
        btn.textContent = "Scanning…";
        setTimeout(function () {
          btn.disabled = false;
          btn.textContent = label;
        }, 1200);
      });
    });
  });
})();
