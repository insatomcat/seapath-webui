// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The deployment page: what turns a desired state into a configured machine.
//
// One playbook is the page: `seapath_setup_main`, the commissioning path and
// the one the CI runs. The rest of the catalogue is a picker, because thirteen
// stacked rows put the entry an operator came for below the fold, and the
// entry they came for is never the first one. The two credentials that let
// this node reach the others are a state line at the bottom, and a window
// when one of them has to change.
//
// Nothing here edits the desired state, and nothing here changes a machine
// except through Ansible.

(function () {
  const state = {
    me: null,
    node: null,
    inventory: null,
    thisHost: null,
    siteKey: null,
    collection: null,
    update: null,
    // What the registry answered, once somebody asked. Never asked on page
    // load: the answer costs an HTTPS request off the machine, and a node in a
    // substation has no route to make one.
    latest: null,
    hostKeys: [],
    catalogue: [],
    // The groups and hosts a run may be narrowed to, as the inventory
    // declares them. Read once with the rest of the page, because the card
    // states the scope and cannot wait for a fetch of its own.
    scopes: null,
    // What the operator narrowed each entry to, this visit. Held per entry
    // and never persisted: a narrowing is a decision about the run being
    // launched now, and the next visit starts from the playbook's own scope.
    selection: {},
  };

  const MAIN = "seapath_setup_main";

  function element(id) {
    return document.getElementById(id);
  }

  function showBanner(messages) {
    const banner = element("banner");
    if (!messages.length) {
      banner.hidden = true;
      return;
    }
    banner.replaceChildren();
    messages.forEach((message) => {
      const line = document.createElement("div");
      line.textContent = message;
      banner.append(line);
    });
    banner.hidden = false;
  }

  // Reaching the other machines. Two acts, both explicit, both reversible:
  // holding the site key, and accepting the host keys of the machines this
  // node is about to drive.
  async function loadSiteKey(pending) {
    const key = await (pending || API.get("/trust/site-key"));
    state.siteKey = key;
    const summary = element("site-key-summary");
    summary.replaceChildren();
    const pairs = key.installed
      ? [["Type", key.key_type], ["Fingerprint", key.fingerprint]]
      : [["Status", "No site key. This node reaches only itself."]];
    pairs.forEach(([label, value]) => {
      const term = document.createElement("dt");
      term.textContent = label;
      const definition = document.createElement("dd");
      definition.textContent = value;
      summary.append(term, definition);
    });
    element("site-key-remove").hidden = !key.installed;
    renderReach();
    return key;
  }

  // The collection every run executes. Two states: the one the image ships,
  // and one installed on this node, which wins.
  async function loadCollection(pending) {
    const collection = await (pending || API.get("/collection"));
    state.collection = collection;
    const summary = element("collection-summary-list");
    summary.replaceChildren();
    const pairs = [
      ["Running", collection.source === "site"
        ? "A collection installed on this node"
        : "The collection this image ships"],
      ["Fingerprint", collection.version || "No collection at all"],
      ["In the image", collection.image_version],
    ];
    pairs.forEach(([label, value]) => {
      const term = document.createElement("dt");
      term.textContent = label;
      const definition = document.createElement("dd");
      definition.textContent = value;
      summary.append(term, definition);
    });
    // A viewer reads which collection is running and is offered no way to
    // replace it, the way the apply buttons are only an administrator's.
    const admin = Chrome.isAdmin(state.me);
    element("collection-field").hidden = !admin;
    element("collection-go").hidden = !admin;
    element("collection-remove").hidden = !collection.site_installed || !admin;
    renderCollectionState();
    return collection;
  }

  // This service, next to the collection: the two halves of "which code is
  // this node running", and the two things an update means here.
  async function loadUpdate(pending) {
    const update = await (pending || API.get("/node/update"));
    state.update = update;
    const summary = element("update-summary");
    summary.replaceChildren();
    const pairs = [
      ["Answering now", update.running],
      ["The inventory asks for", update.wanted || update.image || "nothing"],
    ];
    pairs.forEach(([label, value]) => {
      const term = document.createElement("dt");
      term.textContent = label;
      const definition = document.createElement("dd");
      definition.textContent = value;
      summary.append(term, definition);
    });
    const note = element("update-note");
    if (update.behind) {
      note.textContent =
        "The inventory names " + update.wanted + ", below the " +
        update.running + " answering here: an apply would take this " +
        "service back to it.";
      note.className = "help warn";
    } else if (update.pending) {
      note.textContent =
        "An apply would replace this service with " + update.wanted + ".";
      note.className = "help warn";
    } else if (update.unit_outdated) {
      note.textContent =
        (update.reason ? update.reason + " " : "") +
        "The run that installs a version is played by the one before it, and " +
        "the settings this service starts with changed in between. Apply once " +
        "more to bring them to " + update.running + ".";
      note.className = "help warn";
    } else {
      note.textContent =
        update.reason ||
        "This service is the version the inventory names for this machine.";
      note.className = "help";
    }
    renderUpdateAction();
    renderCollectionState();
    return update;
  }

  // Which versions exist, which is the registry's answer and not this node's.
  // Asked on a click, because it leaves the machine.
  async function loadLatest() {
    const button = element("update-check");
    const error = element("update-error");
    error.hidden = true;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      state.latest = await API.get("/node/update/latest");
    } catch (failure) {
      state.latest = null;
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    }
    renderLatest();
  }

  function renderLatest() {
    renderLatestLine();
    renderUpdateAction();
  }

  function renderLatestLine() {
    const line = element("update-latest");
    const latest = state.latest;
    if (!latest) {
      line.hidden = true;
      return;
    }
    line.hidden = false;
    if (latest.reason) {
      // A registry with no route to it, an image pinned by digest, a
      // repository holding no version: three different situations, and the
      // sentence says which one this is.
      line.textContent = latest.reason;
      line.className = "help warn";
      return;
    }
    if (!latest.newer) {
      line.textContent =
        "The newest version " + latest.repository + " holds is " +
        latest.latest + ", which is what the inventory already names.";
      line.className = "help";
      return;
    }
    line.textContent =
      latest.repository + " holds " + latest.latest + ", above the " +
      latest.pinned + " the inventory names for " +
      latest.machines.join(", ") + ".";
    line.className = "help warn";
  }

  // One button under the summary, and which of the two gaps is open decides
  // what it does. A registry holding a version above the pinned one is a
  // commit and then a run. An inventory naming a version other than the one
  // answering is the run alone: the desired state is already written, and what
  // is missing is the convergence that reaches it. An operator lands in that
  // second state by pinning and then cancelling the confirmation, and after
  // any apply that did not reach this machine. Saying an apply is due and
  // offering nothing to do it with leaves them to hunt for the playbook card.
  function renderUpdateAction() {
    const go = element("update-go");
    // Writing the desired state and applying it are both an administrator's
    // act, like every other one on this page.
    const admin = Chrome.isAdmin(state.me);
    if (pinnable()) {
      go.hidden = !admin;
      go.textContent = "Pin " + state.latest.latest + " and apply";
      return;
    }
    if (state.update && state.update.behind) {
      go.hidden = !admin;
      go.textContent = "Pin " + state.update.running + " and apply";
      return;
    }
    if (state.update && state.update.pending) {
      go.hidden = !admin;
      go.textContent = "Apply " + state.update.wanted;
      return;
    }
    if (state.update && state.update.unit_outdated) {
      go.hidden = !admin;
      go.textContent = "Apply again";
      return;
    }
    go.hidden = true;
  }

  // Whether the registry answered with something the inventory does not name
  // yet, which is the only case where the button writes before it runs.
  function pinnable() {
    const latest = state.latest;
    return Boolean(latest && !latest.reason && latest.newer);
  }

  // Two acts behind one button, and they stay two acts. The commit happens
  // first and stands on its own: an operator who cancels the confirmation has
  // changed the desired state and changed no machine, which is the state this
  // whole service is built to make ordinary. The apply that follows is the
  // catalogue entry, with the confirmation every other convergence gets.
  async function pinAndApply(version) {
    const go = element("update-go");
    const error = element("update-error");
    error.hidden = true;
    go.disabled = true;
    go.setAttribute("aria-busy", "true");
    let pinned = null;
    try {
      pinned = await API.post("/node/update", { version });
      // What the inventory names has just changed, so the summary above is
      // read again. The registry is not asked a second time: its answer has
      // not changed, and it is the only thing on this page that leaves the
      // machine.
      if (state.latest && !state.latest.reason) {
        state.latest.pinned = pinned.version;
        state.latest.newer = false;
      }
      await loadUpdate();
      renderLatest();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      go.removeAttribute("aria-busy");
      go.disabled = false;
    }
    if (!pinned) {
      return;
    }
    applyService(pinned.playbook, "The inventory now names " + pinned.image + ".");
  }

  // The run that replaces this service, which is the catalogue entry the cards
  // below launch, with the confirmation they all get. `lead` names the click
  // being answered: a node that cannot run the playbook has to be told so in
  // the terms of what was just asked of it, and after a pin the commit is real
  // whether the run happens or not.
  function applyService(playbook, lead) {
    const item = state.catalogue.find((row) => row.entry.id === playbook);
    if (item && item.available) {
      confirmRun(item, false);
      return;
    }
    const error = element("update-error");
    error.textContent =
      lead + " Applying it is " +
      (item
        ? item.entry.title + ", which is not available here: " +
          item.unmet.join(" ")
        : "a playbook this collection does not ship.");
    error.hidden = false;
  }

  element("update-check").addEventListener("click", loadLatest);
  element("update-go").addEventListener("click", () => {
    element("update-error").hidden = true;
    if (pinnable()) {
      pinAndApply(state.latest.latest);
      return;
    }
    if (state.update.behind) {
      // Applying the inventory as it stands would go back, so the version
      // that answers is written first, the way a newer one would be.
      pinAndApply(state.update.running);
      return;
    }
    applyService(
      state.update.playbook,
      state.update.pending
        ? "The inventory names " + state.update.wanted + " for this machine."
        : "This service starts with the settings of an earlier version."
    );
  });

  // The shut summary line carries both halves, so which code this node runs is
  // answerable without opening the panel.
  function renderCollectionState() {
    const collection = state.collection;
    if (!collection) {
      return;
    }
    const where = collection.source === "site" ? "installed here" : "from the image";
    const update = state.update || {};
    let service = "";
    if (update.pending) {
      service =
        ", service " + update.running + " and the inventory asks for " +
        update.wanted;
    } else if (update.unit_outdated) {
      service = ", service " + update.running + " to apply once more";
    }
    element("collection-state").textContent =
      "playbooks " + (collection.version || "none") + " " + where + service;
    element("collection-state").className =
      "reach-state " + (service ? "warn" : "ok");
  }

  // One list, whose rows change state. Scanning merges what it found into
  // what is already accepted, so an operator checking three fingerprints in
  // one sitting never sees the list replaced under the cursor.
  async function loadHostKeys(pending) {
    state.hostKeys = await (pending || API.get("/trust/host-keys"));
    renderHostKeys();
  }

  function keyOf(row) {
    return row.address + " " + row.key;
  }

  function mergeHostKeys(found) {
    const byKey = new Map(state.hostKeys.map((row) => [keyOf(row), row]));
    found.forEach((row) => {
      const existing = byKey.get(keyOf(row));
      if (existing) {
        existing.accepted = row.accepted;
      } else {
        byKey.set(keyOf(row), row);
      }
    });
    state.hostKeys = [...byKey.values()].sort((a, b) =>
      a.address.localeCompare(b.address)
    );
  }

  function renderHostKeys() {
    const body = document.querySelector("#host-keys-table tbody");
    body.replaceChildren();
    state.hostKeys.forEach((row) => {
      const line = document.createElement("tr");
      [row.address, row.key_type, row.fingerprint].forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = value;
        line.append(cell);
      });

      const status = document.createElement("td");
      status.textContent = row.accepted ? "accepted" : "seen, not accepted";
      line.append(status);

      const actions = document.createElement("td");
      if (Chrome.isAdmin(state.me)) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = row.accepted ? "forget" : "accept";
        button.addEventListener("click", async () => {
          button.disabled = true;
          button.setAttribute("aria-busy", "true");
          try {
            await (row.accepted ? forgetHostKey(row) : acceptHostKeys([row]));
          } finally {
            button.disabled = false;
            button.removeAttribute("aria-busy");
          }
        });
        actions.append(button);
      }
      line.append(actions);
      body.append(line);
    });

    const pending = state.hostKeys.filter((row) => !row.accepted);
    const all = element("host-keys-accept-all");
    all.hidden = pending.length < 2 || !Chrome.isAdmin(state.me);
    all.textContent = "Accept all " + pending.length + " remaining";
    renderReach();
  }

  // The machines a run has to reach, which is every machine of the inventory
  // but this one: the node drives the run and needs no host key of its own.
  function peers() {
    const hosts = state.inventory ? state.inventory.hosts : {};
    return Object.entries(hosts)
      .filter(([name]) => name !== state.thisHost)
      .map(([, node]) => node.ansible_host)
      .filter(Boolean);
  }

  // The guests an Ansible run can reach, which is a different list and a
  // different question. A convergence never connects to a guest, so an
  // unaccepted guest key holds nothing back and is kept out of the state line
  // below. The one run that does reach inside one, measuring the latency, dies
  // on `Host key verification failed` without it: every run this service
  // launches checks host keys against this node's own known_hosts, and until
  // now nothing here could put a guest's key in it.
  //
  // `ansible_host` is a modelled field of a guest since the VM page writes a
  // guest's network, so the parser no longer leaves it in `extra`. Reading it
  // there left every guest out of the scan.
  function guestPeers() {
    const guests = state.inventory ? state.inventory.guests : {};
    return Object.values(guests || {})
      .map((guest) => guest.ansible_host)
      .filter(Boolean);
  }

  // The one line the panel is worth once it holds. Same two facts the
  // `peer_reachable` precondition is computed from, said as a state rather
  // than as a form: a key would be offered, and the host keys are known.
  function reachState() {
    const accepted = new Set(
      state.hostKeys.filter((row) => row.accepted).map((row) => row.address)
    );
    const seen = state.hostKeys.filter((row) => !row.accepted).length;
    const unknown = peers().filter((address) => !accepted.has(address));

    if (state.siteKey && !state.siteKey.installed && peers().length) {
      return { ok: false, text: "no site key, this node reaches only itself" };
    }
    if (unknown.length) {
      return {
        ok: false,
        text:
          unknown.length +
          (unknown.length === 1 ? " machine has" : " machines have") +
          " no accepted host key",
      };
    }
    const held = peers().length
      ? "site key held, " + accepted.size + " accepted"
      : "this node only, nothing else to reach";
    return {
      ok: true,
      text: seen ? held + ", " + seen + " seen and not accepted" : held,
    };
  }

  function renderReach() {
    const reach = reachState();
    const line = element("reach-state");
    line.textContent = reach.text;
    line.className = "reach-state " + (reach.ok ? "ok" : "warn");
  }

  async function acceptHostKeys(rows) {
    const error = element("host-keys-error");
    error.hidden = true;
    try {
      const accepted = await API.post("/trust/host-keys", { keys: rows });
      const acceptedKeys = new Set(accepted.map(keyOf));
      // The rows change state in place. Replacing the list here would drop the
      // fingerprints of everything scanned but not yet accepted.
      state.hostKeys.forEach((row) => {
        if (acceptedKeys.has(keyOf(row))) {
          row.accepted = true;
        }
      });
      renderHostKeys();
      await loadPlaybooks();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  }

  // Trust taken back, or not: a key still accepted after a click on `forget`
  // is one an operator would believe gone.
  async function forgetHostKey(row) {
    const error = element("host-keys-error");
    error.hidden = true;
    try {
      await API.del("/trust/host-keys/" + encodeURIComponent(row.address));
      state.hostKeys.forEach((other) => {
        if (other.address === row.address) {
          other.accepted = false;
        }
      });
      renderHostKeys();
      await loadPlaybooks();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  }

  // Neither window ever opens itself. A node that cannot reach its peers says
  // so on the state line, in the warning colour, and an operator arriving to
  // read the catalogue is not made to dismiss a form first.
  function openPanel(name) {
    element(name + "-modal").hidden = false;
  }

  function closePanel(name) {
    element(name + "-modal").hidden = true;
  }

  ["reach", "collection"].forEach((name) => {
    element(name + "-open").addEventListener("click", () => openPanel(name));
    element(name + "-close").addEventListener("click", () => closePanel(name));
  });

  element("site-key-file").addEventListener("change", (event) => {
    element("site-key-go").disabled = !event.target.files.length;
    element("site-key-error").hidden = true;
  });

  element("site-key-go").addEventListener("click", async () => {
    const error = element("site-key-error");
    error.hidden = true;
    const file = element("site-key-file").files[0];
    if (!file) {
      return;
    }
    try {
      await API.put("/trust/site-key", { material: await file.text() });
      element("site-key-file").value = "";
      element("site-key-go").disabled = true;
      await loadSiteKey();
      await loadPlaybooks();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  });

  element("site-key-remove").addEventListener("click", async () => {
    const error = element("site-key-error");
    error.hidden = true;
    try {
      await API.del("/trust/site-key");
      await loadSiteKey();
      await loadPlaybooks();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  });

  element("collection-file").addEventListener("change", (event) => {
    element("collection-go").disabled = !event.target.files.length;
    element("collection-error").hidden = true;
  });

  element("collection-go").addEventListener("click", async () => {
    const error = element("collection-error");
    const go = element("collection-go");
    error.hidden = true;
    const file = element("collection-file").files[0];
    if (!file) {
      return;
    }
    go.disabled = true;
    go.setAttribute("aria-busy", "true");
    try {
      // Streamed as the body: unpacking it is a second or two, and the
      // catalogue is read again afterwards because the list of playbooks this
      // page offers is the collection that just landed.
      await API.upload("/collection", file);
      element("collection-file").value = "";
      await loadCollection();
      await loadPlaybooks();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      go.removeAttribute("aria-busy");
      go.disabled = !element("collection-file").files.length;
    }
  });

  element("collection-remove").addEventListener("click", async () => {
    const error = element("collection-error");
    error.hidden = true;
    try {
      await API.del("/collection");
      await loadCollection();
      await loadPlaybooks();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  });

  element("host-keys-scan").addEventListener("click", async () => {
    const error = element("host-keys-error");
    error.hidden = true;
    try {
      mergeHostKeys(
        await API.post("/trust/host-keys/scan", {
          addresses: peers().concat(guestPeers()),
        })
      );
      renderHostKeys();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  });

  element("host-keys-accept-all").addEventListener("click", () =>
    acceptHostKeys(state.hostKeys.filter((row) => !row.accepted))
  );

  // Applying
  //
  // An entry renders the same whether it is the commissioning path at the top
  // of the page or the one picked from the list: same title, same playbook
  // name, same scope, same sentence about what it disturbs. A run launched
  // from the second place is not a smaller act than one launched from the
  // first.
  function renderEntry(item, container) {
    const entry = item.entry;
    // What this card is about is the run as it would be launched now, with the
    // machines currently chosen. An entry the service reports as blocked
    // because a peer is unreachable is launchable once the run is narrowed to
    // the machines that answer, and the card has to draw that state rather
    // than the one before the choice.
    const selection = selectionOf(entry);
    const usable = availableWith(item, selection);
    container.replaceChildren();
    container.className = "playbook" + (usable ? "" : " unavailable");

    const title = document.createElement("div");
    title.className = "playbook-title";
    title.textContent = entry.title;
    if (entry.reboots !== "no") {
      const tag = document.createElement("span");
      tag.className = "tag warn";
      tag.textContent = entry.reboots === "gated" ? "reboots (optional)" : "reboots";
      title.append(" ", tag);
    }
    // An entry read off the collection rather than written by a human. The
    // sentence below it says what was counted; this says who counted it.
    if (!entry.reviewed) {
      const tag = document.createElement("span");
      tag.className = "tag warn";
      tag.textContent = "not reviewed";
      title.append(" ", tag);
    }

    // The name everything outside this page uses: docs/playbooks.md, the
    // upstream repository, the run list and the artefacts of a run all say
    // `seapath_setup_seapath_alloc`, and the row above says "Apply the
    // dynamic CPU pinning". An operator looking for the playbook they were
    // told to run has to be able to find it here.
    const name = document.createElement("div");
    name.className = "playbook-id";
    name.textContent = entry.id;

    // Which machines the run reaches. The groups are named exactly as
    // docs/playbooks.md and the upstream playbook name them, intersections
    // included. Without this line the only statement of scope on the page is
    // the title, and a title has room for "every machine" but not for "the
    // hypervisors that are also cluster members".
    //
    // The guest group is dropped from the list rather than listed and then
    // taken back: this line says what the run plays, and a run launched from
    // here does not play the guests. Where it came from is the sentence
    // below, which is the whole of the explanation and reads as one.
    const excluded = item.excluded || [];
    const names = narrowed(selection)
      ? selectionNames(selection)
      : excluded.length
        ? entry.targets.filter((target) => target !== guestGroup())
        : entry.targets;
    const scope = document.createElement("div");
    scope.className = "playbook-scope";
    const groups = document.createElement("span");
    groups.className = "playbook-groups";
    groups.textContent = names.join(", ");
    scope.append(narrowed(selection) ? "Plays only " : "Plays ", groups);
    if (narrowed(selection)) {
      const machines = playedBy(item, selection);
      if (machines && machines.length && machines.join(", ") !== names.join(", ")) {
        const which = document.createElement("span");
        which.textContent = ", which is " + machineList(machines);
        scope.append(which);
      }
    }

    const detail = document.createElement("p");
    detail.className = usable ? "help" : "warning";
    withCode(detail, usable ? entry.disruption : item.unmet.join(" "));

    container.append(title, name, scope, detail);

    // What the launch will ask for, said on the card. A value like the
    // machine to remove belongs to one run and is never kept in the inventory,
    // so the editor does not know it, and an operator reading only the card
    // would otherwise go looking for where to declare it.
    const asked = (entry.variables || []).filter(
      (spec) => !(entry.reboot_variables || []).includes(spec.name)
    );
    if (asked.length) {
      const inputs = document.createElement("p");
      inputs.className = "help";
      withCode(
        inputs,
        "Asked when you launch it, and kept with the run rather than in the " +
          "inventory: " +
          asked.map((spec) => "`" + spec.name + "`").join(", ") +
          "."
      );
      container.append(inputs);
    }

    // Where the guests went, on the card and not only in a window nobody has
    // opened yet. Dropped once the run has been narrowed on purpose: the line
    // above then says what plays, and the group it came from is no longer the
    // question.
    if (excluded.length && !narrowed(selection)) {
      const left = document.createElement("p");
      left.className = "help";
      withCode(left, guestsLeftOut(item));
      container.append(left);
    }

    // What the reader counted in the playbook, for every entry. It is the
    // substance of an unreviewed description, and on a reviewed one it is the
    // size of the act: eleven roles and four hundred tasks is not one template
    // and a restart.
    if (entry.derivation && entry.derivation.tasks) {
      const counts = document.createElement("div");
      counts.className = "playbook-counts";
      const facts = entry.derivation;
      const parts = [
        facts.plays + (facts.plays === 1 ? " play" : " plays"),
        facts.tasks + (facts.tasks === 1 ? " task" : " tasks"),
      ];
      if (facts.command_tasks) {
        parts.push(facts.command_tasks + " command driven");
      }
      if (facts.roles.length) {
        parts.push(
          facts.roles.length + (facts.roles.length === 1 ? " role" : " roles")
        );
      }
      counts.textContent = parts.join(", ");
      container.append(counts);
    }

    // What the catalogue knows and the old list had no room to say: run the
    // network playbook from another node, a removal names a machine that has
    // died. Operational, and worth the two lines now that one entry is on
    // screen at a time.
    if (entry.notes) {
      const notes = document.createElement("p");
      notes.className = "help";
      withCode(notes, entry.notes);
      container.append(notes);
    }

    const actions = document.createElement("div");
    actions.className = "actions";
    // A playbook that measures rather than converges is launched from the
    // Real time page, which is where its parameters and its chart are. Listed
    // here all the same: this is the catalogue of what this node can run, and
    // an entry missing from it reads as a playbook the collection lacks.
    if (entry.measures) {
      const link = document.createElement("a");
      link.className = "button-link";
      link.href = "realtime";
      link.textContent = "Launch it from the Real time page";
      actions.append(link);
      container.append(actions);
      return;
    }
    // The chooser is offered on an entry only reachability blocks, too, and it
    // has to be: the narrowing is the way out of that block, and a card that
    // draws no button at all is a card with no way out on it.
    const choosable =
      usable || item.unmet_codes.join() === "peer_reachable";
    if (
      choosable &&
      Chrome.isAdmin(state.me) &&
      state.scopes &&
      (state.scopes.hosts || []).length
    ) {
      // Before Preview and Apply, because it decides what those two act on.
      // Absent while the inventory has not been read: a window with no
      // machine in it is worse than the default it would replace.
      const machines = document.createElement("button");
      machines.type = "button";
      machines.className = "secondary";
      machines.textContent = "Choose machines";
      machines.addEventListener("click", () =>
        chooseMachines(item, () => rerender(item))
      );
      actions.append(machines);
    }
    if (usable && Chrome.isAdmin(state.me)) {
      if (entry.preview !== "none") {
        const check = document.createElement("button");
        check.type = "button";
        check.className = "secondary";
        check.textContent =
          entry.preview === "full" ? "Preview" : "Preview (partial)";
        check.addEventListener("click", () => confirmRun(item, true));
        actions.append(check);
      }
      const apply = document.createElement("button");
      apply.type = "button";
      apply.textContent = "Apply";
      apply.addEventListener("click", () => confirmRun(item, false));
      actions.append(apply);
    }
    container.append(actions);
  }

  // Catalogue prose names commands and variables in backticks, the way the
  // documents it was written alongside do. Rendered as text they show as
  // literal backticks, and these sentences are read right before an apply.
  // Split rather than parsed: this is the only markup the strings carry, and
  // every piece still goes in as text, so nothing here can inject markup.
  function withCode(target, text) {
    text.split("`").forEach((piece, index) => {
      if (index % 2) {
        const code = document.createElement("code");
        code.textContent = piece;
        target.append(code);
      } else if (piece) {
        target.append(document.createTextNode(piece));
      }
    });
    return target;
  }

  // The card again, after a choice was made on it. The commissioning entry is
  // the hero at the top of the page and every other entry is the one picked
  // from the list, so redrawing means knowing which of the two this is.
  function rerender(item) {
    if (item.entry.id === MAIN) {
      const hero = element("main-playbook");
      renderEntry(item, hero);
      hero.classList.add("hero");
      return;
    }
    renderEntry(item, element("playbook-detail"));
  }

  function isCluster(item) {
    return item.entry.requires.includes("cluster");
  }

  // Every playbook of the collection is in the list. The ones nobody has
  // written a sentence for are last, under a heading that says so, because an
  // operator reaching for the network playbook must not have to tell the
  // reviewed entry apart from a description this service counted itself.
  function groups(rest) {
    const reviewed = rest.filter((item) => item.entry.reviewed);
    return [
      ["Machine configuration", reviewed.filter((item) => !isCluster(item))],
      ["Cluster", reviewed.filter(isCluster)],
      ["Read from the collection, not reviewed",
        rest.filter((item) => !item.entry.reviewed)],
    ];
  }

  // The catalogue as a list, grouped the way docs/playbooks.md groups it. The
  // unavailable entries stay in the list rather than disappearing from it: an
  // operator told to run `cluster_setup_ha` has to find it and read why it is
  // not offered, and a list that hides what it cannot do is a list that cannot
  // answer that question.
  function renderChoices() {
    const select = element("playbook-choice");
    const chosen = select.value;
    select.replaceChildren();

    const rest = state.catalogue.filter((item) => item.entry.id !== MAIN);
    groups(rest).forEach(([label, items]) => {
      if (!items.length) {
        return;
      }
      const group = document.createElement("optgroup");
      group.label = label;
      items.forEach((item) => {
        const option = document.createElement("option");
        option.value = item.entry.id;
        option.textContent =
          item.entry.title + (item.available ? "" : " (unavailable)");
        group.append(option);
      });
      select.append(group);
    });

    const available = rest.find((item) => item.available && item.entry.reviewed);
    const keep = rest.some((item) => item.entry.id === chosen);
    select.value = keep
      ? chosen
      : (available || rest[0] || { entry: { id: "" } }).entry.id;
    renderChoice();
  }

  function renderChoice() {
    const id = element("playbook-choice").value;
    const item = state.catalogue.find((row) => row.entry.id === id);
    const detail = element("playbook-detail");
    if (!item) {
      detail.replaceChildren();
      return;
    }
    renderEntry(item, detail);
  }

  element("playbook-choice").addEventListener("change", renderChoice);

  // The two cards this page is, while the catalogue is being read. Reading it
  // walks every playbook of the installed collection, which is a few hundred
  // YAML files on a first load, and an empty card is what a node with no
  // collection at all looks like.
  function showPlaybooksLoading(loading) {
    element("main-loading").hidden = !loading;
    element("other-loading").hidden = !loading;
    element("main-playbook").hidden = loading;
    element("playbook-field").hidden = loading;
    if (loading) {
      element("playbook-detail").replaceChildren();
    }
  }

  function catalogueUnread() {
    ["main-loading", "other-loading"].forEach((id) => {
      element(id).textContent = "The catalogue could not be read.";
    });
  }

  async function loadPlaybooks(pending) {
    showPlaybooksLoading(true);
    try {
      state.catalogue = await (pending || API.get("/playbooks"));
    } catch (failure) {
      // The banner carries the message. What matters here is that the cards
      // do not fall back to looking empty, which is what a node with no
      // collection looks like, so the line says which of the two happened.
      catalogueUnread();
      throw failure;
    }
    showPlaybooksLoading(false);

    // When nothing can run, the reason is almost always one reason, and
    // repeating it in small print under every dimmed entry is how an operator
    // ends up asking why the buttons are greyed out. Say it once, at the top.
    const blocked = element("apply-blocked");
    blocked.textContent = blockingEverything(state.catalogue).join("  ");
    blocked.hidden = !blocked.textContent;

    const main = state.catalogue.find((item) => item.entry.id === MAIN);
    const hero = element("main-playbook");
    if (main) {
      renderEntry(main, hero);
      hero.classList.add("hero");
    } else {
      // The catalogue and the collection are released separately, so the
      // commissioning entry can be absent from what this image ships.
      hero.replaceChildren();
      hero.className = "playbook unavailable";
      const line = document.createElement("p");
      line.className = "warning";
      line.textContent =
        "This service knows no " + MAIN + " entry, which is the commissioning " +
        "path. Every playbook below is a part of it.";
      hero.append(line);
    }

    renderChoices();
  }

  // What blocks every entry, said once. Grouped by the code behind the
  // sentence rather than by the sentence: thirteen playbooks missing from the
  // collection produce thirteen different sentences and one problem.
  function blockingEverything(catalogue) {
    if (!catalogue.length || catalogue.some((item) => item.available)) {
      return [];
    }
    const shared = catalogue
      .map((item) => new Set(item.unmet_codes))
      .reduce((left, right) => new Set([...left].filter((c) => right.has(c))));

    return [...shared].map((code) => {
      if (code === "playbook_present") {
        return (
          "None of these playbooks is in the SEAPATH collection this service " +
          "is running with, so nothing can be launched from here. That is what " +
          "the image ships and a run needs; a service started from a source " +
          "checkout has to be pointed at a collection with " +
          "SEAPATH_WEBUI_COLLECTIONS_PATH."
        );
      }
      const first = catalogue.find((item) => item.unmet_codes.includes(code));
      return first.unmet[first.unmet_codes.indexOf(code)];
    });
  }

  function machineNames() {
    return state.inventory ? Object.keys(state.inventory.hosts) : [];
  }

  // A playbook that needs a machine named, `cluster_remove_machine` being the
  // one, gets a list of the machines the inventory declares rather than a text
  // field. The name has to match an inventory entry exactly, since the
  // playbook reads `hostvars[machine_to_remove]`, and typing it is the one way
  // to get that wrong. This node is not in the list: it drives the run, and it
  // cannot evict itself from the cluster it is driving.
  function machineField(spec, values, onChange) {
    const wrapper = document.createElement("label");
    wrapper.className = "field";
    const caption = document.createElement("span");
    caption.textContent = spec.description;
    const select = document.createElement("select");
    const candidates = machineNames().filter((name) => name !== state.thisHost);

    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = candidates.length
      ? "Choose a machine"
      : "No other machine in this inventory";
    select.append(placeholder);
    candidates.forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      select.append(option);
    });
    select.disabled = !candidates.length;
    select.addEventListener("change", () => {
      if (select.value) {
        values[spec.name] = select.value;
      } else {
        delete values[spec.name];
      }
      onChange();
    });

    wrapper.append(caption, select);
    return wrapper;
  }

  // What the modal can ask for, and what it cannot. The reboot question has
  // its own checkbox below, so it is not asked twice here.
  function variableFields(entry, values, onChange) {
    const container = element("confirm-variables");
    container.replaceChildren();
    const asked = entry.variables.filter(
      (spec) => !entry.reboot_variables.includes(spec.name)
    );
    asked.forEach((spec) => {
      if (spec.type === "machine") {
        container.append(machineField(spec, values, onChange));
      } else if (spec.type === "workload") {
        // It names one workload, and may delete what it wrote, so it is
        // asked where that workload is installed, beside its delivery, and
        // not here. Said once, however many of them the entry declares.
        if (container.querySelector(".workload-variables")) return;
        const line = document.createElement("p");
        line.className = "help workload-variables";
        line.textContent =
          "A run from this page goes through every workload. Applying to one " +
          "workload alone, restarting it, updating it while it runs or " +
          "starting it again from nothing is offered on the Containers page.";
        container.append(line);
      } else {
        // An entry declaring a kind of variable this page has no field for.
        // Said out loud, because the alternative is an Apply that comes back
        // with a 400 nobody can act on.
        const line = document.createElement("p");
        line.className = "warning";
        line.textContent =
          spec.name + " cannot be filled in from this page yet.";
        container.append(line);
      }
    });
    container.hidden = !asked.length;
    return asked;
  }

  // Which machines a run plays, and how it is narrowed.
  //
  // The choice is made before Apply, never inside it. An operator reads the
  // list on the card, presses Apply and expects that list to be what runs; a
  // selector that appeared in the confirmation contradicted the line they had
  // just read. So the card carries `Choose machines`, the card line follows
  // the choice, and the confirmation only restates it.
  //
  // The default is what the playbook plays without the guests, and the API
  // resolved it: `item.machines` is the answer Ansible's own group membership
  // gives. A narrowing is intersected with that same list here, which is what
  // the service does again before it launches.

  // The group the inventory calls its guests, which every reference file and
  // every playbook spells `VMs`. Read from the API all the same, so one place
  // decides it.
  function guestGroup() {
    return (state.scopes && state.scopes.guest_group) || "VMs";
  }

  // Per entry, because the entries play different things: a narrowing chosen
  // for the network playbook has no business following the operator to the
  // one that forms the cluster.
  function selectionOf(entry) {
    return state.selection[entry.id] || { groups: [], hosts: [] };
  }

  function narrowed(selection) {
    return Boolean(selection.groups.length || selection.hosts.length);
  }

  function hostsOfGroup(name) {
    const found = (state.scopes && state.scopes.groups) || [];
    const group = found.find((row) => row.name === name);
    return group ? group.hosts : [];
  }

  // Every host a selection names, groups expanded. A union, which is what
  // several boxes checked means and what Ansible reads a colon separated
  // pattern as.
  function hostsOfSelection(selection) {
    const found = [];
    selection.groups.forEach((name) => {
      hostsOfGroup(name).forEach((host) => {
        if (found.indexOf(host) === -1) {
          found.push(host);
        }
      });
    });
    selection.hosts.forEach((host) => {
      if (found.indexOf(host) === -1) {
        found.push(host);
      }
    });
    return found.sort();
  }

  // The machines this run plays, or null when the playbook's own `hosts:` line
  // is one this service does not read. Null is said as such rather than as an
  // empty list: a confirmation naming no machine reads as a run that plays
  // none, and this one plays every machine the pattern matches.
  function playedBy(item, selection) {
    const played = item.machines;
    if (!narrowed(selection)) {
      return played;
    }
    const chosen = hostsOfSelection(selection);
    return played === null
      ? chosen
      : chosen.filter((host) => played.indexOf(host) !== -1);
  }

  // What the operator narrowed to, in their own words: the names they
  // checked, rather than the machines those names expand to. The expansion is
  // the sentence underneath.
  function selectionNames(selection) {
    return selection.groups.concat(selection.hosts);
  }

  function machineList(played) {
    return played.join(", ");
  }

  function guestsLeftOut(item) {
    const excluded = item.excluded || [];
    if (!excluded.length) {
      return "";
    }
    // The guests are named while there are few enough to read. Past that the
    // count is the useful half: seventeen names are seventeen names nobody
    // reads, and this sentence sits next to the one that has to be read.
    return (
      "The playbook also names `" +
      guestGroup() +
      "`. " +
      (excluded.length <= 4
        ? "Its " + (excluded.length === 1 ? "guest " : "guests ") +
          excluded.join(", ") + (excluded.length === 1 ? " is" : " are")
        : "Its " + excluded.length + " guests are") +
      " left out, because a guest is rarely a machine Ansible was meant to " +
      "reach. Choose machines to converge one on purpose."
    );
  }

  function unreachable() {
    return (state.scopes && state.scopes.unreachable) || [];
  }

  // Whether this entry can be launched with the machines currently chosen.
  //
  // `available` is the service's answer for the ordinary run, every machine
  // the playbook plays. Reachability is the one condition a narrowing lifts,
  // and it is the condition a half built site meets least: a node whose
  // neighbour is down would otherwise read as a node that can converge
  // nothing, with the way out on the far side of a button it does not draw.
  // Every other blocked reason is about the inventory or about this node, and
  // no narrowing touches it.
  function availableWith(item, selection) {
    if (item.available) {
      return true;
    }
    if (item.unmet_codes.join() !== "peer_reachable") {
      return false;
    }
    const played = playedBy(item, selection);
    return Boolean(
      played &&
        played.length &&
        played.every((host) => unreachable().indexOf(host) === -1)
    );
  }

  function scopeSentence(item, selection) {
    const played = playedBy(item, selection);
    if (played === null) {
      return (
        " It plays " +
        item.entry.targets.join(", ") +
        ", which this page cannot resolve to machine names."
      );
    }
    if (!played.length) {
      return " It plays no machine of this inventory.";
    }
    return " Machines played: " + machineList(played) + ".";
  }

  // The window behind `Choose machines`. Nothing checked is the default, so
  // the way back to the playbook's own scope is to uncheck, and there is no
  // fourth control saying the same thing.
  function chooseMachines(item, onChosen) {
    const modal = element("machines");
    const list = element("machines-list");
    const played = element("machines-played");
    const warning = element("machines-narrowed");
    const chosen = {
      groups: selectionOf(item.entry).groups.slice(),
      hosts: selectionOf(item.entry).hosts.slice(),
    };
    const found = state.scopes || { groups: [], hosts: [], guests: [] };
    const guests = found.guests || [];

    element("machines-title").textContent = item.entry.title;
    element("machines-lead").textContent =
      "Check what this run is to play. Nothing checked plays what the " +
      "playbook itself names" +
      (item.excluded && item.excluded.length
        ? ", without the guests of " + guestGroup() + "."
        : ".");

    const describe = () => {
      const preview = playedBy(item, chosen);
      played.textContent =
        preview === null
          ? "This page cannot resolve what this playbook plays to machine names."
          : preview.length
            ? "Machines played: " + machineList(preview) + "."
            : "Nothing checked here is a machine this playbook plays.";
      // Two warnings, and the reachability one comes first because it decides
      // whether the run starts at all. The other is the one an operator gets
      // wrong: a limit makes the run shorter, never the playbook smaller.
      // cluster_setup_ha on one member of three forms no cluster, and reports
      // success doing it.
      const out = (preview || []).filter(
        (host) => unreachable().indexOf(host) !== -1
      );
      warning.hidden = !narrowed(chosen);
      warning.textContent = !narrowed(chosen)
        ? ""
        : out.length
          ? out.join(", ") +
            (out.length === 1
              ? " cannot be reached from this node, and a run that plays it is "
              : " cannot be reached from this node, and a run that plays them is ") +
            "refused. Leave it out, or accept its host key under Reaching the " +
            "other machines."
          : "A narrowed run is the same playbook against fewer machines. " +
            "Forming a cluster, or deploying Ceph, against one member of three " +
            "is not what either playbook does.";
      element("machines-go").disabled =
        preview !== null && narrowed(chosen) && !preview.length;
    };

    const box = (kind, name, label) => {
      const row = document.createElement("label");
      row.className = "machines-row";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = chosen[kind].indexOf(name) !== -1;
      input.addEventListener("change", () => {
        const held = chosen[kind];
        const at = held.indexOf(name);
        if (input.checked && at === -1) {
          held.push(name);
        } else if (!input.checked && at !== -1) {
          held.splice(at, 1);
        }
        describe();
      });
      row.append(input, document.createTextNode(" " + label));
      return row;
    };

    list.replaceChildren();
    const section = (label, rows) => {
      if (!rows.length) {
        return;
      }
      const heading = document.createElement("div");
      heading.className = "machines-heading";
      heading.textContent = label;
      list.append(heading);
      rows.forEach((row) => list.append(row));
    };

    section(
      "Groups",
      (found.groups || []).map((group) =>
        box(
          "groups",
          group.name,
          group.name +
            " (" +
            group.hosts.length +
            (group.hosts.length === 1 ? " host)" : " hosts)")
        )
      )
    );
    // A machine this node cannot reach is checkable and marked. Hiding it
    // would leave an operator looking for a machine the inventory declares;
    // the mark says why checking it will not get them a run.
    const mark = (name) =>
      name + (unreachable().indexOf(name) === -1 ? "" : " (cannot be reached)");
    section(
      "Machines",
      (found.hosts || [])
        .filter((name) => guests.indexOf(name) === -1)
        .map((name) => box("hosts", name, mark(name)))
    );
    section(
      "Guests",
      guests.map((name) => box("hosts", name, mark(name)))
    );

    describe();
    element("machines-go").onclick = () => {
      state.selection[item.entry.id] = chosen;
      modal.hidden = true;
      onChosen();
    };
    modal.hidden = false;
  }

  element("machines-cancel").addEventListener("click", () => {
    element("machines").hidden = true;
  });

  // The single most dangerous button in the product. It asks once, in a modal
  // that says what the run will disturb and which machines it will play, and
  // that is where the friction stops. Typing the machine's name back as a
  // confirmation was also asked for here at first, and an operator who applies
  // twenty times a day types it twenty times without reading the sentence
  // above it, which buys nothing. The picker below stays because the playbook
  // has no other way of knowing which machine is leaving.
  function confirmRun(item, check) {
    const entry = item.entry;
    const modal = element("confirm");
    const go = element("confirm-go");
    const reboot = element("confirm-reboot");
    const disruption = element("confirm-disruption");

    element("confirm-title").textContent =
      (check ? "Preview " : "Apply ") + entry.title.toLowerCase();
    // The machines are named again here, and they are the ones the card
    // already showed. This confirms a choice rather than offering one.
    const selection = selectionOf(entry);
    disruption.textContent =
      (check
        ? "Check mode changes nothing. " +
          (entry.preview === "full"
            ? "This playbook writes through modules check mode understands, so " +
              "what it reports is what an apply would change."
            : "Part of this playbook is command driven, and check mode skips " +
              "those tasks. Read the result as an indication, not as a " +
              "guarantee.")
        : entry.disruption) +
      scopeSentence(item, selection) +
      (RunGoing.going()
        ? " A run is going: this one waits for it and for any queued before " +
          "it, then plays the inventory as it is now."
        : "");
    element("confirm-error").hidden = true;
    if (RunGoing.going()) {
      go.textContent = check ? "Queue the preview" : "Queue";
    } else {
      go.textContent = check ? "Preview" : "Apply";
    }

    // A required variable with nothing chosen keeps the button down. The
    // alternative is an Apply that travels to the API to be told what the
    // page already knew.
    const values = {};
    const asked = variableFields(entry, values, () => {
      go.disabled = !satisfied(asked, values);
    });
    go.disabled = !satisfied(asked, values);

    // Checked by default whenever this node is one of the machines the run
    // plays, which is the ordinary deployment: the service is served by a
    // machine it is about to converge, and a reboot there takes the page, the
    // run and the operator's way back in with it. Where the service runs on a
    // control machine outside the inventory, nothing here is at stake and the
    // upstream default stands.
    const playsThisNode = Boolean(state.thisHost);
    let skipReboot = entry.reboots === "gated" && playsThisNode;
    reboot.hidden = check || entry.reboots === "no";
    if (!reboot.hidden) {
      reboot.replaceChildren();
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = skipReboot;
      box.addEventListener("change", () => {
        skipReboot = box.checked;
      });
      label.append(
        box,
        document.createTextNode(
          entry.reboots === "gated"
            ? " Converge without rebooting. The configuration is not fully " +
              "applied until a reboot happens." +
              (playsThisNode
                ? " Checked because this run plays " +
                  state.thisHost +
                  ", the machine serving this page."
                : "")
            : " This playbook reboots every machine it plays, and cannot " +
              "be told not to."
        )
      );
      if (entry.reboots !== "gated") {
        box.disabled = true;
      }
      reboot.append(label);
    }

    go.onclick = async () => {
      go.disabled = true;
      go.setAttribute("aria-busy", "true");
      try {
        const variables = { ...values };
        if (skipReboot) {
          // Every switch, since a playbook that reboots twice needs both.
          entry.reboot_variables.forEach((name) => {
            variables[name] = true;
          });
        }
        const started = await Chrome.answering(["confirm-cancel"], () =>
          API.post("/runs", {
            playbook: entry.id,
            check,
            variables,
            scope: selection,
            // Waits when a run is going, which the button said before it was
            // pressed.
            queue: true,
          })
        );
        // Shut here rather than by a navigation to the Runs page: the run is
        // followed in a window over this one, and this one has been answered.
        modal.hidden = true;
        RunWatch.open(started.run_id);
      } catch (failure) {
        const error = element("confirm-error");
        error.textContent = failure.message;
        error.hidden = false;
        go.disabled = false;
      } finally {
        go.removeAttribute("aria-busy");
      }
    };
    modal.hidden = false;
  }

  function satisfied(asked, values) {
    return asked.every((spec) => !spec.required || values[spec.name]);
  }

  element("confirm-cancel").addEventListener("click", () => {
    element("confirm").hidden = true;
  });

  async function loadInventoryHosts(pending) {
    const payload = await (pending || API.get("/inventory"));
    state.inventory = payload.inventory;
    state.thisHost = payload.this_host;
    const lead = element("apply-lead");
    if (!payload.inventory) {
      lead.textContent =
        "There is no inventory to apply yet. Fill it in on the Inventory page.";
      return;
    }
    // Said plainly, because it is what surprises people: a run plays the whole
    // group a playbook names, and the guests are the one group it does not.
    lead.textContent =
      "A run plays every machine the inventory declares, which is " +
      Object.keys(payload.inventory.hosts).join(", ") +
      ". It runs from this node, so this node needs a way to reach the others. " +
      "The guests of the VMs group are left out unless a run is narrowed to " +
      "one on purpose, and every confirmation names the machines it plays." +
      (Chrome.isAdmin(state.me) ? "" : " Applying requires the admin role.");
  }

  // The groups and the hosts a run may be narrowed to. Read from the file
  // rather than from the typed inventory, so a site whose file carries groups
  // this service never writes can still narrow a run to one of them.
  async function loadScopes(pending) {
    state.scopes = await (pending || API.get("/playbooks/scopes"));
  }

  // Every answer this page needs, asked for at once, and rendered in the order
  // the panels depend on each other. It used to wait for the inventory before
  // asking for anything else and for the five before asking for the catalogue,
  // which is three round trips to a machine an operator reaches through an ssh
  // tunnel, for answers that depend on nothing.
  //
  // The order below is still the order of the renders: the machines the
  // inventory declares are what the apply panel is measured against and what
  // its confirmation names, and the catalogue is drawn against the scopes.
  const KEPT = "deployment";

  // The seven answers this page is made of, in the order the panels depend on
  // each other. `answers` is a promise per panel, which is how the same code
  // draws a reading in flight and a reading this browser kept: a kept answer is
  // handed over already resolved.
  async function draw(answers) {
    await loadInventoryHosts(answers.inventory);
    await Promise.all([
      loadSiteKey(answers.siteKey),
      loadHostKeys(answers.hostKeys),
      loadCollection(answers.collection),
      loadUpdate(answers.update),
      loadScopes(answers.scopes),
    ]);
    await loadPlaybooks(answers.playbooks);
  }

  async function refresh() {
    // Every request leaves at once. It used to wait for the inventory before
    // asking for anything else and for the five before asking for the catalogue,
    // which is three round trips to a machine an operator reaches through an ssh
    // tunnel, for answers that depend on nothing.
    const pending = {
      inventory: API.started("/inventory"),
      siteKey: API.started("/trust/site-key"),
      hostKeys: API.started("/trust/host-keys"),
      collection: API.started("/collection"),
      update: API.started("/node/update"),
      scopes: API.started("/playbooks/scopes"),
      playbooks: API.started("/playbooks"),
    };
    const answers = {};
    await draw(API.gathered(pending, answers));
    Kept.keep(KEPT, answers);
    Kept.release();
  }

  // This page as this browser last drew it, painted before anything is asked.
  // Every control is held until the readings land: what the buttons here launch
  // is a convergence over live substation hypervisors, and the confirmation
  // names the machines from the inventory panel above them. See D46.
  async function paintKept() {
    const kept = Kept.held(KEPT);
    if (!kept) {
      return;
    }
    try {
      await draw(
        Object.fromEntries(
          Object.entries(kept.payload).map(([name, payload]) => [
            name,
            Promise.resolve(payload),
          ])
        )
      );
    } catch (failure) {
      // A payload this release cannot draw. The reading that follows draws the
      // page properly, and this browser stops keeping what it cannot use.
      Kept.forget(KEPT);
      return;
    }
    Kept.rereading(["main-loading", "other-loading"], Date.now() - kept.at);
    // Both cards, and the two panels that open the rest. What is behind those
    // panels is the trust material and the collection this node runs, and both
    // of them launch runs of their own.
    Kept.hold(["main-card", "other-card", "reach-open", "collection-open"]);
  }

  async function start() {
    try {
      state.me = Chrome.current();
      await paintKept();
      await refresh();
    } catch (failure) {
      if (element("main-playbook").hidden) {
        catalogueUnread();
        Kept.release();
      } else {
        Kept.unread(["main-loading", "other-loading"]);
      }
      // Every card on this page is built from an API answer, so one call that
      // fails leaves empty boxes and no explanation, which reads as a service
      // with nothing to run. Say what failed, above them.
      showBanner([failure.message]);
    }
  }

  start();
})();
