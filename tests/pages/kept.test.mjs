// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// What this browser last read, on a node that no longer answers: every panel
// drawn from it keeps saying so. See D46.

import assert from "node:assert/strict";
import { test } from "node:test";

import { open, recorded } from "./harness.mjs";

const answers = Object.fromEntries(
  Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
);
// What the pages wait for beside those, and draw nothing of here.
Object.assign(answers, {
  "GET /vms/displays": { guests: {} },
  "GET /node/console": {},
});

const PANELS = {
  backup: ["loading"],
  cluster: ["members-loading"],
  containers: ["loading"],
  deployment: ["main-loading", "other-loading"],
  inventory: ["reading"],
  node: ["reading"],
  realtime: ["map-loading"],
  runs: ["run-list-reading"],
  vms: ["loading"],
};

Object.entries(PANELS).forEach(([name, lines]) => {
  test("the " + name + " page says what it shows is what was last read", async (t) => {
    const before = await open(t, name, { answers });
    const kept = before.kept();
    assert.ok(Object.keys(kept).some((key) => key.startsWith("seapath-kept-")));

    const page = await open(t, name, { answers, kept, down: true });

    lines.forEach((line) => {
      const shown = page.element(line);
      assert.equal(shown.hidden, false);
      assert.match(shown.textContent, /What this browser last read, /);
      assert.doesNotMatch(shown.textContent, /Reading again/);
      assert.match(shown.textContent, /failed/);
    });
    assert.deepEqual(page.errors, []);
    const said = [...page.document.querySelectorAll(".banner:not([hidden]), .loading")]
      .map((item) => item.textContent)
      .join(" ");
    assert.match(said, /This node did not answer/);
  });

  test("the " + name + " page that kept nothing claims nothing", async (t) => {
    const page = await open(t, name, { answers, down: true });

    lines.forEach((line) => {
      assert.doesNotMatch(page.element(line).textContent, /last read/);
    });
    assert.deepEqual(page.errors, []);
  });
});

test("a Deployment page with no catalogue to show says it was not read", async (t) => {
  const page = await open(t, "deployment", { answers, down: true });

  ["main-loading", "other-loading"].forEach((line) => {
    assert.equal(page.shown(line), true);
    assert.equal(page.text(line), "The catalogue could not be read.");
  });
});

test("the controls held come back when the reading fails", async (t) => {
  const before = await open(t, "inventory", { answers });

  const page = await open(t, "inventory", {
    answers,
    kept: before.kept(),
    down: true,
  });

  assert.equal(page.element("add-file").disabled, false);
  assert.equal(page.element("new-file").disabled, false);
});
