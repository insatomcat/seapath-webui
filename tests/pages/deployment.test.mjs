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
