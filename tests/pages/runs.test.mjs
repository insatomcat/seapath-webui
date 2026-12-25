// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// A run on screen: its stream across a connection that drops, in the window
// over an action and on the Runs page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, refusal, sample, settled } from "./harness.mjs";

function run(id, fields = {}) {
  return sample("RunRecord", { id, playbook_id: "play-" + id, ...fields });
}

const RUNNING = {
  "GET /runs/one": run("one", { state: "running" }),
  "GET /runs?limit=50": [run("one", { state: "running" })],
  "GET /software": recorded["/software"],
};

async function watching(t, answers = {}, options = {}) {
  const page = await open(t, "updates", {
    ...options,
    answers: { ...RUNNING, ...answers },
  });
  page.run('RunWatch.open("one")', "test");
  await settled();
  return page;
}

const task = (name) => ({ kind: "task", task: name });

// Three readings of fifty runs to draw one page, over an ssh tunnel. See D47.
test("opening a run reads the history once, and again when that run ends", async (t) => {
  const slow = later();
  const page = await open(t, "runs", {
    query: "?run=two",
    answers: {
      "GET /runs?limit=50": slow.promise,
      "GET /runs/one": run("one", { state: "success" }),
      "GET /runs/two": run("two", { state: "running" }),
    },
  });
  // Asked for beside the list, and not after it.
  assert.equal(page.node.sent("GET /runs/two").length, 1);
  slow.arrives([
    run("one", { state: "success" }),
    run("two", { state: "running" }),
  ]);
  await settled();
  const rows = page.element("run-list").querySelectorAll("li.run");

  await page.click(rows[0]);
  page.streams.at(-1).ends({ state: "success" });
  await settled();

  assert.equal(rows[0].classList.contains("current"), true);
  assert.equal(rows[1].classList.contains("current"), false);
  assert.equal(page.node.sent("GET /runs/one").length, 1);
  assert.equal(page.node.sent("GET /runs?limit=50").length, 1);

  await page.click(rows[1]);
  page.streams.at(-1).ends({ state: "success" });
  await settled();

  assert.equal(page.node.sent("GET /runs?limit=50").length, 2);
});

test("a stream that drops is resumed where it stopped", async (t) => {
  const page = await watching(t);
  const [first] = page.streams;
  assert.match(first.url, /\/runs\/one\/events\?offset=0$/);
  first.opens();
  first.says(task("one"), task("two"));

  first.drops();
  await page.elapse(60000);

  assert.equal(page.streams.length, 2);
  assert.match(page.streams[1].url, /\/runs\/one\/events\?offset=2$/);
  page.streams[1].opens();
  page.streams[1].says(task("three"));
  await settled();
  assert.deepEqual(
    [...page.element("run-watch-stream").children].map((line) => line.textContent),
    ["TASK  one", "TASK  two", "TASK  three"]
  );
});

test("a run window that lost its connection says so until it is back", async (t) => {
  const page = await watching(t);
  page.streams[0].opens();
  page.streams[0].says(task("one"));

  page.node.down = true;
  page.streams[0].drops();
  await settled();

  assert.equal(page.shown("run-watch-message"), true);
  assert.match(page.text("run-watch-message"), /connection to this node was lost/);
  // The node stays away for a while: asked again, and nothing opened on it.
  await page.elapse(60000);
  await page.elapse(60000);
  assert.equal(page.streams.length, 1);

  page.node.down = false;
  await page.elapse(60000);
  page.streams[1].opens();
  await settled();
  assert.equal(page.shown("run-watch-message"), false);
});

test("a run that ended while the connection was down ends on screen", async (t) => {
  let state = "running";
  const page = await watching(t, {
    "GET /runs/one": () => run("one", { state }),
  });
  page.streams[0].drops();
  state = "interrupted";
  await page.elapse(60000);

  page.streams[1].opens();
  page.streams[1].ends({ state: "interrupted" });
  await settled();

  assert.equal(page.text("run-watch-state"), "interrupted");
  await page.elapse(60000);
  assert.equal(page.streams.length, 2);
});

test("a run this node no longer knows is not asked for again", async (t) => {
  let gone = false;
  const page = await watching(t, {
    "GET /runs/one": () =>
      gone ? refusal(404, "There is no run one.") : run("one", { state: "running" }),
  });
  gone = true;
  page.streams[0].drops();
  await page.elapse(60000);

  assert.match(page.text("run-watch-message"), /There is no run one/);
  await page.elapse(60000);
  assert.equal(page.streams.length, 1);
});

test("a run window that was shut opens no stream again", async (t) => {
  const page = await watching(t);
  page.streams[0].drops();

  await page.click("run-watch-close");
  await page.elapse(60000);

  assert.equal(page.streams.length, 1);
});

test("what follows the end of a run is its own page's, whatever opens next", async (t) => {
  const page = await watching(t, {
    "GET /runs/two": run("two", { state: "running" }),
  });
  page.run(
    'var ended = []; RunWatch.open("one", () => ended.push("one"));',
    "test"
  );
  await settled();
  const slow = later();
  page.node.answers("GET /runs/one", slow.promise);
  page.streams.at(-1).ends({ state: "success" });
  await settled();

  page.run('RunWatch.open("two", () => ended.push("two"));', "test");
  slow.arrives(run("one", { state: "success" }));
  await settled();

  assert.equal(page.run("ended.join()", "test"), "one");
  assert.equal(page.text("run-watch-title"), "play-two");
});

test("a reading that fails after a run is said in its window", async (t) => {
  const page = await watching(t);
  page.run(
    'RunWatch.open("one", () => Promise.reject(new Error("no measurement read")))',
    "test"
  );
  await settled();
  page.node.answers("GET /runs/one", run("one", { state: "success" }));

  page.streams.at(-1).ends({ state: "success" });
  await settled();

  assert.equal(page.text("run-watch-message"), "no measurement read");
  assert.deepEqual(page.errors, []);
});

test("an operator is offered the cancelling the API allows them", async (t) => {
  const window = await watching(t, {}, { role: "operator" });
  assert.equal(window.shown("run-watch-cancel"), true);

  const page = await open(t, "runs", { role: "operator", answers: RUNNING });
  assert.equal(page.shown("cancel"), true);
});

test("a viewer is offered no cancelling", async (t) => {
  const window = await watching(t, {}, { role: "viewer" });
  assert.equal(window.shown("run-watch-cancel"), false);

  const page = await open(t, "runs", { role: "viewer", answers: RUNNING });
  assert.equal(page.shown("cancel"), false);
});

test("the Runs page resumes its stream and says it was lost", async (t) => {
  const page = await open(t, "runs", { answers: RUNNING });
  page.streams[0].opens();
  page.streams[0].says(task("one"));

  page.streams[0].drops();
  await settled();
  assert.equal(page.shown("run-lost"), true);
  await page.elapse(60000);
  page.streams[1].opens();
  await settled();

  assert.match(page.streams[1].url, /offset=1$/);
  assert.equal(page.shown("run-lost"), false);
});

test("a run removed meanwhile is said on the Runs page", async (t) => {
  const page = await open(t, "runs", { answers: RUNNING });
  page.streams[0].drops();
  page.node.answers("GET /runs/one", refusal(404, "There is no run one."));

  await page.elapse(60000);

  assert.equal(page.text("run-lost"), "There is no run one.");
  await page.elapse(60000);
  assert.equal(page.streams.length, 1);
});

test("two runs opened one after the other leave one stream", async (t) => {
  const slow = later();
  const page = await open(t, "runs", {
    answers: {
      "GET /runs?limit=50": ["one", "two", "three"].map((id) =>
        run(id, { state: "success" })
      ),
      "GET /runs/one": run("one", { state: "success" }),
      "GET /runs/two": slow.promise,
      "GET /runs/three": run("three", { state: "success" }),
    },
  });
  const rows = page.element("run-list").querySelectorAll("li.run");
  await page.click(rows[1]);
  await page.click(rows[2]);

  slow.arrives(run("two", { state: "success" }));
  await settled();

  assert.equal(page.text("run-title"), "play-three");
  const live = page.streams.filter((stream) => !stream.closed);
  assert.deepEqual(
    live.map((stream) => stream.url),
    ["api/v1/runs/three/events?offset=0"]
  );
});

test("a run named by the address is asked for as one name", async (t) => {
  const page = await open(t, "runs", {
    query: "?run=" + encodeURIComponent("../node?x=1"),
    answers: { "GET /runs?limit=50": [] },
  });

  assert.equal(page.node.sent("GET /runs/..%2Fnode%3Fx%3D1").length, 1);
  assert.equal(page.node.sent("GET /runs/../node?x=1").length, 0);
});

test("a run that cannot be opened says so over no other run", async (t) => {
  const page = await open(t, "runs", {
    answers: {
      "GET /runs?limit=50": ["one", "two"].map((id) => run(id, { state: "success" })),
      "GET /runs/one": run("one", { state: "success" }),
      "GET /runs/two": refusal(404, "There is no run two."),
    },
  });

  await page.click(page.element("run-list").querySelectorAll("li.run")[1]);

  assert.equal(page.text("banner"), "There is no run two.");
  assert.equal(page.shown("run-detail"), false);
  await page.click(page.element("run-list").querySelectorAll("li.run")[0]);
  assert.equal(page.shown("banner"), false);
  assert.equal(page.text("run-title"), "play-one");
});

test("a history that cannot be read says so", async (t) => {
  const page = await open(t, "runs", {
    answers: { "GET /runs?limit=50": refusal(502, "no history") },
  });

  assert.equal(page.shown("banner"), true);
  assert.equal(page.text("banner"), "no history");
  assert.deepEqual(page.errors, []);
});

test("what the service says about a run is a line of its stream", async (t) => {
  const page = await watching(t);
  const [stream] = page.streams;
  stream.opens();

  stream.says(task("one"), { kind: "notice", message: "Ansible is still going." });

  const lines = [...page.element("run-watch-stream").children];
  assert.deepEqual(
    lines.map((line) => line.textContent),
    ["TASK  one", "Ansible is still going."]
  );
  assert.equal(lines[1].classList.contains("stream-notice"), true);
});
