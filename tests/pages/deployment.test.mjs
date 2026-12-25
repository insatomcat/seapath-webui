// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The Deployment page: trust taken back, or not.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, refusal, settled } from "./harness.mjs";

const answers = Object.fromEntries(
  Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
);

test("a host key that could not be forgotten says so", async (t) => {
  const page = await open(t, "deployment", {
    answers: {
      ...answers,
      "GET /trust/host-keys": [
        {
          address: "192.0.2.7",
          key: "AAAA",
          key_type: "ssh-ed25519",
          fingerprint: "SHA256:x",
          accepted: true,
        },
      ],
      "DELETE /trust/host-keys/192.0.2.7": refusal(500, "known_hosts is read only"),
    },
  });
  await page.click("reach-open");

  await page.click(page.buttons("forget")[0]);

  assert.equal(page.shown("host-keys-error"), true);
  assert.equal(page.text("host-keys-error"), "known_hosts is read only");
  assert.deepEqual(page.errors, []);
});

test("a site key that could not be removed says so", async (t) => {
  const page = await open(t, "deployment", {
    answers: {
      ...answers,
      "GET /trust/site-key": {
        ...recorded["/trust/site-key"],
        installed: true,
        key_type: "ssh-ed25519",
        fingerprint: "SHA256:x",
      },
      "DELETE /trust/site-key": refusal(500, "the key file is read only"),
    },
  });
  await page.click("reach-open");

  await page.click("site-key-remove");

  assert.equal(page.shown("site-key-error"), true);
  assert.equal(page.text("site-key-error"), "the key file is read only");
  assert.deepEqual(page.errors, []);
});

test("an apply that has left cannot be dismissed", async (t) => {
  const answer = later();
  const playbooks = structuredClone(recorded["/playbooks"]);
  playbooks.forEach((item) => {
    item.available = true;
  });
  const page = await open(t, "deployment", {
    answers: {
      ...answers,
      "GET /playbooks": playbooks,
      "POST /runs": answer.promise,
    },
  });
  await page.click(page.buttons("Apply")[0]);

  await page.click("confirm-go");

  assert.equal(page.element("confirm-cancel").disabled, true);
  answer.arrives({ run_id: "launched" });
  await settled();
  assert.equal(page.element("confirm-cancel").disabled, false);
  assert.equal(page.shown("confirm"), false);
  assert.equal(page.shown("run-watch"), true);
});

const OUTDATED = {
  ...recorded["/node/update"],
  running: "0.4.0",
  image: "registry.example/seapath-webui:0.4.0",
  wanted: "0.4.0",
  pending: false,
  behind: false,
  unit_outdated: true,
  reason: null,
};

// The run that installs a version is played by the version before it, so the
// unit is written by the role of that one.
test("a unit an older role wrote is said, with the run that rewrites it", async (t) => {
  const page = await open(t, "deployment", {
    answers: { ...answers, "GET /node/update": OUTDATED },
  });

  assert.match(page.text("update-note"), /apply once more/i);
  assert.equal(page.element("update-note").classList.contains("warn"), true);
  assert.equal(page.element("update-go").hidden, false);
  assert.equal(page.text("update-go"), "Apply again");
  // Said on the line of the shut panel too.
  assert.match(page.text("collection-state"), /apply once more/i);
  assert.equal(page.element("collection-state").classList.contains("warn"), true);
  assert.deepEqual(page.errors, []);
});

test("an update that is still to apply says only that", async (t) => {
  const page = await open(t, "deployment", {
    answers: {
      ...answers,
      "GET /node/update": { ...OUTDATED, wanted: "0.5.0", pending: true },
    },
  });

  assert.equal(page.text("update-go"), "Apply 0.5.0");
  assert.doesNotMatch(page.text("update-note"), /once more/i);
});

test("a unit the role in place wrote asks for nothing", async (t) => {
  const page = await open(t, "deployment", {
    answers: {
      ...answers,
      "GET /node/update": { ...OUTDATED, unit_outdated: false },
    },
  });

  assert.equal(page.element("update-go").hidden, true);
  assert.doesNotMatch(page.text("collection-state"), /once more/i);
});

// With no route to a registry too: this gap is between two things the node has.
for (const [where, latest] of [
  ["the registry has nothing newer", { reason: null, newer: false }],
  ["the registry is out of reach", { reason: "timed out", newer: false }],
]) {
  test("the version button offers the second apply when " + where, async (t) => {
    const page = await open(t, "deployment", {
      answers: {
        ...answers,
        "GET /node/update": OUTDATED,
        "GET /node/update/latest": {
          repository: "registry.example/seapath-webui",
          latest: "0.4.0",
          pinned: "0.4.0",
          machines: ["machine"],
          ...latest,
        },
        "POST /runs": { run_id: "again" },
      },
    });

    assert.equal(page.text("version-button"), "Apply again");

    await page.click("version-button");

    const [launched] = page.node.sent("POST /runs");
    assert.equal(launched.body.playbook, "seapath_setup_seapath_webui");
    assert.equal(page.node.sent("POST /node/update").length, 0);
  });
}
