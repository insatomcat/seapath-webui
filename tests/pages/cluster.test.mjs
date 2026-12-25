// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The Cluster page: two readings, and the controls each of them gives back.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, refusal, sample, settled } from "./harness.mjs";

function cluster() {
  return sample("PacemakerCluster", {
    available: true,
    source: "node1",
    from_dc: true,
    dc: "node1",
    nodes: ["node1", "node2"].map((name) =>
      sample("PacemakerNode", { name, type: "member", online: true, state: "online" })
    ),
    resources: [
      sample("PacemakerResource", { id: "guest", node: "node1", role: "started" }),
    ],
  });
}

const answers = {
  "GET /cluster": cluster(),
  "GET /storage": recorded["/storage"],
};

test("Ceph's answer leaves the rows of the older cluster reading held", async (t) => {
  const before = await open(t, "cluster", { answers });
  const slow = later();

  const page = await open(t, "cluster", {
    kept: before.kept(),
    answers: { ...answers, "GET /cluster": slow.promise },
  });

  const [move] = page.buttons("Move");
  assert.equal(move.disabled, true);
  assert.equal(page.buttons("Standby")[0].disabled, true);
  slow.arrives(cluster());
  await settled();
  assert.equal(page.buttons("Move")[0].disabled, false);
  assert.equal(page.buttons("Standby")[0].disabled, false);
});

test("a cluster that no longer answers is shown with its age", async (t) => {
  const before = await open(t, "cluster", { answers });

  const page = await open(t, "cluster", {
    kept: before.kept(),
    answers: { ...answers, "GET /cluster": refusal(502, "no member answered") },
  });

  assert.equal(page.text("banner"), "no member answered");
  assert.equal(page.shown("resources-actions"), false);
  page.document.querySelector('.view[data-view="resources"]').click();
  assert.equal(page.shown("resources-loading"), true);
  assert.match(page.text("resources-loading"), /What this browser last read/);
  assert.doesNotMatch(page.text("resources-loading"), /Reading again/);
  // D46: a panel nobody can act on is worse than an old one.
  assert.equal(page.buttons("Move")[0].disabled, false);
  // Ceph did answer, and its panel is the reading that just landed.
  page.document.querySelector('.view[data-view="storage"]').click();
  assert.equal(page.shown("storage-loading"), false);
});
