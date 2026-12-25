// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The cluster wizard: the inventory it ends on is about the machines ticked and
// holds the last answer given.

import assert from "node:assert/strict";
import { test } from "node:test";

import { file, later, open, recorded, refusal, sample, settled } from "./harness.mjs";

const HERE = "10.0.0.1";
const ADDRESSES = [HERE, "10.0.0.2", "10.0.0.3", "10.0.0.4"];
const SURVEY = "POST /inventory/wizard/survey";
const PROPOSAL = "POST /inventory/wizard/proposal";
const PROBE = "GET /inventory/wizard/probe/probe";

const found = ADDRESSES.map((address, at) =>
  sample("FoundMachine", {
    address,
    hostname: "node" + (at + 1),
    this_node: at === 0,
    host_key: at === 0 ? "local" : "accepted",
  })
);

const survey = (...addresses) =>
  sample("SurveyAnswer", {
    machines: addresses.map((address) =>
      sample("SurveyedMachine", {
        address,
        identity: {
          ...sample("SurveyedMachine").identity,
          hostname: "node" + address.slice(-1),
        },
      })
    ),
    candidates: Object.fromEntries(addresses.map((address) => [address, ["eno2"]])),
  });

const question = (fields) =>
  sample("Question", { id: "domain", label: "Domain", required: true, ...fields });

const proposal = (value, more = {}) =>
  sample("ProposalAnswer", {
    document: "domain: " + value + "\n",
    ready: true,
    questions: [
      question({ value, answered: true }),
      question({ id: "gateway", label: "Gateway", value: "" }),
    ],
    ...more,
  });

const opening = async (t, more = {}) => {
  const page = await open(t, "inventory", {
    answers: {
      ...Object.fromEntries(
        Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
      ),
      "GET /inventory/raw": file("all:\n", "a".repeat(40)),
      "GET /inventory/wizard": sample("WizardState", {
        address: HERE,
        accepted: ADDRESSES.slice(1),
      }),
      "POST /inventory/wizard/scan": sample("ScanAnswer", { machines: found }),
      [SURVEY]: survey(...ADDRESSES.slice(0, 3)),
      [PROPOSAL]: proposal("first"),
      ...more,
    },
  });
  await page.click("propose-cluster");
  return page;
};

async function tick(page, ...addresses) {
  for (const address of addresses) {
    await page.click(
      page.document.querySelector('#cluster-found input[value="' + address + '"]')
    );
  }
}

const next = (page) => page.click("cluster-next");

async function reading(page) {
  await tick(page, "10.0.0.2", "10.0.0.3");
  await next(page);
  await next(page);
}

async function asked(page) {
  await reading(page);
  await next(page);
}

test("the machines read are the machines ticked", async (t) => {
  const slow = later();
  const page = await opening(t, { [SURVEY]: slow.promise });
  await reading(page);
  await page.click("cluster-back");
  await page.click("cluster-back");
  await tick(page, "10.0.0.3", "10.0.0.4");
  page.node.answers(SURVEY, later().promise);
  await next(page);
  await next(page);
  slow.arrives(survey(...ADDRESSES.slice(0, 3)));
  await settled();

  await next(page);

  assert.equal(page.node.sent(PROPOSAL).length, 0);
  assert.match(page.text("cluster-error"), /Every machine has to be read/);
});

test("a scan that lands after the choice was made does not change it", async (t) => {
  const slow = later();
  const page = await opening(t);
  await tick(page, "10.0.0.2", "10.0.0.3");
  page.node.answers("POST /inventory/wizard/scan", slow.promise);
  await page.click("cluster-scan");
  await next(page);
  slow.arrives(sample("ScanAnswer", { machines: found.slice(0, 1) }));
  await settled();
  await next(page);

  assert.deepEqual(page.node.sent(SURVEY)[0].body.addresses, ADDRESSES.slice(0, 3));
  await page.click("cluster-back");
  await page.click("cluster-back");
  assert.equal(page.shown("cluster-scan-loading"), false);
  assert.equal(page.element("cluster-scan").disabled, false);
});

test("the host keys offered are those of the machines ticked", async (t) => {
  const slow = later();
  const key = (address) => ({
    address,
    key_type: "ssh-ed25519",
    fingerprint: "SHA256:" + address,
  });
  const page = await opening(t, {
    "GET /inventory/wizard": sample("WizardState", { address: HERE }),
    "POST /trust/host-keys/scan": slow.promise,
  });
  await tick(page, "10.0.0.2", "10.0.0.3");
  await next(page);
  await page.click("cluster-back");
  await tick(page, "10.0.0.3", "10.0.0.4");
  page.node.answers("POST /trust/host-keys/scan", [key("10.0.0.2"), key("10.0.0.4")]);
  await next(page);
  slow.arrives([key("10.0.0.2"), key("10.0.0.3")]);
  await settled();
  await page.click("cluster-host-keys-accept");

  assert.deepEqual(
    page.node.sent("POST /trust/host-keys")[0].body.keys.map((item) => item.address),
    ["10.0.0.2", "10.0.0.4"]
  );
  assert.equal(
    page.document.querySelectorAll("#cluster-host-keys tbody tr").length,
    2
  );
});

test("a probe is followed through a reading that fails", async (t) => {
  const page = await opening(t, {
    "POST /inventory/wizard/probe": { run_id: "probe", state: "running" },
    [PROBE]: refusal(503, "no answer"),
  });
  await reading(page);
  await page.click("cluster-probe-go");
  await page.click("cluster-probe-yes");
  assert.match(page.text("cluster-probe-state"), /no answer/);

  page.node.answers(PROBE, sample("ProbeAnswer", { state: "success" }));
  await page.elapse(5000);

  assert.match(page.text("cluster-probe-state"), /^Probed/);
  await next(page);
  assert.equal(page.shown("cluster-ready"), true);
});

test("a probe this node no longer knows is given up", async (t) => {
  const page = await opening(t, {
    "POST /inventory/wizard/probe": { run_id: "probe", state: "running" },
    [PROBE]: refusal(404, "no such run"),
  });
  await reading(page);
  await page.click("cluster-probe-go");
  await page.click("cluster-probe-yes");

  assert.equal(page.text("cluster-error"), "no such run");
  assert.equal(page.element("cluster-probe-go").disabled, false);
});

test("a probe that has left keeps its window", async (t) => {
  const page = await opening(t, {
    "POST /inventory/wizard/probe": later().promise,
  });
  await reading(page);
  await page.click("cluster-probe-go");
  await page.click("cluster-probe-yes");

  ["cluster-cancel", "cluster-back", "cluster-next"].forEach((id) =>
    assert.equal(page.element(id).disabled, true, id)
  );
});

async function answering(page, value) {
  await page.types("cq-domain", value);
  page.element("cq-domain").dispatchEvent(
    new page.window.Event("change", { bubbles: true })
  );
  await settled();
}

test("the proposal on screen is the one of the last answer", async (t) => {
  const slow = later();
  const page = await opening(t);
  await asked(page);
  page.node.answers(PROPOSAL, slow.promise);
  await answering(page, "second");
  page.node.answers(PROPOSAL, proposal("third"));
  await answering(page, "third");
  slow.arrives(proposal("second"));
  await settled();

  assert.equal(page.element("cq-domain").value, "third");
  await next(page);
  assert.equal(page.element("cluster-document").textContent, "domain: third\n");
});

test("the file is not shown before it holds the last answer", async (t) => {
  const slow = later();
  const page = await opening(t);
  await asked(page);
  page.node.answers(PROPOSAL, slow.promise);
  await answering(page, "second");

  await next(page);
  assert.equal(page.shown("cluster-document"), false);
  assert.match(page.text("cluster-error"), /last answer/);

  slow.arrives(proposal("second"));
  await settled();
  assert.equal(page.shown("cluster-error"), false);
  await next(page);
  assert.equal(page.element("cluster-document").textContent, "domain: second\n");
});

test("a proposal that failed is asked for again before the file is shown", async (t) => {
  const page = await opening(t);
  await asked(page);
  page.node.answers(PROPOSAL, refusal(500, "no answer"));
  await answering(page, "second");
  assert.equal(page.text("cluster-error"), "no answer");

  page.node.answers(PROPOSAL, proposal("second"));
  await next(page);
  assert.equal(page.shown("cluster-document"), false);
  await next(page);

  assert.equal(page.element("cluster-document").textContent, "domain: second\n");
  assert.equal(page.node.sent(PROPOSAL).at(-1).body.answers.domain, "second");
});

test("an answer that lands leaves the next one as it is being typed", async (t) => {
  const slow = later();
  const page = await opening(t);
  await asked(page);
  page.node.answers(PROPOSAL, slow.promise);
  await answering(page, "second");
  await page.types("cq-gateway", "10.0.0");
  slow.arrives(proposal("second"));
  await settled();

  assert.equal(page.element("cq-gateway").value, "10.0.0");
  assert.equal(page.document.activeElement.id, "cq-gateway");
});

test("a reading of the access that fails after its step was left is not said", async (t) => {
  const slow = later();
  const page = await opening(t);
  await tick(page, "10.0.0.2", "10.0.0.3");
  page.node.answers("GET /trust/site-key", slow.promise);
  await next(page);
  await page.click("cluster-back");
  slow.arrives(refusal(500, "no answer"));
  await settled();

  assert.equal(page.shown("cluster-error"), false);
});

// What the access step sends, each of which the wizard waits for.
const TRUSTED = [
  {
    act: "accepting the host keys",
    answers: {
      "GET /inventory/wizard": sample("WizardState", { address: HERE }),
      "POST /trust/host-keys/scan": [
        { address: "10.0.0.2", key_type: "ssh-ed25519", fingerprint: "SHA256:x" },
      ],
    },
    sends: "POST /trust/host-keys",
    does: (page) => page.click("cluster-host-keys-accept"),
  },
  {
    act: "the upload of the site key",
    answers: {
      "GET /trust/site-key": { ...recorded["/trust/site-key"], installed: false },
    },
    sends: "PUT /trust/site-key",
    does: async (page) => {
      const input = page.element("cluster-site-key-file");
      const key = { name: "key", text: async () => "material" };
      Object.defineProperty(input, "files", { value: [key] });
      input.dispatchEvent(new page.window.Event("change"));
      await page.click("cluster-site-key-go");
    },
  },
  {
    act: "the removal of the site key",
    answers: {
      "GET /trust/site-key": { ...recorded["/trust/site-key"], installed: true },
    },
    sends: "DELETE /trust/site-key",
    does: (page) => page.click("cluster-site-key-remove"),
  },
];

TRUSTED.forEach((item) => {
  test(item.act + " keeps the wizard until it is answered", async (t) => {
    const slow = later();
    const page = await opening(t, { ...item.answers, [item.sends]: slow.promise });
    await tick(page, "10.0.0.2", "10.0.0.3");
    await next(page);
    await item.does(page);

    const held = ["cluster-cancel", "cluster-back", "cluster-next"];
    assert.equal(page.node.sent(item.sends).length, 1);
    held.forEach((id) => assert.equal(page.element(id).disabled, true, id));

    slow.arrives(refusal(500, "no answer"));
    await settled();
    held.forEach((id) => assert.equal(page.element(id).disabled, false, id));
    assert.equal(page.text("cluster-error"), "no answer");
  });
});
