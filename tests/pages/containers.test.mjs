// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The Containers page: the site values and the files of one workload, and a
// delivery on its way in.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, refusal, sample, settled } from "./harness.mjs";

function containers(names) {
  return sample("ContainersView", {
    mode: "cluster",
    scopes: ["node1", "node2"].map((name) =>
      sample("ScopeOption", { kind: "host", name, machines: [name] })
    ),
    containers: names.map((name) =>
      sample("ContainerView", {
        name,
        managed: "pacemaker",
        variable: "cluster_containers",
        values_editable: true,
        readable: true,
        file_name: name + ".container",
        resource: sample("PacemakerResource", { id: name, role: "started" }),
      })
    ),
  });
}

function values(current) {
  return {
    values: [
      { key: "address", format: "string", description: "Its address", current },
    ],
  };
}

function files(content) {
  return { files: [{ file_name: "a.container", src: "a", dest: "a", content }] };
}

async function page(t, answers) {
  return open(t, "containers", {
    answers: { "GET /containers": containers(["alpha", "beta"]), ...answers },
  });
}

function field(opened) {
  return opened.element("values-form").querySelector("[data-key]");
}

test("the values window drops the form of the workload it showed before", async (t) => {
  const reading = later();
  const opened = await page(t, {
    "GET /containers/alpha/values": values("10.0.0.1"),
    "GET /containers/beta/values": reading.promise,
  });
  const [alpha, beta] = opened.buttons("Values");
  await opened.click(alpha);
  assert.equal(field(opened).value, "10.0.0.1");
  await opened.click("values-cancel");

  await opened.click(beta);

  assert.equal(field(opened), null);
  assert.equal(opened.element("values-go").disabled, true);
  assert.equal(opened.element("values-apply").disabled, true);
  reading.arrives(values("10.0.0.2"));
  await settled();
  assert.equal(field(opened).value, "10.0.0.2");
  assert.equal(opened.element("values-go").disabled, false);
  assert.equal(opened.element("values-apply").disabled, false);
});

test("values that could not be read cannot be saved", async (t) => {
  const opened = await page(t, {
    "GET /containers/alpha/values": values("10.0.0.1"),
    "GET /containers/beta/values": refusal(502, "no answer"),
  });
  const [alpha, beta] = opened.buttons("Values");
  await opened.click(alpha);
  await opened.click("values-cancel");

  await opened.click(beta);

  assert.equal(opened.text("values-error"), "no answer");
  assert.equal(field(opened), null);
  assert.equal(opened.element("values-apply").disabled, true);
});

test("values read late never fill another workload's form", async (t) => {
  const late = later();
  const opened = await page(t, {
    "GET /containers/alpha/values": late.promise,
    "GET /containers/beta/values": values("10.0.0.2"),
  });
  const [alpha, beta] = opened.buttons("Values");
  await opened.click(alpha);
  await opened.click("values-cancel");
  await opened.click(beta);

  late.arrives(values("10.0.0.1"));
  await settled();

  assert.equal(opened.text("values-title"), "Site values of beta");
  assert.equal(field(opened).value, "10.0.0.2");
});

test("a reading that fails late says so in no other window", async (t) => {
  const values = later();
  const quadlet = later();
  const opened = await page(t, {
    "GET /containers/alpha/values": values.promise,
    "GET /containers/beta/values": later().promise,
    "GET /containers/alpha/files": quadlet.promise,
    "GET /containers/beta/files": later().promise,
  });
  const [alpha, beta] = opened.buttons("Values");
  await opened.click(alpha);
  await opened.click("values-cancel");
  await opened.click(beta);
  await opened.click("values-cancel");
  await opened.click(opened.buttons("alpha.container")[0]);
  await opened.click("quadlet-close");
  await opened.click(opened.buttons("beta.container")[0]);

  values.arrives(refusal(502, "alpha did not answer"));
  quadlet.arrives(refusal(502, "alpha did not answer"));
  await settled();

  assert.equal(opened.element("values-error").hidden, true);
  assert.equal(opened.shown("quadlet-error"), false);
  assert.equal(opened.shown("quadlet-loading"), true);
});

test("values being saved keep their window", async (t) => {
  const answer = later();
  const opened = await page(t, {
    "GET /containers/alpha/values": values("10.0.0.1"),
    "PUT /containers/alpha/values": answer.promise,
  });
  await opened.click(opened.buttons("Values")[0]);

  await opened.click("values-apply");

  ["values-cancel", "values-go", "values-apply"].forEach((id) =>
    assert.equal(opened.element(id).disabled, true, id)
  );
  answer.arrives(refusal(400, "address is refused"));
  await settled();
  ["values-cancel", "values-go", "values-apply"].forEach((id) =>
    assert.equal(opened.element(id).disabled, false, id)
  );
  assert.equal(opened.text("values-error"), "address is refused");
});

test("files read late never show under another workload's name", async (t) => {
  const late = later();
  const opened = await page(t, {
    "GET /containers/alpha/files": late.promise,
    "GET /containers/beta/files": files("beta's quadlet"),
  });
  await opened.click(opened.buttons("alpha.container")[0]);
  await opened.click("quadlet-close");
  await opened.click(opened.buttons("beta.container")[0]);

  late.arrives(files("alpha's quadlet"));
  await settled();

  assert.equal(opened.text("quadlet-title"), "beta");
  assert.equal(opened.text("quadlet-text"), "beta's quadlet");
  assert.equal(opened.element("quadlet-files").children.length, 1);
  assert.equal(opened.shown("quadlet-loading"), false);
});

test("a reading keeps the machine chosen for the next container", async (t) => {
  const opened = await page(t, {});
  await opened.click("add");
  await opened.choose("add-scope", "host:node2");

  opened.run("Reread.readAgain()", "test");
  await settled();

  assert.equal(opened.element("add-scope").value, "host:node2");
});

function delivery(id, name) {
  return sample("StagedDelivery", {
    id,
    name,
    proposed: name,
    version: "1.0",
    nodes: ["node1", "node2"],
  });
}

async function chosen(opened) {
  await opened.click("install");
  Object.defineProperty(opened.element("delivery-file"), "files", {
    value: [{ name: "delivery.tar" }],
    configurable: true,
  });
}

test("a delivery being installed cannot be dismissed", async (t) => {
  const installing = later();
  const opened = await page(t, {
    "POST /containers/deliveries": delivery("one", "scada"),
    "POST /containers/deliveries/one/install": installing.promise,
    "DELETE /containers/deliveries/one": {},
  });
  await chosen(opened);
  await opened.click("delivery-check");

  await opened.click("delivery-go");

  assert.equal(opened.element("delivery-cancel").disabled, true);
  opened.document.dispatchEvent(
    new opened.window.KeyboardEvent("keydown", { key: "Escape" })
  );
  await settled();
  assert.equal(opened.shown("delivery"), true);
  assert.deepEqual(opened.node.sent("DELETE /containers/deliveries/one"), []);

  installing.arrives({ run_id: "launched", commit: null, playbook: "p" });
  await settled();
  assert.equal(opened.shown("run-watch"), true);
  assert.equal(opened.element("delivery-cancel").disabled, false);
});

test("a delivery checked after its window was shut is let go", async (t) => {
  const checking = later();
  const opened = await page(t, {
    "POST /containers/deliveries": checking.promise,
    "DELETE /containers/deliveries/one": {},
  });
  await chosen(opened);
  await opened.click("delivery-check");
  await opened.click("delivery-cancel");
  await opened.click("install");
  assert.equal(opened.element("delivery-check").disabled, false);
  assert.equal(opened.shown("delivery-loading"), false);

  checking.arrives(delivery("one", "scada"));
  await settled();

  assert.equal(opened.shown("delivery-pick"), true);
  assert.equal(opened.shown("delivery-summary"), false);
  assert.equal(opened.node.sent("DELETE /containers/deliveries/one").length, 1);
});

test("a delivery refused after its window was shut says so to nobody", async (t) => {
  const checking = later();
  const opened = await page(t, { "POST /containers/deliveries": checking.promise });
  await chosen(opened);
  await opened.click("delivery-check");
  await opened.click("delivery-cancel");
  await opened.click("install");

  checking.arrives(refusal(400, "not an archive"));
  await settled();

  assert.equal(opened.shown("delivery-error"), false);
});

test("a delivery checked in place of another lets the other go", async (t) => {
  let sent = 0;
  const opened = await page(t, {
    "POST /containers/deliveries": () => {
      sent += 1;
      return sent === 1
        ? sample("StagedDelivery", { id: "one", findings: ["no quadlet in it"] })
        : delivery("two", "scada");
    },
    "DELETE /containers/deliveries/one": {},
  });
  await chosen(opened);
  await opened.click("delivery-check");
  assert.match(opened.text("delivery-findings"), /no quadlet in it/);

  await opened.click("delivery-check");

  assert.equal(opened.shown("delivery-summary"), true);
  assert.equal(opened.node.sent("DELETE /containers/deliveries/one").length, 1);
});
