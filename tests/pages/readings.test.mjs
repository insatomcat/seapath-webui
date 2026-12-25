// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The pages that only read: what they show answers the question on screen, and
// what they could not read is said rather than counted as a fault.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, refusal, sample, settled } from "./harness.mjs";

const answers = Object.fromEntries(
  Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
);

// Logs

const line = (message) =>
  sample("Reading", {
    machines: [sample("MachineAnswer")],
    entries: [
      {
        timestamp: "2026-12-25T10:00:00Z",
        host: "machine",
        unit: "x.service",
        identifier: null,
        priority: 6,
        message,
      },
    ],
  });

// The path carries the moment it was asked at, so the page is answered by what
// it searches for.
function journal(page, table) {
  const fetch = page.node.fetch.bind(page.node);
  page.node.fetch = (url, options) => {
    const text = new URL(url, "https://node.example/").searchParams.get("grep");
    if (String(url).includes("/logs?")) {
      page.node.answers("GET /logs", table[text || ""]);
      return fetch("api/v1/logs", options);
    }
    return fetch(url, options);
  };
}

async function search(page, text) {
  await page.types("grep", text);
  page
    .element("filters")
    .dispatchEvent(new page.window.Event("submit", { cancelable: true }));
  await settled();
}

test("the lines shown are those of the last question", async (t) => {
  const slow = later();
  const page = await open(t, "logs", { answers });
  journal(page, { first: slow.promise, second: line("about the second") });

  await search(page, "first");
  await search(page, "second");
  slow.arrives(line("about the first"));
  await settled();

  assert.match(page.text("rows"), /about the second/);
  assert.equal(page.shown("loading"), false);
});

test("a question on its way says so until it is answered", async (t) => {
  const slow = later();
  const page = await open(t, "logs", { answers });
  journal(page, { first: slow.promise, second: later().promise });

  await search(page, "first");
  await search(page, "second");
  slow.arrives(line("about the first"));
  await settled();

  assert.equal(page.shown("loading"), true);
});

test("lines do not stay under a question that was not answered", async (t) => {
  const page = await open(t, "logs", { answers });
  journal(page, {
    first: line("about the first"),
    second: refusal(500, "no answer"),
  });

  await search(page, "first");
  assert.match(page.text("rows"), /about the first/);
  await search(page, "second");

  assert.equal(page.text("banner"), "no answer");
  assert.equal(page.shown("rows"), false);
});

test("lines stay when their own question is not answered again", async (t) => {
  const page = await open(t, "logs", { answers });
  const table = { first: line("about the first") };
  journal(page, table);
  await search(page, "first");
  table.first = refusal(500, "no answer");
  await page.click("reread");

  assert.equal(page.text("banner"), "no answer");
  assert.equal(page.shown("rows"), true);
});

// Overview

const cluster = (fields) =>
  sample("PacemakerCluster", {
    available: true,
    nodes: [sample("PacemakerNode", { online: true })],
    ...fields,
  });

const tile = (page, label) =>
  [...page.document.querySelectorAll("#tiles .overview-tile")].find((item) =>
    label.test(item.textContent)
  );

test("a quorum nobody reported is not a quorum lost", async (t) => {
  const page = await open(t, "overview", {
    answers: { ...answers, "GET /cluster": cluster() },
  });

  const members = tile(page, /members/);
  assert.match(members.textContent, /quorum unknown/);
  assert.equal(members.classList.contains("tile-bad"), false);
});

test("a clock nobody reported is not a clock adrift", async (t) => {
  const clock = (synchronised) => ({ synchronised, ptp: null });
  const pool = (...clocks) => ({
    ...recorded["/realtime/pool"],
    nodes: clocks.map((value, at) => ({
      ...recorded["/realtime/pool"].nodes[0],
      host: "node" + at,
      clock: clock(value),
    })),
  });
  const page = await open(t, "overview", {
    answers: { ...answers, "GET /realtime/pool": pool(true, null) },
  });
  assert.match(tile(page, /clocks synced/).textContent, /1 \/ 2/);
  assert.match(tile(page, /clocks synced/).outerHTML, /node1 does not say/);
  assert.equal(tile(page, /clocks synced/).classList.contains("tile-bad"), false);

  const adrift = await open(t, "overview", {
    answers: { ...answers, "GET /realtime/pool": pool(false, null) },
  });
  assert.equal(tile(adrift, /clocks synced/).classList.contains("tile-bad"), true);
});

test("a cluster that could not be read is still said after the next usage", async (t) => {
  const page = await open(t, "overview", {
    answers: { ...answers, "GET /cluster": refusal(500, "no exporter") },
  });
  assert.match(page.text("banner"), /no exporter/);

  // The usage, asked again every five seconds from the last point on.
  const [last] = recorded["/usage"].machines[0].points.slice(-1);
  const again = "GET /usage?since=" + last.at;
  page.node.answers(again, recorded["/usage"]);
  page.ticks();
  await settled();
  assert.equal(page.node.sent(again).length, 1);
  assert.match(page.text("banner"), /no exporter/);

  page.node.answers(again, refusal(500, "no usage"));
  page.ticks();
  await settled();
  assert.match(page.text("banner"), /no usage.*no exporter/);

  page.node.answers("GET /cluster", cluster());
  await page.click("reread");
  assert.match(page.text("banner"), /no usage$/);
  page.node.answers(again, recorded["/usage"]);
  page.ticks();
  await settled();
  assert.equal(page.shown("banner"), false);

  page.node.answers("GET /cluster", refusal(500, "no exporter again"));
  await page.click("reread");
  assert.equal(page.text("banner"), "no exporter again");
});

test("a workload reached with the keyboard keeps the focus when it is opened", async (t) => {
  const page = await open(t, "overview", { answers });
  const card = page.document.querySelector(".overview-workload");
  card.focus();
  card.dispatchEvent(
    new page.window.KeyboardEvent("keydown", { key: "Enter", bubbles: true })
  );

  const again = page.document.activeElement;
  assert.equal(again.classList.contains("overview-workload"), true);
  assert.equal(again.getAttribute("aria-expanded"), "true");
});

// Real time

test("what a core says goes with the core", async (t) => {
  const page = await open(t, "realtime", { answers });
  page.document
    .querySelector(".pool-cpu")
    .dispatchEvent(new page.window.MouseEvent("mouseenter"));
  assert.equal(page.element("pool-tip").hidden, false);

  page.run('document.getElementById("pool-reread").disabled = false', "test");
  page.element("pool-reread").click();
  await settled();

  assert.equal(page.element("pool-tip").hidden, true);
});

// Node

test("a warning this browser kept goes with the reading that no longer has it", async (t) => {
  const warned = { ...recorded["/node"], warnings: ["/srv is not mounted"] };
  const before = await open(t, "node", { answers: { ...answers, "GET /node": warned } });
  assert.match(before.text("banner"), /not mounted/);
  const clean = Object.fromEntries(
    ["/node", "/node/cpu", "/node/disks", "/node/network"].map((path) => [
      "GET " + path,
      { ...recorded[path], warnings: [] },
    ])
  );

  const page = await open(t, "node", {
    answers: { ...answers, ...clean },
    kept: before.kept(),
  });

  assert.equal(page.shown("banner"), false);
});

test("a kept reading that cannot be drawn is forgotten", async (t) => {
  const before = await open(t, "node", { answers });
  const kept = Object.fromEntries(
    Object.entries(before.kept()).map(([key, value]) => {
      const held = JSON.parse(value);
      if (held.payload) {
        Object.keys(held.payload).forEach((name) => (held.payload[name] = null));
      }
      return [key, JSON.stringify(held)];
    })
  );

  const page = await open(t, "node", { answers: {}, kept });

  assert.deepEqual(page.errors, []);
  assert.deepEqual(Object.keys(page.kept()).filter((key) => /-node/.test(key)), []);
});

// Bookmarks

const bookmark = (name) => ({ name, url: "https://" + name + ".example/" });

test("a bookmark is saved over itself, wherever another tab moved it", async (t) => {
  const page = await open(t, "bookmarks");
  const key = "seapath-bookmarks";
  const held = () => JSON.parse(page.window.localStorage.getItem(key));
  const elsewhere = (list) => {
    page.window.localStorage.setItem(key, JSON.stringify(list));
    page.window.dispatchEvent(new page.window.StorageEvent("storage", { key }));
  };
  elsewhere([bookmark("one"), bookmark("two")]);

  await page.click(page.buttons("Edit")[1]);
  elsewhere([bookmark("two"), bookmark("three")]);
  page.element("bookmark-name").value = "renamed";
  page.element("bookmark-form").dispatchEvent(
    new page.window.Event("submit", { cancelable: true })
  );
  assert.deepEqual(held().map((item) => item.name), ["renamed", "three"]);

  await page.click(page.buttons("Edit")[0]);
  elsewhere([bookmark("three")]);
  page.element("bookmark-form").dispatchEvent(
    new page.window.Event("submit", { cancelable: true })
  );
  assert.deepEqual(held().map((item) => item.name), ["three", "renamed"]);
});

test("deleting a bookmark leaves the form to the one it is editing", async (t) => {
  const page = await open(t, "bookmarks");
  page.window.confirm = () => true;
  const key = "seapath-bookmarks";
  page.window.localStorage.setItem(
    key,
    JSON.stringify([bookmark("one"), bookmark("two")])
  );
  page.window.dispatchEvent(new page.window.StorageEvent("storage", { key }));

  await page.click(page.buttons("Edit")[1]);
  await page.click(page.buttons("Delete")[0]);
  assert.equal(page.element("bookmark-name").value, "two");
  await page.click(page.buttons("Delete")[0]);
  assert.equal(page.element("bookmark-name").value, "");
  assert.equal(page.buttons("Add").length, 1);
});
