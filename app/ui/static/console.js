// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The console panel: xterm.js on one side, a websocket to this node on the
// other, and nothing in between. The shell opens on this machine or on another
// entry of the inventory, named in the `host` parameter, and a guest's serial
// console is named in `serial`; the node resolves either to an address and a
// command. The bytes the terminal draws are the bytes that came off the pseudo
// terminal, which is why the socket is binary in that direction and JSON in
// the other.
//
// The panel says what the console is every time it is opened, because a shell
// is the one place in this UI where what an operator does is not recorded
// anywhere and is not part of the desired state.

const Console = (function () {
  const FIT_DEBOUNCE_MS = 120;
  const NOMINAL_FONT_PX = 13;

  // The page's own palette. xterm.js paints its own background, so leaving it
  // to the library means a black rectangle in the middle of the panel. Read
  // from the stylesheet, where the frame around the terminal reads the same
  // four tokens, so the panel and the terminal inside it cannot drift apart.
  //
  // The four are the same in both palettes, which is why nothing here listens
  // for a change of theme. What the terminal draws is what a shell and an
  // Ansible run wrote for a terminal, in the sixteen ANSI colours of one, and
  // those are chosen against a dark ground. Remapping them for a light page
  // would be rewriting output this service is meant to pass through untouched.
  function palette() {
    const style = getComputedStyle(document.documentElement);
    const token = (name) => style.getPropertyValue(name).trim();
    return {
      background: token("--console-bg"),
      foreground: token("--console-ink"),
      cursor: token("--console-cursor"),
      selectionBackground: token("--console-select"),
    };
  }

  const RANKS = { viewer: 0, operator: 1, admin: 2 };

  let terminal = null;
  let fitAddon = null;
  let socket = null;
  let fitTimer = null;
  let allowed = false;
  // What the last description offered, and the name the panel is open on, so
  // Reconnect goes back to the same machine.
  let targets = [];
  let current = null;
  // The guest whose serial console the panel is open on, or null for a shell.
  let serial = null;

  function element(id) {
    return document.getElementById(id);
  }

  function state(text, kind) {
    const node = element("console-state");
    node.textContent = text;
    node.className = "console-state" + (kind ? " " + kind : "");
  }

  function isOpen() {
    return socket !== null && socket.readyState === WebSocket.OPEN;
  }

  function send(message) {
    if (isOpen()) {
      socket.send(JSON.stringify(message));
    }
  }

  // The one type size in this UI a stylesheet cannot set: xterm draws its cells
  // into a canvas and takes the size as a number. Read off the root font size,
  // which is the dial the rest of the interface is scaled by, so the terminal
  // holds the same density as everything around it and shows as many columns.
  function terminalFontSize() {
    const root = parseFloat(
      window.getComputedStyle(document.documentElement).fontSize
    );
    return NOMINAL_FONT_PX * (root / 16);
  }

  function ensureTerminal() {
    if (terminal !== null) {
      return terminal;
    }
    terminal = new Terminal({
      theme: palette(),
      fontFamily: 'ui-monospace, "SF Mono", Menlo, monospace',
      fontSize: terminalFontSize(),
      cursorBlink: true,
      scrollback: 5000,
      // The far end is a real terminal on a real machine, so it is the one
      // that decides what a newline means.
      convertEol: false,
    });
    fitAddon = new FitAddon.FitAddon();
    terminal.loadAddon(fitAddon);
    terminal.open(element("console-screen"));
    terminal.onData((data) => send({ type: "input", data: data }));
    terminal.onResize(({ cols, rows }) =>
      send({ type: "resize", columns: cols, lines: rows })
    );
    window.addEventListener("resize", scheduleFit);
    return terminal;
  }

  function scheduleFit() {
    if (element("console-modal").hidden) {
      return;
    }
    window.clearTimeout(fitTimer);
    fitTimer = window.setTimeout(() => fitAddon.fit(), FIT_DEBOUNCE_MS);
  }

  // Written in the terminal's own colours rather than in the panel, so that
  // what the node says about the session stays in the transcript the operator
  // can scroll back through.
  function say(line) {
    terminal.write("\r\n\u001b[33m" + line + "\u001b[0m\r\n");
  }

  // The session on screen, and only that one: a socket shut a moment ago goes on
  // answering until the browser has closed it, and what it says then is about
  // the machine the panel was open on before.
  function leave() {
    if (socket !== null) {
      // Closing the socket is what ends the session: the node terminates the
      // ssh it started as soon as the stream goes away.
      const left = socket;
      socket = null;
      left.close();
    }
  }

  function connect() {
    leave();
    const url = new URL("api/v1/node/console/ws", window.location.href);
    url.protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    if (serial) {
      url.searchParams.set("serial", serial);
    } else if (current) {
      url.searchParams.set("host", current);
    }
    url.searchParams.set("columns", terminal.cols);
    url.searchParams.set("lines", terminal.rows);

    state("connecting", "");
    element("console-reconnect").hidden = true;
    const session = new WebSocket(url);
    socket = session;
    session.binaryType = "arraybuffer";

    session.onmessage = (event) => {
      if (socket !== session) {
        return;
      }
      if (typeof event.data === "string") {
        control(JSON.parse(event.data));
        return;
      }
      terminal.write(new Uint8Array(event.data));
    };

    session.onclose = (event) => {
      if (socket !== session) {
        return;
      }
      socket = null;
      state("closed", "muted");
      element("console-reconnect").hidden = false;
      // The close reason carries why, and it is the only place it is said: an
      // idle timeout and a shell that exited look identical on screen.
      say(event.reason || "The console was closed.");
      terminal.blur();
    };

    session.onerror = () => {
      if (socket === session) {
        state("failed", "bad");
      }
    };
  }

  function control(message) {
    if (message.type === "ready") {
      state("connected", "ok");
      element("console-target").textContent = message.serial
        ? message.serial + " serial console, through " +
          message.host + " (" + message.target + ")"
        : message.host + " (" + message.target + ")";
      terminal.focus();
    } else if (message.type === "error") {
      state(message.code, "bad");
      say(message.message);
    }
  }

  // The name is checked against what the node offered only to keep a button
  // from opening a panel that is sure to be refused. The node resolves it
  // again, and is the one that decides.
  function open(name) {
    show(name || null, null);
  }

  // A guest's serial console. The node picks the machine and the command, so
  // all the page sends is the guest's name.
  function openSerial(guest) {
    show(null, guest);
  }

  function show(name, guest) {
    if (!allowed) {
      return;
    }
    current = name;
    serial = guest;
    element("console-target").textContent = serial
      ? serial + " serial console"
      : current || "";
    element("console-detach").hidden = !serial;
    element("console-serial-note").hidden = !serial;
    element("console-shell-note").hidden = Boolean(serial);
    element("console-modal").hidden = false;
    ensureTerminal();
    terminal.reset();
    fitAddon.fit();
    terminal.focus();
    connect();
  }

  function close() {
    leave();
    element("console-modal").hidden = true;
  }

  function rank(role) {
    return RANKS[role] === undefined ? -1 : RANKS[role];
  }

  // Called on every refresh of a page that opens a console, so that a console
  // turned off, a node whose trust is not provisioned, a limit already reached
  // or a machine whose host key nobody accepted shows before the click rather
  // than on it. The node page carries the button and the list of machines;
  // another page asks `offers` for the row it draws.
  async function describe(me) {
    const info = await API.get("/node/console");
    allowed = info.enabled && rank(me.role) >= rank(info.required_role);
    targets = info.targets || [];
    if (element("console-open") !== null) {
      drawNodeControls(info);
    }
    return info;
  }

  // Whether this session may open a console at all, which is the whole of what
  // a row needs to know before offering a guest's serial console: where it is
  // opened from is the node's decision, made when it is asked.
  function permitted() {
    return allowed;
  }

  // The target a row may open a console on, or null when there is none to
  // offer: no permission, no address, or no host key to check it against.
  function offers(name) {
    if (!allowed) {
      return null;
    }
    const target = targets.find((item) => item.name === name);
    return target && target.host_key_known ? target : null;
  }

  function describeTarget(target) {
    const where =
      target.kind === "this_machine"
        ? "this machine"
        : target.kind === "guest"
        ? "guest"
        : "machine";
    return target.name + " (" + where + ", " + target.address + ")";
  }

  function drawNodeControls(info) {
    element("console-open").hidden = !allowed;
    const label = element("console-host-label");
    const select = element("console-host");
    label.hidden = !allowed || targets.length < 2;
    if (!label.hidden) {
      const chosen = select.value;
      select.replaceChildren();
      targets.forEach((target) => {
        const option = document.createElement("option");
        option.value = target.name;
        option.textContent =
          describeTarget(target) +
          (target.host_key_known ? "" : ", host key not accepted");
        // Listed rather than left out, so an operator looking for a machine
        // finds it and learns why it cannot be opened yet.
        option.disabled = !target.host_key_known;
        select.append(option);
      });
      if (targets.some((target) => target.name === chosen && target.host_key_known)) {
        select.value = chosen;
      }
    }

    const note = element("console-note");
    if (!info.enabled) {
      note.textContent = "The console is turned off on this node.";
      return;
    }
    if (!allowed) {
      note.textContent =
        "A console requires the " + info.required_role + " role.";
      return;
    }
    note.textContent =
      "A shell as " +
      info.user +
      (targets.length < 2
        ? " on this machine, "
        : " on this machine or on another entry of the inventory, ") +
      info.active_sessions +
      " of " +
      info.max_sessions +
      " open" +
      (info.idle_timeout_seconds
        ? ", closed after " + info.idle_timeout_seconds + "s without a keystroke."
        : ".");
  }

  if (element("console-open") !== null) {
    element("console-open").addEventListener("click", () => {
      const select = element("console-host");
      open(element("console-host-label").hidden ? null : select.value);
    });
  }
  element("console-close").addEventListener("click", close);
  element("console-detach").addEventListener("click", () => {
    send({ type: "input", data: "\u001d" });
    terminal.focus();
  });
  element("console-reconnect").addEventListener("click", () => {
    terminal.reset();
    fitAddon.fit();
    connect();
  });

  return { describe, offers, permitted, open, openSerial, close };
})();
