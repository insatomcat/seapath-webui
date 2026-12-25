// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The Backup page: the machine whose disk is partitioned, the settings that
// are committed, and the restore that has left.

import assert from "node:assert/strict";
import { test } from "node:test";

import { later, open, recorded, refusal, settled } from "./harness.mjs";

function backup(fields = {}) {
  return {
    ...recorded["/backup"],
    configured: true,
    target: "backup@server:/backups",
    runs_on: "node1",
    settings: [
      {
        key: "remote_shell",
        name: "backup_restore_remote_shell",
        label: "Remote shell",
        help: "",
        value: "ssh",
        required: true,
      },
    ],
    commit: "commit-read",
    ...fields,
  };
}

function disks(host) {
  return {
    host,
    hosts: ["node1", "node2", "node3"],
    note: "",
    declared: [],
    mounts: [],
    volume_groups: [],
    disks: [
      {
        path: "/dev/" + host,
        usable: true,
        system: false,
        size_bytes: 1024,
        free_bytes: 1024,
      },
    ],
  };
}

const answers = {
  "GET /backup": backup(),
  "GET /backup/staging": { host: "node1", directories: [], volumes: [] },
  "GET /backup/connection": { server: "backup@server", members: [], host_keys: [] },
};

test("the disks shown are those of the last machine chosen", async (t) => {
  const slow = later();
  const page = await open(t, "backup", {
    answers: {
      ...answers,
      "GET /storage/local?host=node1": disks("node1"),
      "GET /storage/local?host=node2": slow.promise,
      "GET /storage/local?host=node3": disks("node3"),
    },
  });
  await page.click("staging-volume");
  await page.choose("volume-host", "node2");
  await page.choose("volume-host", "node3");

  slow.arrives(disks("node2"));
  await settled();

  assert.equal(page.element("volume-host").value, "node3");
  assert.match(page.text("volume-summary"), /on node3 alone/);
  assert.match(page.text("volume-disks"), /\/dev\/node3/);
  assert.equal(page.shown("volume-loading"), false);
});

test("a machine that fails late says so over no other machine's disks", async (t) => {
  const slow = later();
  const page = await open(t, "backup", {
    answers: {
      ...answers,
      "GET /storage/local?host=node1": disks("node1"),
      "GET /storage/local?host=node2": slow.promise,
      "GET /storage/local?host=node3": later().promise,
    },
  });
  await page.click("staging-volume");
  await page.choose("volume-host", "node2");
  await page.choose("volume-host", "node3");

  slow.arrives(refusal(502, "node2 did not answer"));
  await settled();

  assert.equal(page.shown("volume-note"), false);
  assert.equal(page.shown("volume-loading"), true);
});

test("the server's keys are listed once, however often they were asked for", async (t) => {
  const scans = [later(), later()];
  const page = await open(t, "backup", {
    answers: {
      ...answers,
      "POST /backup/connection/scan": () =>
        scans[page.node.sent("POST /backup/connection/scan").length - 1].promise,
    },
  });
  await page.click("connection-prepare");
  await page.click("trust-cancel");
  await page.click("connection-prepare");

  const key = { line: "k", key_type: "ssh-ed25519", fingerprint: "SHA256:x" };
  scans.forEach((scan) => scan.arrives([key]));
  await settled();

  assert.equal(page.element("trust-keys").children.length, 1);
});

test("the settings are committed against the version they were read at", async (t) => {
  let commit = "commit-read";
  const page = await open(t, "backup", {
    answers: {
      ...answers,
      "GET /backup": () => backup({ commit }),
      "PUT /backup/settings": {},
    },
  });
  await page.click("settings-open");
  commit = "commit-of-somebody-else";
  page.run("Reread.readAgain()", "test");
  await settled();

  await page.click("settings-save");

  const [sent] = page.node.sent("PUT /backup/settings");
  assert.equal(sent.headers["If-Match"], "commit-read");
});

test("a restore that has left keeps its window", async (t) => {
  const answer = later();
  const page = await open(t, "backup", {
    answers: {
      ...answers,
      "GET /backup/catalogue": {
        read_from: "node1",
        backups: [
          {
            date: "202603110836",
            guests: [{ guest: "alpha", disks: 1, dates: ["202603110836"] }],
          },
        ],
      },
      "POST /backup/restore": answer.promise,
    },
  });
  await page.click("act-list");
  await page.click(page.buttons("Restore", page.element("catalogue-rows"))[0]);

  await page.click("restore-go");

  assert.equal(page.element("catalogue-close").disabled, true);
  assert.equal(page.element("restore-back").disabled, true);
  answer.arrives(refusal(409, "a run is going"));
  await settled();
  assert.equal(page.element("catalogue-close").disabled, false);
  assert.equal(page.element("restore-back").disabled, false);
  assert.equal(page.text("restore-error"), "a run is going");
});
