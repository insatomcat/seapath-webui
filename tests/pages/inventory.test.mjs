// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The editor of the inventory page: it holds the desired state of the machines
// while an operator types it, so nothing typed is lost to an answer, and
// nothing but a file is ever opened as one.

import assert from "node:assert/strict";
import { test } from "node:test";

import { file, later, open, recorded, refusal, sample, settled } from "./harness.mjs";

const READ = "a".repeat(40);
const SAVED = "b".repeat(40);
const QUADLET = "GET /inventory/files/files/web.container";
const SYSLOG = "GET /inventory/files/files/syslog.conf";

const stored = (path) => ({
  path,
  size: 10,
  modified: "2026-12-25T10:00:00Z",
  text: true,
});

const committed = { commit: SAVED, message: "" };

function answers(more = {}) {
  return {
    ...Object.fromEntries(
      Object.entries(recorded).map(([path, answer]) => ["GET " + path, answer])
    ),
    "GET /inventory/folder": {
      ...recorded["/inventory/folder"],
      files: [stored("files/syslog.conf"), stored("files/web.container")],
    },
    "GET /inventory/raw": file("all:\n", READ),
    [QUADLET]: file("[Container]\n", READ),
    [SYSLOG]: file("*.* @log\n", READ),
    ...more,
  };
}

const opening = (t, more) => open(t, "inventory", { answers: answers(more) });

const item = (page, path) =>
  [...page.document.querySelectorAll("#tree .tree-item")].find((entry) =>
    entry.querySelector(".tree-name").textContent.endsWith(path)
  );

const inEditor = (page) => page.element("editor").value;

test("a new file opens empty", async (t) => {
  const page = await opening(t, {
    "GET /inventory/files/files/new.conf": refusal(404, "not in the folder"),
  });

  await page.click("new-file");
  await page.types("new-file-path", "files/new.conf");
  await page.click("new-file-go");

  assert.equal(page.text("editor-path"), "files/new.conf");
  assert.equal(inEditor(page), "");
});

test("a file that could not be read is not opened", async (t) => {
  const page = await opening(t, { [QUADLET]: refusal(500, "the disk is gone") });

  await page.click(item(page, "web.container"));

  assert.equal(page.text("editor-path"), "inventory.yaml");
  assert.equal(inEditor(page), "all:\n");
  assert.equal(page.text("editor-error"), "the disk is gone");
});

test("the editor stays on the last file opened", async (t) => {
  const slow = later();
  const page = await opening(t, { [QUADLET]: slow.promise });

  await page.click(item(page, "web.container"));
  await page.click(item(page, "syslog.conf"));
  slow.arrives(file("[Container]\n", READ));
  await settled();

  assert.equal(page.text("editor-path"), "files/syslog.conf");
  assert.equal(inEditor(page), "*.* @log\n");
});

test("a file clicked twice keeps what was typed after the first answer", async (t) => {
  const second = later();
  const page = await opening(t);
  let asked = 0;
  page.node.answers(QUADLET, () => {
    asked += 1;
    return asked === 1 ? file("[Container]\n", READ) : second.promise;
  });

  item(page, "web.container").click();
  item(page, "web.container").click();
  await settled();
  await page.types("editor", "[Container]\nImage=x\n");
  second.arrives(file("[Container]\n", READ));
  await settled();

  assert.equal(inEditor(page), "[Container]\nImage=x\n");
});

test("what is typed while a save is checked is still to be saved", async (t) => {
  const slow = later();
  const page = await opening(t, { "PUT /inventory/raw": slow.promise });

  await page.types("editor", "all: one\n");
  await page.click("save");
  await page.types("editor", "all: one two\n");
  slow.arrives(committed);
  await settled();

  assert.equal(page.node.sent("PUT /inventory/raw")[0].body.document, "all: one\n");
  assert.equal(page.text("editor-meta"), "unsaved changes");
  assert.equal(page.element("save").disabled, false);
  assert.equal(inEditor(page), "all: one two\n");
});

test("a save already sent is not sent again from the keyboard", async (t) => {
  const page = await opening(t, { "PUT /inventory/raw": later().promise });

  await page.types("editor", "all: one\n");
  await page.presses("editor", "s", { ctrlKey: true });
  await page.presses("editor", "s", { ctrlKey: true });

  assert.equal(page.node.sent("PUT /inventory/raw").length, 1);
});

test("a file being saved offers no other save of it", async (t) => {
  const page = await opening(t, { "PUT /inventory/raw": later().promise });
  await page.types("editor", "all: one\n");
  await page.click("save");

  await page.types("editor", "all: two\n");
  assert.equal(page.element("save").disabled, true);

  await page.click(item(page, "syslog.conf"));
  await page.click(item(page, "inventory.yaml"));
  assert.equal(inEditor(page), "all: two\n");
  assert.equal(page.element("save").disabled, true);
});

test("a save refused after another file was opened is said on that page", async (t) => {
  const slow = later();
  const page = await opening(t, { "PUT /inventory/raw": slow.promise });

  await page.types("editor", "all: one\n");
  await page.click("save");
  await page.click(item(page, "syslog.conf"));
  slow.fails(new Error("connection reset"));
  await settled();

  assert.equal(page.shown("editor-error"), false);
  assert.match(page.text("banner"), /inventory\.yaml was not saved/);
});

test("a save that landed is said to have landed, whatever the reading after it", async (t) => {
  const page = await opening(t, { "PUT /inventory/raw": committed });

  await page.types("editor", "all: one\n");
  page.node.answers("GET /inventory", refusal(500, "no answer"));
  await page.click("save");

  assert.match(page.text("banner"), /inventory\.yaml is saved/);
  assert.match(page.text("banner"), /no answer/);
  assert.equal(page.shown("editor-error"), false);
});

test("a file is saved against the commit it was read at", async (t) => {
  const path = "PUT /inventory/files/files/web.container";
  const page = await opening(t, { [path]: committed });

  await page.click(item(page, "web.container"));
  await page.types("editor", "[Container]\nImage=x\n");
  await page.click("save");
  await page.types("editor", "[Container]\nImage=y\n");
  await page.click("save");

  assert.deepEqual(
    page.node.sent(path).map((sent) => [sent.body, sent.headers["If-Match"]]),
    [
      ["[Container]\nImage=x\n", READ],
      ["[Container]\nImage=y\n", SAVED],
    ]
  );
});

test("a new file names the commit of the folder it was missing from", async (t) => {
  const path = "PUT /inventory/files/files/new.conf";
  const page = await opening(t, { [path]: committed });

  await page.click("new-file");
  await page.types("new-file-path", "files/new.conf");
  await page.click("new-file-go");
  await page.types("editor", "x\n");
  await page.click("save");

  assert.equal(
    page.node.sent(path)[0].headers["If-Match"],
    recorded["/inventory"].commit
  );
});

test("a file added leaves the inventory being typed as it is", async (t) => {
  const page = await opening(t, {
    "PUT /inventory/files/web.container": committed,
  });
  await page.types("editor", "all: typed\n");

  const input = page.element("file-input");
  const added = new page.window.File(["x"], "new.container");
  Object.defineProperty(input, "files", { value: [added] });
  page.node.answers("PUT /inventory/files/new.container", committed);
  input.dispatchEvent(new page.window.Event("change"));
  await page.click("upload");

  assert.match(page.text("banner"), /new\.container is stored/);
  assert.equal(page.text("editor-path"), "inventory.yaml");
  assert.equal(inEditor(page), "all: typed\n");
});

test("an inventory added is the one in the editor", async (t) => {
  const page = await opening(t, { "POST /inventory/import": committed });
  const input = page.element("file-input");
  const added = new page.window.File(["all: added\n"], "inventory.yaml");
  added.text = async () => "all: added\n";
  Object.defineProperty(input, "files", { value: [added] });
  page.node.answers("GET /inventory/raw", file("all: added\n", SAVED));
  input.dispatchEvent(new page.window.Event("change"));
  await page.click("upload");

  assert.equal(inEditor(page), "all: added\n");
});

test("a file stored over the one that is open is the one in the editor", async (t) => {
  const path = "/inventory/files/files/syslog.conf";
  const page = await opening(t, { ["PUT " + path]: committed });
  await page.click(item(page, "syslog.conf"));
  const input = page.element("file-input");
  const added = new page.window.File(["new\n"], "syslog.conf");
  Object.defineProperty(input, "files", { value: [added] });
  page.node.answers("GET " + path, file("new\n", SAVED));
  input.dispatchEvent(new page.window.Event("change"));
  const [named] = page.document.querySelectorAll("#pending input");
  named.value = "files/syslog.conf";
  named.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  named.dispatchEvent(new page.window.Event("change", { bubbles: true }));
  await page.click("upload");

  assert.equal(page.node.sent("PUT " + path).length, 1);
  assert.equal(inEditor(page), "new\n");
});

const REMOVAL = "DELETE /inventory/files/files/syslog.conf";

async function removing(t, answer) {
  const page = await opening(t, { [REMOVAL]: answer });
  await page.click(item(page, "syslog.conf"));
  await page.click("delete");
  await page.click("confirm-go");
  assert.equal(page.node.sent(REMOVAL).length, 1);
  return page;
}

test("a removal leaves the file opened meanwhile", async (t) => {
  const slow = later();
  const page = await removing(t, slow.promise);
  await page.click(item(page, "inventory.yaml"));
  await page.types("editor", "all: typed\n");
  slow.arrives(committed);
  await settled();

  assert.equal(page.text("editor-path"), "inventory.yaml");
  assert.equal(inEditor(page), "all: typed\n");
  assert.match(page.text("banner"), /files\/syslog\.conf is removed/);
});

test("a removal refused after another file was opened is said on that page", async (t) => {
  const slow = later();
  const page = await removing(t, slow.promise);
  await page.click(item(page, "inventory.yaml"));
  slow.arrives(refusal(409, "in use"));
  await settled();

  assert.equal(page.shown("editor-error"), false);
  assert.match(page.text("banner"), /syslog\.conf was not removed: in use/);
});

test("a removal that landed is said to have landed, whatever the reading after it", async (t) => {
  const slow = later();
  const page = await removing(t, slow.promise);
  page.node.answers("GET /inventory", refusal(500, "no answer"));
  slow.arrives(committed);
  await settled();

  assert.match(page.text("banner"), /syslog\.conf is removed.*no answer/);
  assert.equal(page.shown("editor-error"), false);
});

test("a revert keeps the changes that are not saved", async (t) => {
  const [last] = recorded["/inventory/history?limit=20"];
  const page = await opening(t, {
    ["POST /inventory/revert/" + last.hash]: committed,
  });
  await page.types("editor", "all: typed\n");

  await page.click("history-open");
  await page.click(page.buttons("revert")[0]);

  assert.equal(inEditor(page), "all: typed\n");
  assert.equal(page.text("editor-meta"), "unsaved changes");
});

test("a revert reads again a file that was open and unchanged", async (t) => {
  const [last] = recorded["/inventory/history?limit=20"];
  const page = await opening(t, {
    ["POST /inventory/revert/" + last.hash]: committed,
  });
  page.node.answers("GET /inventory/raw", file("before:\n", SAVED));

  await page.click("history-open");
  await page.click(page.buttons("revert")[0]);

  assert.equal(inEditor(page), "before:\n");
});

test("a revert that is refused says so in the window it was asked in", async (t) => {
  const [last] = recorded["/inventory/history?limit=20"];
  const slow = later();
  const page = await opening(t, {
    ["POST /inventory/revert/" + last.hash]: () => slow.promise,
  });

  await page.click("history-open");
  const button = page.buttons("revert")[0];
  await page.click(button);
  assert.equal(button.disabled, true);
  assert.equal(page.element("history-close").disabled, true);
  slow.arrives(refusal(409, "a later commit changed the same lines"));
  await settled();

  assert.equal(page.text("history-error"), "a later commit changed the same lines");
  assert.equal(page.shown("history-error"), true);
  assert.equal(button.disabled, false);
});

test("the history this browser kept reverts nothing", async (t) => {
  const before = await opening(t);
  const page = await open(t, "inventory", { answers: {}, kept: before.kept() });

  assert.equal(page.buttons("revert")[0].disabled, true);
});

test("the remarks are about the text in the editor", async (t) => {
  const first = later();
  const remark = (name) => ({
    roles_read: true,
    remarks: [{ name, where: ["machine"], message: "Nothing reads it." }],
  });
  const page = await opening(t, {
    "GET /inventory/vocabulary": { terms: [] },
    "POST /inventory/raw/assist": first.promise,
  });
  await page.click("assistant");
  page.node.answers("POST /inventory/raw/assist", remark("second"));
  await page.types("editor", "second: 1\n");
  await page.elapse(1000);
  first.arrives(remark("first"));
  await settled();

  assert.match(page.text("editor-remarks"), /^second/);

  const last = later();
  page.node.answers("POST /inventory/raw/assist", last.promise);
  await page.types("editor", "third: 1\n");
  await page.elapse(1000);
  await page.click(item(page, "syslog.conf"));
  last.arrives(remark("third"));
  await settled();

  assert.equal(page.shown("editor-remarks"), false);
});

test("a check answers about the file it was asked of", async (t) => {
  const slow = later();
  const page = await opening(t, { "POST /inventory/raw/check": slow.promise });

  await page.click("check");
  await page.click(item(page, "syslog.conf"));
  slow.arrives({
    findings: [{ level: "error", rule: "r", host: null, message: "m" }],
  });
  await settled();

  assert.equal(page.shown("editor-findings"), false);
});

test("what the inventory was refused is not said of another file", async (t) => {
  for (const [button, request] of [
    ["check", "POST /inventory/raw/check"],
    ["propose", "GET /inventory/proposed"],
  ]) {
    const slow = later();
    const page = await opening(t, {
      "GET /inventory/raw": file("", null),
      [request]: slow.promise,
    });
    await page.click(button);
    await page.click(item(page, "syslog.conf"));
    slow.arrives(refusal(500, "no answer"));
    await settled();

    assert.equal(page.node.sent(request).length, 1);
    assert.equal(page.shown("editor-error"), false, button);
  }
});

test("a proposed inventory is not written over another file", async (t) => {
  const slow = later();
  const page = await opening(t, {
    "GET /inventory/raw": file("", null),
    "GET /inventory/proposed": slow.promise,
  });
  await page.click("propose");
  await page.click(item(page, "syslog.conf"));
  slow.arrives(file("all: proposed\n"));
  await settled();
  assert.equal(inEditor(page), "*.* @log\n");

  await page.click(item(page, "inventory.yaml"));
  assert.equal(inEditor(page), "all: proposed\n");
  assert.equal(page.text("editor-meta"), "unsaved changes");
});

test("an assistant switched off says nothing more", async (t) => {
  const slow = later();
  const page = await opening(t, {
    "GET /inventory/vocabulary": { terms: [] },
    "POST /inventory/raw/assist": slow.promise,
  });
  await page.click("assistant");
  await page.click("assistant");
  slow.arrives({
    roles_read: true,
    remarks: [{ name: "x", where: ["machine"], message: "Nothing reads it." }],
  });
  await settled();

  assert.equal(page.shown("editor-remarks"), false);
});

test("a proposed inventory leaves what was typed since it was asked", async (t) => {
  const slow = later();
  const page = await opening(t, {
    "GET /inventory/raw": file("", null),
    "GET /inventory/proposed": slow.promise,
  });

  await page.click("propose");
  await page.types("editor", "all: typed\n");
  slow.arrives(file("all: proposed\n"));
  await settled();

  assert.equal(inEditor(page), "all: typed\n");
  assert.match(page.text("editor-error"), /typed/);
});

const replicas = (status) => ({
  commit: READ,
  replicas: [sample("Replica", { host: "peer", status })],
});

test("the other machines are not said to hold a commit nobody asked them about", async (t) => {
  const page = await opening(t, {
    "GET /inventory/replicas": replicas("up_to_date"),
    "PUT /inventory/raw": committed,
  });
  assert.match(page.text("replicas-state"), /all at this commit/);

  page.node.answers("GET /inventory/replicas", later().promise);
  await page.types("editor", "all: one\n");
  await page.click("save");

  assert.doesNotMatch(page.text("replicas-state"), /all at this commit/);
});

test("a reading asked before a replication does not undo what it answered", async (t) => {
  const page = await opening(t, {
    "GET /inventory/replicas": replicas("behind"),
    "PUT /inventory/raw": committed,
    "POST /inventory/replicate": replicas("updated"),
  });
  const slow = later();
  page.node.answers("GET /inventory/replicas", slow.promise);
  await page.types("editor", "all: one\n");
  await page.click("save");

  await page.click("replicas-open");
  await page.click("replicate");
  slow.arrives(replicas("behind"));
  await settled();

  assert.match(page.text("replicas-state"), /all at this commit/);
});

test("machines that could not be asked are said on the page", async (t) => {
  const page = await opening(t, {
    "GET /inventory/replicas": refusal(500, "no key"),
  });

  assert.equal(page.shown("replicas-open"), true);
  assert.match(page.text("replicas-state"), /could not be asked/);
});

test("a file opened from the kept folder stays open when the page is read", async (t) => {
  const before = await opening(t);
  const slow = later();
  const page = await open(t, "inventory", {
    answers: answers({ "GET /inventory/folder": slow.promise }),
    kept: before.kept(),
  });

  await page.click(item(page, "syslog.conf"));
  slow.arrives(answers()["GET /inventory/folder"]);
  await settled();

  assert.equal(page.text("editor-path"), "files/syslog.conf");
});

// The list of names, open under the caret.

async function completing(t) {
  const page = await opening(t, {
    "GET /inventory/raw": file("all:\n  first: 1\n  second: 2\n", READ),
    "GET /inventory/vocabulary": {
      terms: [{ name: "isolcpus", scope: "any", summary: "", reviewed: true }],
    },
    "POST /inventory/raw/assist": { roles_read: true, remarks: [] },
  });
  await page.click("assistant");
  const editor = page.element("editor");
  editor.focus();
  editor.value = "all:\n  iso\n  first: 1\n  second: 2\n";
  editor.setSelectionRange(10, 10);
  editor.dispatchEvent(new page.window.Event("input", { bubbles: true }));
  assert.equal(page.document.querySelector(".completion").hidden, false);
  return { page, editor };
}

test("a name taken from the list replaces what was typed of it", async (t) => {
  const { page, editor } = await completing(t);

  await page.presses("editor", "Tab");

  assert.equal(editor.value, "all:\n  isolcpus: \n  first: 1\n  second: 2\n");
});

test("a caret moved away from the list takes the list with it", async (t) => {
  const { page, editor } = await completing(t);

  // A click two lines below, which types nothing and leaves the focus.
  editor.setSelectionRange(33, 33);
  await page.presses("editor", "Enter");

  assert.match(editor.value, /^all:\n {2}iso\n {2}first: 1\n {2}second: 2\n/);
  assert.equal(page.document.querySelector(".completion").hidden, true);
});

test("a key pressed away from the list does what it does without one", async (t) => {
  const { page, editor } = await completing(t);
  editor.setSelectionRange(33, 33);
  const pressed = new page.window.KeyboardEvent("keydown", {
    key: "ArrowDown",
    bubbles: true,
    cancelable: true,
  });
  editor.dispatchEvent(pressed);

  assert.equal(pressed.defaultPrevented, false);
});

test("a name clicked once the caret has moved is not written", async (t) => {
  const { page, editor } = await completing(t);
  const before = editor.value;
  editor.setSelectionRange(33, 33);
  page.document
    .querySelector(".completion [role=option]")
    .dispatchEvent(new page.window.MouseEvent("mousedown", { bubbles: true }));

  assert.equal(editor.value, before);
  assert.equal(page.document.querySelector(".completion").hidden, true);
});
