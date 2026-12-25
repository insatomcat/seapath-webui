// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The consoles: what is typed and what is shown belong to the machine the panel
// names, whatever is left of the session before it.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, sample, settled } from "./harness.mjs";

const answers = {
  ...Object.fromEntries(
    Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
  ),
  "GET /node/console": {
    ...recorded["/node/console"],
    enabled: true,
    required_role: "admin",
    targets: ["one", "two"].map((name) => ({
      name,
      kind: "machine",
      address: "10.0.0.1",
      host_key_known: true,
    })),
  },
};

const ready = (host) => ({ type: "ready", host, target: "ansible@" + host });

async function consoleOn(page, host) {
  await page.choose("console-host", host);
  await page.click("console-open");
  return page.sockets.at(-1);
}

test("a shell closed a moment ago leaves the next one alone", async (t) => {
  const page = await open(t, "node", { answers });
  const first = await consoleOn(page, "one");
  first.says(ready("one"));
  await page.click("console-close");
  const second = await consoleOn(page, "two");
  second.says(ready("two"));

  first.says("one$ ");
  first.fails();
  assert.equal(page.text("console-state"), "connected");
  first.closed();
  const [terminal] = page.terminals;
  second.says("two$ ");
  terminal.types("ls\r");

  assert.equal(terminal.screen, "two$ ");
  assert.equal(page.text("console-state"), "connected");
  assert.equal(page.shown("console-reconnect"), false);
  assert.deepEqual(second.sent, [{ type: "input", data: "ls\r" }]);
});

test("a shell the node ended says why", async (t) => {
  const page = await open(t, "node", { answers });
  const shell = await consoleOn(page, "one");
  shell.says(ready("one"));
  shell.closed({ code: 4408, reason: "Idle for too long." });

  assert.match(page.terminals[0].screen, /Idle for too long\./);
  assert.equal(page.shown("console-reconnect"), true);
});

// noVNC, down to what the panel asks of it.
function screens() {
  const opened = [];
  class RFB {
    constructor(target, socket) {
      this.socket = socket;
      this.listeners = {};
      this.over = false;
      opened.push(this);
    }

    addEventListener(type, listener) {
      this.listeners[type] = listener;
    }

    disconnect() {
      this.over = true;
    }

    focus() {}
  }
  return { opened, RFB };
}

const guests = {
  ...answers,
  "GET /vms": sample("GuestsView"),
  "GET /vms/displays": { guests: {} },
};

test("a screen closed before its client was loaded is not opened", async (t) => {
  const { opened, RFB } = screens();
  const library = later();
  const page = await open(t, "vms", { answers: guests, library: () => library.promise });

  page.run('Graphic.open("one")', "test");
  await settled();
  await page.click("graphic-close");
  library.arrives(RFB);
  await settled();

  assert.equal(opened.length, 0);
  assert.equal(page.sockets.length, 0);
});

test("a client that could not be loaded says so", async (t) => {
  const page = await open(t, "vms", {
    answers: guests,
    library: async () => {
      throw new Error("no such file");
    },
  });

  page.run('Graphic.open("one")', "test");
  await settled();

  assert.equal(page.text("graphic-state"), "failed");
  assert.match(page.text("graphic-said"), /no such file/);
  assert.equal(page.shown("graphic-reconnect"), true);
});

test("one screen is opened for two guests asked for in a row", async (t) => {
  const { opened, RFB } = screens();
  const library = later();
  const page = await open(t, "vms", { answers: guests, library: () => library.promise });

  page.run('Graphic.open("one")', "test");
  await page.click("graphic-close");
  page.run('Graphic.open("two")', "test");
  library.arrives(RFB);
  await settled();

  assert.equal(opened.length, 1);
  assert.match(opened[0].socket.url, /guest=two/);
});

test("the screen before this one says nothing on it", async (t) => {
  const { opened, RFB } = screens();
  const page = await open(t, "vms", { answers: guests, library: async () => RFB });

  page.run('Graphic.open("one")', "test");
  await settled();
  await page.click("graphic-close");
  page.run('Graphic.open("two")', "test");
  await settled();
  const [first, second] = opened;
  first.listeners.connect({});
  first.listeners.desktopname({ detail: { name: "QEMU (one)" } });

  assert.equal(first.over, true);
  assert.equal(page.text("graphic-target"), "two");
  assert.equal(page.text("graphic-state"), "connecting");
  second.listeners.connect({});
  assert.equal(page.text("graphic-state"), "connected");
});
