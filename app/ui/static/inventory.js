// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The inventory page: a folder of files, and an editor for them.
//
// The desired state of these machines is a folder: `inventory.yaml` and the
// files a dozen roles name from it. So the page is the folder on the left and
// the open file on the right, and the acts are the ones a folder has: open,
// edit, save, add, delete. Every one of them is a commit, and the history at
// the bottom is the audit trail.
//
// The files the inventory names and this folder does not hold are listed in
// the tree as well, greyed. A run would stop at the task that copies one, on
// every host at once, and finding that out here costs nothing.

(function () {
  const INVENTORY = "inventory.yaml";

  const state = {
    me: null,
    // The commit the open inventory was read at, echoed as `If-Match` so two
    // browsers editing the same file cannot silently overwrite each other.
    commit: null,
    maxFileBytes: 4 * 1024 * 1024,
    entries: [],
    buffers: new Map(),
    current: null,
    pending: [],
    confirm: null,
  };

  function element(id) {
    return document.getElementById(id);
  }

  function admin() {
    return state.me !== null && Chrome.isAdmin(state.me);
  }

  function humanSize(bytes) {
    const units = ["B", "kB", "MB", "GB", "TB"];
    let size = bytes;
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
      size /= 1024;
      unit += 1;
    }
    return (unit === 0 ? size : size.toFixed(1)) + " " + units[unit];
  }

  function normalise(path) {
    return (path || "").trim().replace(/^\/+/, "").replace(/\/+$/, "");
  }

  function keyOf(store, path) {
    return store + ":" + path;
  }

  // The path is a URL segment by segment: a file called `snmpd.conf copy` is a
  // legitimate name and a broken URL.
  function route(store, path) {
    return (
      "/inventory/" +
      store +
      "/" +
      path.split("/").map(encodeURIComponent).join("/")
    );
  }

  function showBanner(messages) {
    const banner = element("banner");
    banner.replaceChildren();
    messages.forEach((message) => {
      const line = document.createElement("div");
      line.textContent = message;
      banner.append(line);
    });
    banner.hidden = messages.length === 0;
  }

  function showError(id, message) {
    const target = element(id);
    target.textContent = message;
    target.hidden = !message;
  }

  // One line for every act that has to ask once before it happens. A modal
  // belongs to the one act that disturbs a running machine, which is the apply
  // on the Deployment page; nothing here leaves this browser until it is saved.
  function ask(question, label, action) {
    state.confirm = action;
    element("confirm-question").textContent = question;
    element("confirm-go").textContent = label;
    element("confirm-line").hidden = false;
  }

  function stopAsking() {
    state.confirm = null;
    element("confirm-line").hidden = true;
  }

  element("confirm-go").addEventListener("click", async () => {
    const action = state.confirm;
    stopAsking();
    if (action) {
      await action();
    }
  });

  element("confirm-cancel").addEventListener("click", stopAsking);

  // The folder, as one list

  async function loadFolder(pending) {
    const [inventory, folder, references] = await Promise.all(
      pending || [
        API.get("/inventory"),
        API.get("/inventory/folder"),
        API.get("/inventory/references"),
      ]
    );

    state.commit = inventory.commit;
    state.maxFileBytes = folder.max_file_bytes || state.maxFileBytes;

    const entries = [
      {
        store: "inventory",
        path: INVENTORY,
        editable: true,
        seeded: inventory.seeded,
      },
    ];
    folder.files.forEach((file) =>
      entries.push({
        store: "files",
        path: file.path,
        size: file.size,
        modified: file.modified,
        editable: file.text,
      })
    );
    folder.artefacts.forEach((file) =>
      entries.push({
        store: "artefacts",
        path: file.path,
        size: file.size,
        modified: file.modified,
        editable: false,
      })
    );
    entries.push(...missingEntries(references, entries));
    state.entries = entries;

    fillReferences(references);
    element("folder-note").textContent =
      "A file over " +
      humanSize(state.maxFileBytes) +
      " is stored as an artefact: a run mounts it in the same place, and git " +
      "does not carry it." +
      (folder.free_bytes
        ? " There is " + humanSize(folder.free_bytes) + " left for them."
        : "");

    // A banner for what the tree cannot say. The missing files are in the
    // tree, where the answer is one click away, so repeating them here would
    // be noise over the thing that fixes them.
    //
    // Each line names the machine it is about. Almost every rule here is per
    // host, and on a cluster the wording is identical for all of them: "No PTP
    // interface" over four machines is four identical lines and no way to tell
    // which one is missing it, or whether the one that is meant to be missing
    // it is the one being reported.
    const messages = (inventory.validation.findings || [])
      .filter(
        (finding) =>
          finding.level === "warning" &&
          finding.rule !== "referenced_file_present"
      )
      .map((finding) =>
        finding.host ? finding.host + ": " + finding.message : finding.message
      );
    if (inventory.parse_error) {
      messages.unshift(
        "The inventory does not parse: " +
          inventory.parse_error +
          " Everything else on this page still works, and the file is open " +
          "on the right."
      );
    }
    if (!admin()) {
      messages.push("Changing the inventory requires the admin role.");
    }
    showBanner(messages);
    return inventory;
  }

  // A file the inventory names that nothing here holds. Listed beside the
  // files that do exist, because that is where an operator is looking when
  // they find out, and clicking one opens it as a file to write.
  function missingEntries(references, existing) {
    const held = new Set(existing.map((entry) => entry.path));
    const seen = new Set();
    const missing = [];
    references.forEach((reference) => {
      if (reference.found) {
        return;
      }
      const path = reference.expected || reference.value;
      if (seen.has(path) || held.has(path)) {
        return;
      }
      seen.add(path);
      missing.push({
        store: "missing",
        path,
        editable: Boolean(reference.expected),
        reference,
      });
    });
    return missing;
  }

  function fillReferences(references) {
    const body = document.querySelector("#references-table tbody");
    body.replaceChildren();
    references.forEach((reference) => {
      const row = document.createElement("tr");
      [reference.host, reference.variable, reference.value].forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      });
      const where = document.createElement("td");
      if (reference.found) {
        where.textContent = reference.where || "resolved at run time";
      } else {
        where.className = "missing";
        where.textContent = reference.expected
          ? "missing, expected at " + reference.expected
          : "points above the folder, no run can reach it";
      }
      row.append(where);
      body.append(row);
    });
    element("references-empty").hidden = references.length > 0;
    element("references-table").hidden = references.length === 0;
  }

  // The tree

  const GROUPS = [
    ["inventory", ""],
    ["files", "Files, versioned with it"],
    ["artefacts", "Artefacts, kept out of git"],
    ["missing", "Named by the inventory, not here"],
  ];

  function render() {
    const tree = element("tree");
    tree.replaceChildren();

    const shown = state.entries.slice();
    // A file created here and not saved yet has no entry on disk, so it is
    // added to the list: an editor that hides the file you are typing into is
    // an editor that loses it.
    state.buffers.forEach((buffer) => {
      if (buffer.isNew && !shown.some((entry) => entry.path === buffer.path)) {
        shown.push({
          store: buffer.store,
          path: buffer.path,
          editable: true,
          isNew: true,
        });
      }
    });

    GROUPS.forEach(([store, label]) => {
      const group = shown
        .filter((entry) => entry.store === store)
        .sort((left, right) => left.path.localeCompare(right.path));
      if (!group.length) {
        return;
      }
      if (label) {
        const heading = document.createElement("li");
        heading.className = "tree-group";
        heading.textContent = label;
        tree.append(heading);
      }
      group.forEach((entry) => tree.append(treeItem(entry)));
    });
  }

  function treeItem(entry) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "tree-item";
    if (entry.store === "missing") {
      button.classList.add("missing");
    }
    const key = keyOf(
      entry.store === "missing" ? "files" : entry.store,
      entry.path
    );
    if (key === state.current) {
      button.classList.add("current");
    }

    const buffer = state.buffers.get(key);
    const dirty = buffer !== undefined && buffer.text !== buffer.saved;

    const name = document.createElement("span");
    name.className = "tree-name";
    name.textContent = (dirty ? "● " : "") + entry.path;
    button.append(name);

    const note = document.createElement("span");
    note.className = "tree-note";
    if (entry.store === "inventory") {
      note.textContent = entry.seeded ? "desired state" : "empty";
    } else if (entry.isNew) {
      note.textContent = "new";
    } else if (entry.store === "missing") {
      note.textContent = entry.editable ? "missing" : "unreachable";
      button.title =
        entry.reference.host +
        ": " +
        entry.reference.variable +
        " names " +
        entry.reference.value;
    } else {
      note.textContent = humanSize(entry.size);
    }
    button.append(note);

    button.addEventListener("click", () => open(entry));
    item.append(button);
    return item;
  }

  // The editor

  // The text, and the commit it was read at, out of one answer. A refusal is
  // thrown: its body would otherwise open as the inventory, ready to be saved.
  async function readInventory() {
    const response = await fetch("api/v1/inventory/raw", {
      credentials: "same-origin",
    });
    if (!response.ok) {
      throw new Error(
        "The inventory could not be read (HTTP " + response.status + ")."
      );
    }
    return {
      text: await response.text(),
      commit: response.headers.get("X-Inventory-Commit"),
    };
  }

  // `pending` is that answer, already being fetched. The inventory file is the
  // one this page opens by itself on every visit, and its URL is fixed, so the
  // request leaves with the folder's rather than waiting for it to land: that
  // was a second round trip to the node before the editor had anything in it.
  async function open(entry, pending) {
    const store = entry.store === "missing" ? "files" : entry.store;
    const key = keyOf(store, entry.path);
    showError("editor-error", "");
    showFindings([]);
    showRemarks(null);
    stopAsking();

    if (!state.buffers.has(key)) {
      const read = { text: "", commit: null };
      if (entry.store === "inventory") {
        try {
          Object.assign(read, await (pending || readInventory()));
        } catch (failure) {
          showError("editor-error", failure.message);
          return;
        }
      } else if (entry.store !== "missing" && entry.editable) {
        read.text = await fetch("api/v1" + route(store, entry.path), {
          credentials: "same-origin",
        }).then((response) => response.text());
      }
      state.buffers.set(key, {
        store,
        path: entry.path,
        text: read.text,
        saved: read.text,
        // The version this buffer was read at, which is what a save has to
        // name. The folder's head moves under an editor open on it, as soon as
        // any other file here is written, and echoing that would turn the
        // check into a formality.
        commit: read.commit,
        // A missing file is a file to write: the buffer is new, and saving it
        // creates it where the inventory already says it is.
        isNew: entry.store === "missing" || Boolean(entry.isNew),
        editable: entry.editable,
        entry,
      });
    }
    state.current = key;
    renderEditor();
    render();
    runAssistant();
  }

  function currentBuffer() {
    return state.current === null ? null : state.buffers.get(state.current);
  }

  function renderEditor() {
    const buffer = currentBuffer();
    const editor = element("editor");
    const download = element("editor-download");
    const tag = element("editor-store");

    if (!buffer) {
      element("editor-path").textContent = "Nothing open";
      element("editor-note").textContent =
        "Pick a file on the left, add one, or create one.";
      editor.hidden = true;
      element("editor-keys").hidden = true;
      element("assistant").hidden = true;
      tag.hidden = true;
      download.hidden = true;
      element("editor-actions").hidden = true;
      element("editor-meta").textContent = "";
      return;
    }

    element("editor-path").textContent = buffer.path;
    tag.hidden = false;
    tag.textContent =
      buffer.store === "inventory"
        ? "the inventory"
        : buffer.store === "artefacts"
          ? "artefact"
          : "versioned";
    tag.className = buffer.store === "artefacts" ? "tag warn" : "tag";
    element("editor-note").textContent = noteFor(buffer);

    const entry = buffer.entry;
    download.hidden = buffer.isNew || buffer.store === "inventory";
    if (!download.hidden) {
      download.href = "api/v1" + route(buffer.store, buffer.path);
    }

    editor.hidden = !buffer.editable;
    if (buffer.editable && editor.value !== buffer.text) {
      editor.value = buffer.text;
    }
    editor.readOnly = !admin();
    element("editor-keys").hidden = editor.hidden || editor.readOnly;
    element("assistant").hidden = buffer.store !== "inventory";

    const dirty = buffer.text !== buffer.saved;
    element("editor-actions").hidden = !admin();
    element("save").disabled = !dirty && !buffer.isNew;
    element("save").hidden = !buffer.editable;
    element("discard").hidden = !buffer.editable || buffer.isNew;
    element("check").hidden = buffer.store !== "inventory";
    element("propose").hidden = buffer.store !== "inventory";
    element("propose-cluster").hidden = buffer.store !== "inventory";
    element("delete").hidden = buffer.store === "inventory";
    element("delete").textContent = buffer.isNew ? "Close it" : "Delete";

    element("editor-meta").textContent = dirty
      ? "unsaved changes"
      : buffer.isNew
        ? "not stored yet"
        : buffer.store === "inventory"
          ? buffer.commit
            ? "at " + buffer.commit.slice(0, 12)
            : "never written"
          : entry && entry.size !== undefined
            ? humanSize(entry.size) +
              ", changed " +
              new Date(entry.modified).toLocaleString()
            : "";
  }

  function noteFor(buffer) {
    if (buffer.store === "inventory") {
      return (
        "The desired state. Saving parses it, checks the rules and asks " +
        "ansible-inventory about it before committing anything."
      );
    }
    if (buffer.store === "artefacts") {
      return (
        "Kept out of git, because a VM image in a repository stays in its " +
        "history forever. A run mounts it under the same root, so the path " +
        "the inventory writes resolves the same way. Changing it leaves no " +
        "trace in the history below."
      );
    }
    if (buffer.isNew && buffer.entry && buffer.entry.reference) {
      const reference = buffer.entry.reference;
      if (!buffer.editable) {
        return (
          reference.host +
          " names " +
          reference.value +
          ", which points above this folder. No run from here can reach it, " +
          "so the path has to change rather than the folder."
        );
      }
      return (
        reference.host +
        ": " +
        reference.variable +
        " names " +
        reference.value +
        ", and nothing here holds it. Write it now, or add it with Add files."
      );
    }
    if (!buffer.editable) {
      return (
        "Not text, so there is nothing to edit here. Download it or delete it."
      );
    }
    return (
      "Committed with the inventory, so git log says what changed in it and " +
      "a revert undoes it."
    );
  }

  // The assistant
  //
  // A switch, and off means nothing is asked. The remarks are advisory: a
  // variable of a site's own is a legitimate name this service has never read,
  // so none of them refuses a commit and none of them reaches the findings
  // list above. An operator who finds them noisy turns the switch off, and the
  // page then never calls the endpoint at all.
  //
  // Remembered per browser, like the theme and the automatic reading, under a
  // key carrying this node's suffix: two nodes reached through two ssh tunnels
  // are one origin to the browser, and one key would carry one node's answer
  // over the other's.

  const ASSISTANT_KEY = "seapath-assistant";

  function assistantOn() {
    const button = element("assistant");
    return button.getAttribute("aria-checked") === "true";
  }

  function rememberAssistant(on) {
    try {
      if (on) {
        localStorage.setItem(ASSISTANT_KEY, "on");
      } else {
        localStorage.removeItem(ASSISTANT_KEY);
      }
    } catch (error) {
      /* A browser refusing storage still has a working switch. */
    }
  }

  function assistantRemembered() {
    try {
      return localStorage.getItem(ASSISTANT_KEY) === "on";
    } catch (error) {
      return false;
    }
  }

  function showRemarks(assistance) {
    const list = element("editor-remarks");
    const note = element("assistant-note");
    list.replaceChildren();

    if (!assistance) {
      list.hidden = true;
      note.hidden = true;
      return;
    }

    (assistance.remarks || []).forEach((remark) => {
      const item = document.createElement("li");
      const name = document.createElement("b");
      name.textContent = remark.name;
      item.append(name);
      item.append(
        document.createTextNode(
          " in " + remark.where.join(", ") + ". " + remark.message
        )
      );
      list.append(item);
    });
    list.hidden = !assistance.remarks.length;

    // Whether the roles were read at all decides what the page may claim. A
    // node with no collection installed can say where a variable is written
    // and nothing about whether anything reads it, and reporting a clean file
    // there would be the assistant saying it checked when it did not.
    if (!assistance.roles_read) {
      note.textContent =
        "The collection is not installed on this node, so nothing can be " +
        "said about a variable no role reads. The placement of the ones " +
        "this service knows is still checked.";
    } else if (assistance.remarks.length) {
      note.textContent =
        "Nothing here refuses a commit. A variable of your own is a name the " +
        "collection has never heard of, and it looks the same as a misspelling.";
    } else {
      note.textContent =
        "Every variable in this file is read by something in the collection " +
        "this node runs.";
    }
    note.hidden = false;
  }

  // Asked for the inventory alone: the vocabulary describes an inventory, and
  // it has nothing to say about a quadlet or a syslog template.
  async function runAssistant() {
    const buffer = currentBuffer();
    if (!buffer || buffer.store !== "inventory" || !assistantOn()) {
      showRemarks(null);
      return;
    }
    try {
      showRemarks(
        await API.post("/inventory/raw/assist", { document: buffer.text })
      );
    } catch (failure) {
      // A file that does not parse is already reported by the page, and the
      // assistant has nothing to add to it.
      showRemarks(null);
    }
  }

  // While the file is being typed, and not on every keystroke. The reading is
  // a round trip carrying the whole document, and an operator holding a key
  // down would otherwise send one per character. Long enough to fire when a
  // line has been finished rather than while it is half written.
  const ASSISTANT_DELAY_MS = 800;
  let assistantTimer = null;

  function assistantSoon() {
    if (assistantTimer !== null) {
      window.clearTimeout(assistantTimer);
    }
    assistantTimer = window.setTimeout(() => {
      assistantTimer = null;
      runAssistant();
    }, ASSISTANT_DELAY_MS);
  }

  element("assistant").addEventListener("click", () => {
    const button = element("assistant");
    const next = !assistantOn();
    button.setAttribute("aria-checked", String(next));
    rememberAssistant(next);
    if (next) {
      loadVocabulary();
      runAssistant();
    } else {
      completion.close();
      showRemarks(null);
    }
  });

  element("assistant").setAttribute(
    "aria-checked",
    String(assistantRemembered())
  );

  function showFindings(findings) {
    const list = element("editor-findings");
    list.replaceChildren();
    (findings || []).forEach((finding) => {
      const item = document.createElement("li");
      item.textContent =
        finding.level.toUpperCase() +
        " " +
        finding.rule +
        (finding.host ? " on " + finding.host : "") +
        ": " +
        finding.message;
      list.append(item);
    });
    list.hidden = !findings || !findings.length;
  }

  element("editor").addEventListener("input", (event) => {
    const buffer = currentBuffer();
    if (!buffer) {
      return;
    }
    const wasDirty = buffer.text !== buffer.saved;
    buffer.text = event.target.value;
    element("save").disabled = false;
    element("editor-meta").textContent = "unsaved changes";
    // The list only changes when the file becomes dirty or stops being it, and
    // rebuilding it on every keystroke would be a redraw per character typed.
    if (wasDirty !== (buffer.text !== buffer.saved)) {
      render();
    }
    assistantSoon();
  });

  // The vocabulary, fetched once. 81 curated entries that say the same thing on
  // every machine, and behind them what the collection installed on this node
  // declares, which changes when a collection is installed and not while a file
  // is being typed. So a page load is the right granularity and a scope is
  // filtered from them rather than asked for. Fetched only when the switch is
  // on, like everything else the assistant does.
  let vocabulary = [];

  async function loadVocabulary() {
    if (vocabulary.length || !assistantOn()) {
      return;
    }
    try {
      const answer = await API.get("/inventory/vocabulary");
      vocabulary = answer.terms || [];
    } catch (failure) {
      // A page that cannot fetch it completes nothing and says nothing about
      // it: the file is still editable, which is what the operator came for.
      vocabulary = [];
    }
  }

  // Registered before `yamledit.js` attaches its own keydown, so that while
  // the list is open Tab takes the highlighted name instead of indenting.
  const completion = Complete.attach(
    element("editor"),
    () => vocabulary,
    () => {
      const buffer = currentBuffer();
      return (
        assistantOn() &&
        vocabulary.length > 0 &&
        buffer !== null &&
        buffer.store === "inventory" &&
        !element("editor").readOnly
      );
    }
  );

  // A file whose indentation carries meaning, edited in a text area: the keys
  // that shift a block and carry an indentation are in `yamledit.js`.
  YamlEdit.attach(element("editor"));

  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "s") {
      event.preventDefault();
      save();
    }
  });

  window.addEventListener("beforeunload", (event) => {
    const dirty = Array.from(state.buffers.values()).some(
      (buffer) => buffer.text !== buffer.saved
    );
    if (dirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  // Saving, which is a commit

  async function save() {
    const buffer = currentBuffer();
    if (!buffer || !buffer.editable || !admin()) {
      return;
    }
    showError("editor-error", "");
    showFindings([]);
    const button = element("save");
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      const committed =
        buffer.store === "inventory"
          ? await saveInventory(buffer)
          : await API.upload(route("files", buffer.path), buffer.text);
      buffer.saved = buffer.text;
      buffer.isNew = false;
      // The commit this save made. The folder read again below may already be at
      // somebody else's, whose change this text does not hold.
      buffer.commit = committed.commit || buffer.commit;
      await refresh();
      // The buffer's entry is stale once the file is written: its size and its
      // date are the ones from before the save.
      const entry = state.entries.find(
        (candidate) =>
          candidate.store === buffer.store && candidate.path === buffer.path
      );
      if (entry) {
        buffer.entry = entry;
      }
      renderEditor();
      showBannerCommit(committed, buffer.path);
    } catch (failure) {
      showError("editor-error", failure.message);
      showFindings((failure.detail && failure.detail.findings) || []);
      button.disabled = false;
    } finally {
      button.removeAttribute("aria-busy");
    }
  }

  function saveInventory(buffer) {
    // `If-Match` only once there is a commit to match: on a node whose
    // inventory has never been written there is no head, and an empty header
    // would read as one.
    return API.put(
      "/inventory/raw",
      { document: buffer.text },
      buffer.commit ? { "If-Match": buffer.commit } : undefined
    );
  }

  function showBannerCommit(committed, path) {
    const hash = committed && committed.commit ? committed.commit : null;
    showBanner([
      path +
        " is saved" +
        (hash ? " as " + hash.slice(0, 12) : "") +
        ". Nothing has been pushed to any machine: that is the Deployment page.",
    ]);
  }

  element("save").addEventListener("click", save);

  element("discard").addEventListener("click", async () => {
    const buffer = currentBuffer();
    if (!buffer) {
      return;
    }
    state.buffers.delete(state.current);
    state.current = null;
    await open(buffer.entry);
  });

  element("check").addEventListener("click", async () => {
    const buffer = currentBuffer();
    if (!buffer) {
      return;
    }
    showError("editor-error", "");
    try {
      const result = await API.post("/inventory/raw/check", {
        document: buffer.text,
      });
      showFindings(result.findings);
      runAssistant();
      if (!result.findings.length) {
        showBanner([
          "The file is valid, and Ansible parses it. Nothing was saved.",
        ]);
      }
    } catch (failure) {
      showError("editor-error", failure.message);
    }
  });

  // What this machine says it is, as a file to start from
  //
  // The seed of first boot, on demand. A machine whose discovery failed then,
  // one re-cabled since, and one whose file somebody emptied all want the same
  // starting point, and none of them wants a service that writes it for them:
  // the proposal lands in the editor, and saving it is the operator's act.

  async function propose() {
    const buffer = currentBuffer();
    if (!buffer || buffer.store !== "inventory") {
      return;
    }
    showError("editor-error", "");
    showFindings([]);
    try {
      const document = await fetch("api/v1/inventory/proposed", {
        credentials: "same-origin",
      }).then(async (response) => {
        if (!response.ok) {
          const payload = await response.json().catch(() => null);
          throw new Error(
            (payload && payload.error && payload.error.message) ||
              "This machine could not describe itself."
          );
        }
        return response.text();
      });
      offer(
        buffer,
        document,
        "This is the standalone inventory this machine describes for itself, " +
          "from what it can observe. Read it, change what it could not know, " +
          "and save it: nothing is committed until you do."
      );
    } catch (failure) {
      showError("editor-error", failure.message);
    }
  }

  // A proposed file put in the editor, where it is an unsaved change like any
  // other: Save commits it, Discard my changes brings back what was there.
  function offer(buffer, document, message) {
    buffer.text = document;
    element("editor").value = document;
    renderEditor();
    render();
    showBanner([message]);
  }

  element("propose").addEventListener("click", () => {
    const buffer = currentBuffer();
    if (!buffer) {
      return;
    }
    if (!buffer.text.trim()) {
      propose();
      return;
    }
    ask(
      "Replace what is in the editor with the inventory this machine " +
        "describes for itself? What is committed stays committed, and " +
        "Discard my changes brings it back.",
      "Replace it",
      propose
    );
  });

  // The cluster wizard ends on a file, and the file lands here. It is asked
  // about only when the editor holds changes of its own, which it would
  // replace: the wizard itself was the question otherwise.
  element("propose-cluster").addEventListener("click", () => {
    ClusterWizard.open();
  });

  ClusterWizard.attach({
    admin,
    load: (document, members) => {
      const land = async () => {
        if (state.current !== keyOf("inventory", INVENTORY)) {
          const entry = state.entries.find((item) => item.store === "inventory");
          if (entry) {
            await open(entry);
          }
        }
        const buffer = inventoryBuffer();
        if (!buffer) {
          return;
        }
        offer(
          buffer,
          document,
          "This is the cluster inventory of " +
            members.join(", ") +
            ", proposed from what they reported and from your answers. Save " +
            "it, replicate it from The other machines (with Force the first " +
            "time), then run seapath_setup_main from the Deployment page."
        );
      };
      const buffer = inventoryBuffer();
      if (buffer && buffer.text !== buffer.saved) {
        ask(
          "Replace the unsaved changes in the editor with the proposed cluster " +
            "inventory? What is committed stays committed.",
          "Replace them",
          land
        );
        return;
      }
      land();
    },
  });

  // Deleting, which is a commit too, and revertible from the history

  element("delete").addEventListener("click", () => {
    const buffer = currentBuffer();
    if (!buffer) {
      return;
    }
    if (buffer.isNew) {
      state.buffers.delete(state.current);
      state.current = null;
      renderEditor();
      render();
      return;
    }
    ask(
      buffer.store === "artefacts"
        ? "Delete " +
          buffer.path +
          "? Artefacts are outside the history, so this one does not come back."
        : "Delete " +
          buffer.path +
          "? It stays in the history, and a revert brings it back.",
      "Delete it",
      () => remove(buffer)
    );
  });

  async function remove(buffer) {
    try {
      await API.del(route(buffer.store, buffer.path));
      state.buffers.delete(keyOf(buffer.store, buffer.path));
      state.current = null;
      await refresh();
      renderEditor();
      showBanner([buffer.path + " is removed from the folder."]);
    } catch (failure) {
      showError("editor-error", failure.message);
    }
  }

  // Adding files
  //
  // One control for every file, including the inventory: a file named
  // `inventory.yaml` is the desired state and goes through the validated
  // path, a file over the size limit is an artefact, everything else is
  // committed beside the inventory.

  element("new-file").addEventListener("click", () => {
    element("new-file-row").hidden = false;
    element("new-file-path").focus();
  });

  element("new-file-cancel").addEventListener("click", () => {
    element("new-file-row").hidden = true;
    element("new-file-path").value = "";
  });

  element("new-file-path").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      element("new-file-go").click();
    }
  });

  element("new-file-go").addEventListener("click", async () => {
    const path = normalise(element("new-file-path").value);
    showError("folder-error", "");
    if (!path) {
      return;
    }
    element("new-file-row").hidden = true;
    element("new-file-path").value = "";
    const existing = state.entries.find((entry) => entry.path === path);
    if (existing) {
      await open(existing);
      return;
    }
    await open({ store: "files", path, editable: true, isNew: true });
  });

  element("add-file").addEventListener("click", () =>
    element("file-input").click()
  );

  element("file-input").addEventListener("change", (event) => {
    const missing = state.entries.filter((entry) => entry.store === "missing");
    state.pending = Array.from(event.target.files).map((file) => {
      const own = file.webkitRelativePath || file.name;
      // A file whose name is the one the inventory is waiting for lands where
      // the inventory says it is, rather than at the root to be moved after.
      const wanted = missing.find(
        (entry) => entry.path.split("/").pop() === file.name
      );
      return {
        file,
        path: wanted ? wanted.path : own,
        store: file.size > state.maxFileBytes ? "artefacts" : "files",
      };
    });
    event.target.value = "";
    renderPending();
  });

  function renderPending() {
    const list = element("pending");
    list.replaceChildren();
    state.pending.forEach((item, index) => {
      const row = document.createElement("li");

      const input = document.createElement("input");
      input.value = item.path;
      input.spellcheck = false;
      input.addEventListener("input", (event) => {
        state.pending[index].path = event.target.value;
        renderPendingTag(tag, state.pending[index]);
      });
      row.append(input);

      const tag = document.createElement("span");
      renderPendingTag(tag, item);
      row.append(tag);

      const size = document.createElement("span");
      size.className = "tree-note";
      size.textContent = humanSize(item.file.size);
      row.append(size);

      list.append(row);
    });
    list.hidden = !state.pending.length;
    element("pending-actions").hidden = !state.pending.length;
  }

  function renderPendingTag(tag, item) {
    const inventory = normalise(item.path) === INVENTORY;
    tag.className = item.store === "artefacts" && !inventory ? "tag warn" : "tag";
    tag.textContent = inventory
      ? "the inventory"
      : item.store === "artefacts"
        ? "artefact"
        : "versioned";
  }

  element("upload-cancel").addEventListener("click", () => {
    state.pending = [];
    renderPending();
    showError("folder-error", "");
  });

  element("upload").addEventListener("click", async () => {
    const button = element("upload");
    const label = button.textContent;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    showError("folder-error", "");
    const stored = [];
    try {
      for (const item of state.pending) {
        const path = normalise(item.path);
        if (!path) {
          throw new Error(item.file.name + " needs a name in the folder.");
        }
        button.textContent =
          "Storing " + path + " (" + humanSize(item.file.size) + ")...";
        if (path === INVENTORY) {
          // The desired state arriving as a file: parsed, checked against the
          // rules and against Ansible, committed whole, and one revert away
          // from the version it replaces.
          await API.post("/inventory/import", {
            document: await item.file.text(),
          });
        } else {
          await API.upload(route(item.store, path), item.file);
        }
        stored.push(path);
        // A buffer of a file that just changed underneath is a stale buffer.
        state.buffers.delete(keyOf(item.store, path));
        state.buffers.delete(keyOf("inventory", INVENTORY));
      }
      state.pending = [];
    } catch (failure) {
      // Each file is its own commit, so the ones already stored stay. The
      // message names the one that stopped it.
      showError("folder-error", failure.message);
      state.pending = state.pending.filter(
        (item) => !stored.includes(normalise(item.path))
      );
    } finally {
      button.textContent = label;
      button.disabled = false;
      button.removeAttribute("aria-busy");
      renderPending();
      await refresh();
      if (state.current !== null && !state.buffers.has(state.current)) {
        state.current = null;
      }
      renderEditor();
      // After the refresh, which has a banner of its own: what just happened
      // is what the operator is waiting to read, and the files that landed are
      // worth naming even when one of them stopped the rest.
      if (stored.length) {
        showBanner([
          stored.join(", ") +
            (stored.length > 1 ? " are stored. " : " is stored. ") +
            "Nothing has been pushed to any machine: that is the Deployment page.",
        ]);
      }
    }
  });

  // The history

  async function loadHistory(pending) {
    const history = await (pending || API.get("/inventory/history?limit=20"));
    // What the shut line says. The last commit is the answer to "did my save
    // land", which is why the history is looked at at all.
    const last = history[0];
    element("history-state").textContent = last
      ? new Date(last.timestamp).toLocaleString() +
        ", " +
        last.author +
        ": " +
        last.message
      : "no commit yet";
    const body = document.querySelector("#history-table tbody");
    body.replaceChildren();
    history.forEach((commit) => {
      const row = document.createElement("tr");
      [
        new Date(commit.timestamp).toLocaleString(),
        commit.author,
        commit.message,
      ].forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      });
      const actions = document.createElement("td");
      if (admin()) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = "revert";
        button.addEventListener("click", () => revert(commit));
        actions.append(button);
      }
      row.append(actions);
      body.append(row);
    });
  }

  async function revert(commit) {
    try {
      await API.post("/inventory/revert/" + commit.hash);
      // A revert is a commit. The machines stay as they are until a run
      // happens, and every open buffer is now behind the folder.
      state.buffers.clear();
      const current = state.current;
      state.current = null;
      await refresh();
      if (current) {
        const entry = state.entries.find(
          (candidate) => keyOf(candidate.store, candidate.path) === current
        );
        if (entry) {
          await open(entry);
        }
      }
      renderEditor();
      showBanner([
        "Reverted " +
          commit.message +
          ". The machines are unchanged until you apply.",
      ]);
    } catch (failure) {
      showError("editor-error", failure.message);
    }
  }

  // The other machines of the inventory

  // What one machine's copy is, in the words an operator can act on. The
  // states a survey answers and the states a push answers are the same list,
  // because the page shows both in the same column.
  const REPLICA_STATES = {
    up_to_date: { label: "up to date", tone: "state-success" },
    updated: { label: "updated", tone: "state-success" },
    behind: { label: "behind this node", tone: "state-interrupted" },
    diverged: {
      label: "carries commits this node does not have",
      tone: "state-failed",
    },
    refused: { label: "refused", tone: "state-failed" },
    not_served: { label: "took it without serving it", tone: "state-failed" },
    unreachable: { label: "not reachable", tone: "state-failed" },
  };

  // The state of the machines in one line: all of them at this commit, or the
  // ones that are not, named. An operator opens the window when this says
  // something other than the first.
  function summariseReplicas(replicas) {
    const behind = replicas.filter((replica) => replica.status !== "up_to_date"
      && replica.status !== "updated");
    if (!behind.length) {
      return {
        text: replicas.length + " machines, all at this commit",
        ok: true,
      };
    }
    return {
      text: behind
        .map(
          (replica) =>
            replica.host +
            " " +
            (REPLICA_STATES[replica.status] || { label: replica.status }).label
        )
        .join(", "),
      ok: false,
    };
  }

  function renderReplicas(payload) {
    const opener = element("replicas-open");
    const replicas = payload.replicas || [];
    // A standalone node has nowhere to replicate to, so the line is not there
    // to be explained away.
    opener.hidden = replicas.length === 0;
    if (opener.hidden) {
      return;
    }

    const summary = summariseReplicas(replicas);
    element("replicas-state").textContent = summary.text;
    element("replicas-state").className =
      "reach-state " + (summary.ok ? "ok" : "warn");

    const body = document.querySelector("#replicas-table tbody");
    body.replaceChildren();
    replicas.forEach((replica) => {
      const row = document.createElement("tr");
      const state = REPLICA_STATES[replica.status] || {
        label: replica.status,
        tone: "",
      };
      [replica.host, replica.address, shortCommit(replica.commit)].forEach(
        (value) => {
          const cell = document.createElement("td");
          cell.textContent = value;
          row.append(cell);
        }
      );
      const last = document.createElement("td");
      const label = document.createElement("span");
      label.className = state.tone;
      label.textContent = state.label;
      last.append(label);
      if (replica.detail) {
        const detail = document.createElement("div");
        detail.className = "help";
        detail.textContent = replica.detail;
        last.append(detail);
      }
      row.append(last);
      body.append(row);
    });

    const button = element("replicate");
    button.disabled = !admin();
    element("replicate-force").disabled = !admin();
    button.textContent =
      "Replicate to " + replicas.map((replica) => replica.host).join(", ");
    element("replicas-meta").textContent = payload.commit
      ? "This node holds " + shortCommit(payload.commit)
      : "";
  }

  function shortCommit(commit) {
    return commit ? commit.slice(0, 12) : "no commit";
  }

  async function loadReplicas(pending) {
    try {
      renderReplicas(await (pending || API.get("/inventory/replicas")));
    } catch (failure) {
      showError("replicas-error", failure.message);
    }
  }

  ["replicas", "history"].forEach((name) => {
    element(name + "-open").addEventListener("click", () => {
      element(name + "-modal").hidden = false;
    });
    element(name + "-close").addEventListener("click", () => {
      element(name + "-modal").hidden = true;
    });
  });

  // Ticking it says out loud what it does. The page never sets it back on its
  // own, and a refused push leaves it as the operator left it: recovering from
  // a divergence is a decision someone makes once.
  element("replicate-force").addEventListener("change", (event) => {
    element("replicate-force-note").hidden = !event.target.checked;
  });

  element("replicate").addEventListener("click", async () => {
    const button = element("replicate");
    const force = element("replicate-force").checked;
    button.disabled = true;
    showError("replicas-error", "");
    try {
      const payload = await API.post("/inventory/replicate", { force });
      renderReplicas(payload);
      const missed = (payload.replicas || []).filter(
        (replica) =>
          replica.status !== "updated" && replica.status !== "up_to_date"
      );
      showBanner(
        missed.length === 0
          ? ["Every machine of the inventory holds " + shortCommit(payload.commit) + "."]
          : missed.map((replica) => replica.host + ": " + (replica.detail || replica.status))
      );
    } catch (failure) {
      showError("replicas-error", failure.message);
    } finally {
      button.disabled = !admin();
    }
  });

  const KEPT = "inventory";

  // The folder and the history, in the order the page draws them. `answers` is a
  // promise per reading, which is how the same code draws a reading in flight and
  // one this browser kept: a kept answer is handed over already resolved.
  async function draw(answers) {
    await loadFolder(answers.folder);
    await loadHistory(answers.history);
    render();
  }

  // Everything this page needs, asked for at once, with one of them deliberately
  // left out of the wait.
  //
  // The replicas panel asks every other machine of the inventory whether it
  // holds this commit, which is an ssh to each of them: on a three node cluster
  // with one node down it is the slowest thing this service does, and it stood
  // in front of the folder, the editor and the history. It fills in when the
  // peers answer, and says so in its own line until then.
  async function refresh() {
    const pending = {
      folder: [
        API.started("/inventory"),
        API.started("/inventory/folder"),
        API.started("/inventory/references"),
      ],
      history: API.started("/inventory/history?limit=20"),
      replicas: API.started("/inventory/replicas"),
    };
    const replicas = loadReplicas(pending.replicas);
    const answers = { folder: [] };
    await draw({
      folder: pending.folder.map((request, at) =>
        request.then((payload) => {
          answers.folder[at] = payload;
          return payload;
        })
      ),
      history: pending.history.then((payload) => {
        answers.history = payload;
        return payload;
      }),
    });
    element("reading").hidden = true;
    // The folder and the history, which is what the tree, the references and the
    // history line are drawn from. The replicas panel is left out: it is the
    // answer of the other machines, and a kept one would claim they hold a commit
    // nobody asked them about. The editor is left out for a stronger reason: it
    // holds text an operator is about to commit.
    Kept.keep(KEPT, answers);
    Kept.release();
    // Awaited after the page is drawn, so a peer that never answers costs the
    // panel its line and nothing else.
    replicas.then(() => {}, () => {});
  }

  // The folder as this browser last read it, drawn before anything is asked.
  // What writes is held until the reading lands: the commit this page saves
  // against is the one the reading carries, and a save made against the kept one
  // is refused by the service rather than allowed to overwrite a change nobody
  // saw. Opening a file is left alive, because that is a read and the text of it
  // is always fetched.
  async function paintKept() {
    const kept = Kept.held(KEPT);
    if (!kept || !kept.payload.folder) {
      return;
    }
    try {
      await draw({
        folder: kept.payload.folder.map((payload) => Promise.resolve(payload)),
        history: Promise.resolve(kept.payload.history),
      });
    } catch (failure) {
      Kept.forget(KEPT);
      return;
    }
    Kept.rereading(["reading"], Date.now() - kept.at);
    Kept.hold(["add-file", "new-file", "save", "commit"]);
  }

  // The PTP wizard writes the inventory as a commit of its own, so it has to
  // know when the editor holds changes that commit would land under, and the
  // editor has to drop its copy of the file once it lands.
  function inventoryBuffer() {
    return state.buffers.get(keyOf("inventory", INVENTORY)) || null;
  }

  PtpWizard.attach({
    admin,
    dirty: () => {
      const buffer = inventoryBuffer();
      return buffer !== null && buffer.text !== buffer.saved;
    },
    committed: async (committed) => {
      const key = keyOf("inventory", INVENTORY);
      const wasOpen = state.current === key;
      state.buffers.delete(key);
      await refresh();
      if (wasOpen) {
        state.current = null;
        const entry = state.entries.find((item) => item.store === "inventory");
        if (entry) {
          await open(entry);
        }
      }
      showBannerCommit(committed, INVENTORY);
      PtpWizard.refresh().catch(() => {});
    },
  });

  async function start() {
    state.me = Chrome.current();
    PtpWizard.refresh().catch(() => {
      element("ptp-state").textContent = "";
    });
    if (!admin()) {
      ["add-file", "new-file"].forEach((id) => {
        element(id).disabled = true;
      });
    }
    // The file this page opens by itself, asked for now so the editor is not a
    // round trip behind the folder.
    const reading = readInventory().catch(() => null);
    await paintKept();
    await refresh();
    // Alongside the folder rather than before it: the vocabulary is what the
    // completion needs, and nothing on the page waits for it.
    loadVocabulary();
    // The file the operator came here for. Opening it saves a click on every
    // visit, and it is the one file on this page that is always there.
    const inventory = state.entries.find((entry) => entry.store === "inventory");
    if (inventory) {
      await open(inventory, await reading);
    }
  }

  start();
})();
