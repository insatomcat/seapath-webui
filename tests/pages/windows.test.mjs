// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// Every window that sends an act to the machines stays until it is answered:
// shut early, it reads as an act given up, which none of them can be.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, refusal, sample, settled } from "./harness.mjs";

const answers = Object.fromEntries(
  Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
);

const available = structuredClone(recorded["/playbooks"]).map((item) => ({
  ...item,
  available: true,
}));

const BACKUP = {
  "GET /backup": {
    ...recorded["/backup"],
    configured: true,
    target: "backup@server:/backups",
    runs_on: "node1",
  },
  "GET /backup/staging": { host: "node1", directories: [], volumes: [] },
  "GET /backup/connection": {
    server: "backup@server",
    key_path: "/root/.ssh/backup",
    host_keys: [{ key_type: "ssh-ed25519", fingerprint: "SHA256:x" }],
    uses_key: true,
    members: [
      { host: "node1", key: "ssh-ed25519 AAAA root@node1", reaches: false },
    ],
  },
};

const WINDOWS = [
  {
    act: "a refresh of every resource",
    page: "cluster",
    answers: {
      "GET /cluster": sample("PacemakerCluster", {
        available: true,
        resources: [sample("PacemakerResource", { id: "guest" })],
      }),
    },
    opens: (page) => page.click("refresh-all"),
    sends: "POST /cluster/resources/refresh",
    go: "confirm-go",
    shuts: "confirm-cancel",
    error: "confirm-error",
  },
  {
    act: "a stop of a workload",
    page: "containers",
    answers: {
      "GET /containers": sample("ContainersView", {
        mode: "cluster",
        containers: [
          sample("ContainerView", {
            name: "scada",
            managed: "pacemaker",
            resource: sample("PacemakerResource", { id: "scada", role: "started" }),
          }),
        ],
      }),
    },
    opens: (page) => page.click(page.buttons("Stop")[0]),
    sends: "POST /containers/scada/stop",
    go: "confirm-go",
    shuts: "confirm-cancel",
    error: "confirm-error",
  },
  {
    act: "a check for updates",
    page: "updates",
    answers: {},
    opens: (page) => page.click("check"),
    sends: "POST /software/check",
    go: "confirm-go",
    shuts: "confirm-cancel",
    error: "confirm-error",
  },
  {
    act: "a full backup",
    page: "backup",
    answers: BACKUP,
    opens: (page) => page.click("act-full"),
    sends: "POST /backup/full",
    go: "confirm-go",
    shuts: "confirm-cancel",
    error: "confirm-error",
  },
  {
    act: "a new partition",
    page: "backup",
    answers: {
      ...BACKUP,
      "GET /storage/local?host=node1": {
        host: "node1",
        hosts: ["node1"],
        disks: [{ path: "/dev/sdb", usable: true, size_bytes: 1, free_bytes: 1 }],
      },
    },
    opens: (page) => page.click("staging-volume"),
    sends: "POST /storage/local/node1/volumes",
    go: "volume-go",
    shuts: "volume-cancel",
    error: "volume-error",
  },
  {
    act: "the server's key trusted",
    page: "backup",
    answers: {
      ...BACKUP,
      "POST /backup/connection/scan": [
        { line: "k", key_type: "ssh-ed25519", fingerprint: "SHA256:x" },
      ],
      "PUT /backup/connection/key": {},
    },
    opens: (page) => page.click("connection-prepare"),
    sends: "POST /runs",
    go: "trust-go",
    shuts: "trust-cancel",
    error: "trust-error",
  },
  {
    act: "the backup keys installed",
    page: "backup",
    answers: BACKUP,
    opens: (page) => page.click("connection-install"),
    sends: "POST /backup/connection/install",
    go: "install-go",
    shuts: "install-cancel",
    error: "install-error",
  },
  {
    act: "an allocation strategy",
    page: "realtime",
    answers: {},
    opens: async (page) => {
      const select = page.document.querySelector("#card-map select");
      select.value = [...select.options].find((option) => !option.selected).value;
      select.dispatchEvent(new page.window.Event("change", { bubbles: true }));
      await settled();
    },
    sends: "PUT /realtime/pool/seapath-machine/strategy",
    go: "strategy-confirm-go",
    shuts: "strategy-cancel",
    error: "strategy-confirm-error",
  },
  {
    act: "a reboot of this machine",
    page: "node",
    answers: {},
    opens: (page) => page.click("reboot-open"),
    sends: "POST /node/reboot",
    go: "reboot-go",
    shuts: "reboot-cancel",
    error: "reboot-error",
  },
  {
    act: "a measurement",
    page: "realtime",
    answers: {
      "GET /playbooks?id=test_run_cyclictest&id=test_run_hwlatdetect&id=test_run_cyclictest_vms":
        available.filter((item) => item.entry.measures),
      "GET /realtime/measurements?limit=10&kind=cyclictest": [],
      "GET /realtime/measurements?limit=10&kind=hwlatdetect": [],
      "GET /realtime/measurements?limit=10&kind=guest_cyclictest": [],
    },
    opens: (page) => page.click("measure-go"),
    sends: "POST /runs",
    go: "measure-confirm-go",
    shuts: "measure-cancel",
    error: "measure-confirm-error",
  },
  {
    act: "a relaunch",
    page: "runs",
    answers: {
      "GET /runs?limit=50": [sample("RunRecord", { id: "one", state: "failed" })],
      "GET /runs/one": sample("RunRecord", { id: "one", state: "failed" }),
    },
    opens: (page) => page.click("relaunch"),
    sends: "POST /runs",
    go: "confirm-go",
    shuts: "confirm-cancel",
    error: "confirm-error",
  },
];

WINDOWS.forEach((item) => {
  test(item.act + " keeps its window until it is answered", async (t) => {
    const answer = later();
    const page = await open(t, item.page, {
      answers: { ...answers, ...item.answers, [item.sends]: answer.promise },
    });
    await item.opens(page);

    await page.click(item.go);

    assert.equal(page.node.sent(item.sends).length, 1);
    assert.equal(page.element(item.shuts).disabled, true);
    page.document.dispatchEvent(
      new page.window.KeyboardEvent("keydown", { key: "Escape" })
    );
    assert.equal(page.shown(item.go), true);

    answer.arrives(refusal(409, "a run is going"));
    await settled();
    assert.equal(page.element(item.shuts).disabled, false);
    assert.equal(page.text(item.error), "a run is going");
    assert.deepEqual(page.errors, []);
  });
});

test("a strategy is written against the commit it was read at", async (t) => {
  let commit = "commit-read";
  const page = await open(t, "realtime", {
    answers: {
      ...answers,
      "GET /realtime/pool": () => ({
        ...recorded["/realtime/pool"],
        inventory_commit: commit,
      }),
      "PUT /realtime/pool/seapath-machine/strategy": { run_id: "launched" },
    },
  });
  await WINDOWS.find((item) => item.page === "realtime").opens(page);
  commit = "commit-of-somebody-else";
  page.run("Reread.readAgain()", "test");
  await settled();

  await page.click("strategy-confirm-go");

  const [sent] = page.node.sent("PUT /realtime/pool/seapath-machine/strategy");
  assert.equal(sent.headers["If-Match"], "commit-read");
});
