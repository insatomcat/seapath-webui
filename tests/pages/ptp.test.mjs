// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The PTP wizard: the commit it makes is the change it showed.

import assert from "node:assert/strict";
import { test } from "node:test";

import { file, later, open, recorded, refusal, sample, settled } from "./harness.mjs";

const PREVIEW = "POST /inventory/ptp/preview";

const survey = sample("PtpSurvey", {
  commit: "a".repeat(40),
  machines: [sample("MachinePtp", { host: "machine", interface: "eno1" })],
  groups: [sample("GroupChoice")],
});

const opening = (t, more = {}) =>
  open(t, "inventory", {
    answers: {
      ...Object.fromEntries(
        Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
      ),
      "GET /inventory/raw": file("all:\n", "a".repeat(40)),
      "GET /inventory/ptp": survey,
      ...more,
    },
  });

async function reviewing(page) {
  await page.click("ptp-open");
  await page.click("ptp-next");
  await page.click("ptp-next");
  await page.click("ptp-next");
}

test("the change on screen is the one of the last answers", async (t) => {
  const slow = later();
  const page = await opening(t, { [PREVIEW]: slow.promise });
  await reviewing(page);

  await page.click("ptp-back");
  await page.click("ptp-tagged");
  await page.types("ptp-vlan", "800");
  page.node.answers(PREVIEW, file("+ptp_vlanid: 800\n"));
  await page.click("ptp-next");
  slow.arrives(file("+untagged\n"));
  await settled();

  assert.equal(page.element("ptp-diff").textContent, "+ptp_vlanid: 800\n");
});

test("a change that lands on another step cannot be committed from it", async (t) => {
  const slow = later();
  const page = await opening(t, { [PREVIEW]: slow.promise });
  await reviewing(page);

  await page.click("ptp-back");
  page.node.answers(PREVIEW, later().promise);
  await page.click("ptp-next");
  slow.arrives(file("+untagged\n"));
  await settled();

  assert.equal(page.element("ptp-commit").disabled, true);
});

test("a preview the node never answered is said", async (t) => {
  const page = await opening(t);
  await page.click("ptp-open");
  await page.click("ptp-next");
  await page.click("ptp-next");
  page.node.down = true;
  await page.click("ptp-next");

  assert.match(page.text("ptp-error"), /This node did not answer/);
  assert.deepEqual(page.errors, []);
});

test("a wizard opened again offers nothing of the last one before its reading", async (t) => {
  const page = await opening(t, { [PREVIEW]: file("+ptp_interface: eno1\n") });
  await reviewing(page);
  assert.equal(page.element("ptp-commit").disabled, false);
  await page.click("ptp-cancel");

  const slow = later();
  page.node.answers("GET /inventory/ptp", slow.promise);
  await page.click("ptp-open");
  assert.equal(page.shown("ptp-commit"), false);
  assert.equal(page.shown("ptp-diff"), false);
  assert.equal(page.shown("ptp-next"), false);

  slow.arrives(survey);
  await settled();
  assert.equal(page.shown("ptp-group"), true);
  assert.equal(page.shown("ptp-next"), true);
});

test("a wizard opened again is not sent back by the first reading", async (t) => {
  const slow = later();
  const page = await opening(t);
  page.node.answers("GET /inventory/ptp", slow.promise);
  await page.click("ptp-open");
  await page.click("ptp-cancel");
  page.node.answers("GET /inventory/ptp", survey);
  await page.click("ptp-open");
  await page.click("ptp-next");
  slow.arrives(survey);
  await settled();

  assert.equal(page.shown("ptp-ports"), true);
});

test("a commit that has left keeps its window", async (t) => {
  const slow = later();
  const page = await opening(t, {
    [PREVIEW]: file("+ptp_interface: eno1\n"),
    "POST /inventory/ptp": slow.promise,
  });
  await reviewing(page);
  await page.click("ptp-commit");
  assert.equal(page.element("ptp-cancel").disabled, true);
  assert.equal(page.element("ptp-back").disabled, true);

  slow.arrives(refusal(409, "The inventory changed since you read it."));
  await settled();
  assert.equal(page.element("ptp-cancel").disabled, false);
  assert.match(page.text("ptp-error"), /The inventory changed/);
});

test("a preview that fails after its step was left is not said on another", async (t) => {
  const slow = later();
  const page = await opening(t, { [PREVIEW]: slow.promise });
  await reviewing(page);
  await page.click("ptp-back");
  slow.arrives(refusal(500, "no answer"));
  await settled();

  assert.equal(page.shown("ptp-error"), false);
});

test("a setup is written against the last reading of the machines", async (t) => {
  const first = later();
  const page = await opening(t, {
    "GET /inventory/ptp": first.promise,
    [PREVIEW]: file("+ptp_interface: eno1\n"),
    "POST /inventory/ptp": later().promise,
  });
  page.node.answers("GET /inventory/ptp", { ...survey, commit: "b".repeat(40) });
  await reviewing(page);
  first.arrives(survey);
  await settled();
  await page.click("ptp-commit");

  const [sent] = page.node.sent("POST /inventory/ptp");
  assert.equal(sent.headers["If-Match"], "b".repeat(40));
});

test("a setup written is in the editor, whatever the reading after it", async (t) => {
  const page = await opening(t, {
    [PREVIEW]: file("+ptp_interface: eno1\n"),
    "POST /inventory/ptp": { commit: "b".repeat(40), message: "" },
  });
  await reviewing(page);
  page.node.answers("GET /inventory/raw", file("ptp:\n", "b".repeat(40)));
  page.node.answers("GET /inventory", refusal(500, "no answer"));
  await page.click("ptp-commit");

  assert.equal(page.element("editor").value, "ptp:\n");
  assert.match(page.text("banner"), /is saved as bbbbbbbbbbbb.*no answer/);
});
