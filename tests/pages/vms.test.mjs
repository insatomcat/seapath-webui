// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The VMs page: a window that writes is about one guest, whichever order the
// readings come back in.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, refusal, sample, settled } from "./harness.mjs";

function guests(names, deployment, fields = {}) {
  return sample("GuestsView", {
    mode: deployment,
    deployments: ["cluster", "standalone"],
    machines: ["node1", "node2", "node3"],
    guests: names.map((name) =>
      sample("GuestView", {
        name,
        deployment,
        declared: true,
        domain: sample("LibvirtDomain", { name, host: "node1" }),
        seapath_alloc: "profile of " + name,
      })
    ),
    ...fields,
  });
}

function metadata(entries) {
  return { image: "rbd/image", entries, changes: [] };
}

async function vms(t, names, deployment, options = {}) {
  return open(t, "vms", {
    ...options,
    answers: {
      "GET /vms": guests(names, deployment),
      "GET /vms/displays": { guests: {} },
      "GET /node/console": {},
      ...options.answers,
    },
  });
}

test("the metadata window drops the keys of the guest it showed before", async (t) => {
  const reading = later();
  const page = await vms(t, ["alpha", "beta"], "cluster", {
    answers: {
      "GET /vms/alpha/metadata": metadata({ xml: "<domain>alpha</domain>" }),
      "GET /vms/beta/metadata": reading.promise,
    },
  });
  const [alpha, beta] = page.buttons("Metadata");
  await page.click(alpha);
  assert.match(page.text("meta-rows"), /alpha/);
  await page.click("meta-close");

  await page.click(beta);

  assert.equal(page.text("meta-title"), "Metadata of beta");
  assert.equal(page.text("meta-rows"), "");
  assert.equal(page.text("meta-lead"), "");
  reading.arrives(metadata({ xml: "<domain>beta</domain>" }));
  await settled();
  assert.match(page.text("meta-rows"), /beta/);
});

test("a metadata reading that fails leaves no other guest's keys", async (t) => {
  const page = await vms(t, ["alpha", "beta"], "cluster", {
    answers: {
      "GET /vms/alpha/metadata": metadata({ xml: "<domain>alpha</domain>" }),
      "GET /vms/beta/metadata": refusal(502, "rbd did not answer"),
    },
  });
  const [alpha, beta] = page.buttons("Metadata");
  await page.click(alpha);
  await page.click("meta-close");

  await page.click(beta);

  assert.equal(page.text("meta-rows"), "");
  assert.equal(page.text("meta-error"), "rbd did not answer");
  assert.equal(page.shown("meta-error"), true);
});

test("a metadata answer for a guest closed meanwhile is dropped", async (t) => {
  const late = later();
  const page = await vms(t, ["alpha", "beta"], "cluster", {
    answers: {
      "GET /vms/alpha/metadata": late.promise,
      "GET /vms/beta/metadata": metadata({ xml: "<domain>beta</domain>" }),
    },
  });
  const [alpha, beta] = page.buttons("Metadata");
  await page.click(alpha);
  await page.click("meta-close");
  await page.click(beta);

  late.arrives(metadata({ xml: "<domain>alpha</domain>" }));
  await settled();

  assert.match(page.text("meta-rows"), /beta/);
  assert.doesNotMatch(page.text("meta-rows"), /alpha/);
});

test("a metadata write keeps its window until it is answered", async (t) => {
  const written = later();
  const page = await vms(t, ["alpha"], "cluster", {
    answers: {
      "GET /vms/alpha/metadata": metadata({ label: "before" }),
      "PUT /vms/alpha/metadata": written.promise,
    },
  });
  await page.click(page.buttons("Metadata")[0]);
  await page.click(page.buttons("Edit", page.element("meta-rows"))[0]);
  page.element("edit-value").value = "after";

  await page.click("edit-go");
  page.document.dispatchEvent(
    new page.window.KeyboardEvent("keydown", { key: "Escape" })
  );
  await settled();

  assert.equal(page.shown("edit"), true);
  assert.equal(page.shown("meta"), true);
  written.arrives(metadata({ label: "after" }));
  await settled();
  assert.equal(page.shown("edit"), false);
  assert.match(page.text("meta-rows"), /after/);
});

test("a metadata reading that fails late says so in no other window", async (t) => {
  const late = later();
  const page = await vms(t, ["alpha", "beta"], "cluster", {
    answers: {
      "GET /vms/alpha/metadata": late.promise,
      "GET /vms/beta/metadata": later().promise,
    },
  });
  const [alpha, beta] = page.buttons("Metadata");
  await page.click(alpha);
  await page.click("meta-close");
  await page.click(beta);

  late.arrives(refusal(502, "alpha's image did not answer"));
  await settled();

  assert.equal(page.shown("meta-error"), false);
  // Beta is still being asked for.
  assert.equal(page.shown("meta-loading"), true);
});

test("a domain read late never fills another guest's editor", async (t) => {
  const late = later();
  const page = await vms(t, ["alpha", "beta"], "standalone", {
    answers: {
      "GET /vms/alpha/xml": late.promise,
      "GET /vms/beta/xml": { xml: "<domain>beta</domain>", host: "node1" },
    },
  });
  const [alpha, beta] = page.buttons("XML");
  await page.click(alpha);
  await page.click("domain-cancel");
  await page.click(beta);
  assert.equal(page.element("domain-text").value, "<domain>beta</domain>");
  assert.equal(page.shown("domain-loading"), false);

  late.arrives({ xml: "<domain>alpha</domain>", host: "node1" });
  await settled();

  assert.equal(page.text("domain-title"), "Domain of beta");
  assert.equal(page.element("domain-text").value, "<domain>beta</domain>");
});

test("a failed domain reading is said in its own window alone", async (t) => {
  const late = later();
  const page = await vms(t, ["alpha", "beta"], "standalone", {
    answers: {
      "GET /vms/alpha/xml": late.promise,
      "GET /vms/beta/xml": later().promise,
    },
  });
  const [alpha, beta] = page.buttons("XML");
  await page.click(alpha);
  await page.click("domain-cancel");
  await page.click(beta);

  late.arrives(refusal(502, "alpha's machine did not answer"));
  await settled();

  assert.equal(page.text("domain-error"), "");
  assert.equal(page.shown("domain-loading"), true);
});

test("a pinning profile is saved against the commit it was read at", async (t) => {
  let commit = "commit-read";
  const page = await vms(t, ["alpha"], "standalone", {
    answers: {
      "GET /vms": () => guests(["alpha"], "standalone", { inventory_commit: commit }),
    },
  });
  await page.click(page.buttons("Pinning profile")[0]);
  // Another reading lands under the window, after somebody else's commit.
  commit = "commit-of-somebody-else";
  page.run("Reread.readAgain()", "test");
  await settled();
  page.element("profile-text").value = "changed";

  await page.click("profile-save");
  await page.click("profile-later");

  const [sent] = page.node.sent("PUT /vms/alpha/seapath-alloc");
  assert.equal(sent.headers["If-Match"], "commit-read");
});

test("a reading keeps what was chosen in the add form", async (t) => {
  const page = await vms(t, ["alpha", "beta"], "cluster");
  await page.click("add");
  await page.choose("add-deployment", "standalone");
  await page.choose("add-host", "node3");
  page.element("add-colocated").options[1].selected = true;

  page.run("Reread.readAgain()", "test");
  await settled();

  assert.equal(page.element("add-deployment").value, "standalone");
  assert.equal(page.element("add-host").value, "node3");
  assert.deepEqual(
    [...page.element("add-colocated").selectedOptions].map((item) => item.value),
    ["beta"]
  );
});

test("a confirmation cannot be dismissed once its act has left", async (t) => {
  const answer = later();
  const page = await vms(t, ["alpha", "beta"], "standalone", {
    answers: { "POST /vms/alpha/stop": answer.promise },
  });
  await page.click(page.buttons("Stop")[0]);

  await page.click("confirm-go");

  assert.equal(page.element("confirm-cancel").disabled, true);
  answer.arrives(refusal(409, "a run is going"));
  await settled();
  assert.equal(page.element("confirm-cancel").disabled, false);
  assert.equal(page.text("confirm-error"), "a run is going");
});
