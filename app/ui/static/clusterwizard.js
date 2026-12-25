// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The cluster wizard of the inventory page.
//
// Five steps: the machines, the access to them, their links, the questions,
// and the file. The service finds, reads, probes and proposes
// (`/inventory/wizard/...`). The page holds what each step answered and sends
// it back with the next request, so the server keeps nothing between two
// steps, and a proposal is asked for again after every answer. The last step
// hands the file to the editor, where saving it is a save like any other.
//
// The page that holds it says two things through `attach`: whether the person
// is an administrator, and what to do with the file at the end.

const ClusterWizard = (function () {
  const STEPS = 5;
  const MACHINES = 3;
  const GOING = ["queued", "pending", "running"];
  const SECTIONS = {
    machines: "Machines",
    network: "Administration network",
    cluster: "Cluster network",
    time: "Time",
    ceph: "Ceph",
    realtime: "Real time",
    options: "Options",
  };

  const state = {
    step: 0,
    wizard: null,
    siteKey: null,
    scan: null,
    chosen: [],
    keys: [],
    survey: null,
    surveyed: "",
    probe: null,
    probing: null,
    answers: {},
    proposal: null,
    // Whether the proposal holds every answer given, which it does not while
    // the one that adds the last is on its way, nor when that one failed.
    settled: false,
    // The field being typed in, whose text is not an answer yet.
    typing: null,
    // The questions shown first. A question joins when the service is unsure
    // of it and never leaves, so answering one does not move it under the
    // fold while the operator is reading it.
    prominent: new Set(),
    hooks: { admin: () => false, load: () => {} },
  };

  function element(id) {
    return document.getElementById(id);
  }

  function make(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) {
      node.textContent = text;
    }
    if (className) {
      node.className = className;
    }
    return node;
  }

  function row(cells) {
    const line = document.createElement("tr");
    cells.forEach((content) => {
      const cell = document.createElement("td");
      if (content instanceof Node) {
        cell.append(content);
      } else {
        cell.textContent = content;
      }
      line.append(cell);
    });
    return line;
  }

  function showError(message) {
    const target = element("cluster-error");
    target.textContent = message || "";
    target.hidden = !message;
  }

  function busy(id, on) {
    element(id).hidden = !on;
  }

  // The last question asked of the node under each name. An answer to an earlier
  // one, or to one asked before the operator moved to another step, is about
  // machines or answers that are no longer the ones on screen, and is dropped.
  const latest = {};

  function asking(name) {
    const asked = {};
    latest[name] = asked;
    return () => latest[name] === asked;
  }

  const LOADING = [
    "cluster-scan-loading",
    "cluster-access-loading",
    "cluster-host-keys-loading",
    "cluster-survey-loading",
    "cluster-propose-loading",
  ];

  function askNothing() {
    Object.keys(latest).forEach((name) => delete latest[name]);
    LOADING.forEach((id) => busy(id, false));
    element("cluster-scan").disabled = false;
  }

  // What leaves this window while an act is on its way, which waits for it.
  const LEAVING = ["cluster-cancel", "cluster-back", "cluster-next"];

  // A machine's name, with its address when another machine of the choice
  // carries the same one, as every machine fresh from the ISO does.
  function hostname(address) {
    const name = plainName(address);
    const machines = state.survey ? state.survey.machines : [];
    const twins = machines.filter((machine) => machine.identity.hostname === name);
    return twins.length > 1 ? name + " (" + address + ")" : name;
  }

  function plainName(address) {
    const read = state.survey
      ? state.survey.machines.find((machine) => machine.address === address)
      : null;
    if (read) {
      return read.identity.hostname;
    }
    const found = state.scan
      ? state.scan.machines.find((machine) => machine.address === address)
      : null;
    return found && found.hostname ? found.hostname : address;
  }

  function names(addresses) {
    const named = addresses.map(hostname);
    if (named.length < 2) {
      return named.join("");
    }
    return named.slice(0, -1).join(", ") + " and " + named[named.length - 1];
  }

  // Step 1: the machines

  async function scan() {
    const extra = element("cluster-extra")
      .value.split(/[\s,]+/)
      .filter(Boolean);
    const current = asking("scan");
    showError("");
    busy("cluster-scan-loading", true);
    element("cluster-scan").disabled = true;
    let answer = null;
    let failed = null;
    try {
      answer = await API.post("/inventory/wizard/scan", { addresses: extra });
    } catch (failure) {
      failed = failure;
    }
    if (!current()) {
      return;
    }
    busy("cluster-scan-loading", false);
    element("cluster-scan").disabled = false;
    if (failed) {
      showError(failed.message);
      return;
    }
    state.scan = answer;
    const found = state.scan.machines.map((machine) => machine.address);
    state.chosen = state.chosen.filter((address) => found.includes(address));
    if (state.chosen.length <= 1) {
      // Only what the cluster network settled is ticked. On a node in no
      // cluster yet that is this node alone: an address on the
      // administration network says nothing about where the cables go.
      state.chosen = state.scan.machines
        .filter((machine) => machine.this_node || machine.member)
        .map((machine) => machine.address)
        .slice(0, MACHINES);
    }
    renderFound();
  }

  function clusterSource(cluster) {
    return cluster.source === "corosync"
      ? "its corosync configuration"
      : "its cluster network " + cluster.network;
  }

  function memberNames(cluster) {
    return cluster.members.map((member) => member.names[member.names.length - 1]);
  }

  function joined(list) {
    if (list.length < 2) {
      return list.join("");
    }
    return list.slice(0, -1).join(", ") + " and " + list[list.length - 1];
  }

  // The machines chosen that this node's own cluster does not count.
  function outsiders() {
    if (!state.scan || !state.scan.cluster) {
      return [];
    }
    return state.scan.machines
      .filter((machine) => state.chosen.includes(machine.address) && !machine.member)
      .map((machine) => machine.hostname || machine.address);
  }

  function renderEvidence() {
    const answer = state.scan;
    const line = element("cluster-evidence");
    if (answer.cluster) {
      let text =
        "This node already belongs to a cluster of " +
        joined(memberNames(answer.cluster)) +
        ", read from " +
        clusterSource(answer.cluster) +
        ". Those are the machines chosen.";
      if (answer.missing.length) {
        text +=
          " " +
          joined(answer.missing) +
          (answer.missing.length === 1
            ? " does not answer on port 8006: if it is up, type its " +
              "administration address below and look again."
            : " do not answer on port 8006: if they are up, type their " +
              "administration addresses below and look again.");
      }
      line.textContent = text;
    } else {
      line.textContent =
        "This node belongs to no cluster yet, and an address on the " +
        "administration network says nothing about where the cables go. Tick " +
        "the two machines cabled to this one: once they can be read, the " +
        "link probe shows whether they are.";
    }
    const strangers = outsiders();
    const warning = element("cluster-choice-warning");
    warning.textContent = strangers.length
      ? joined(strangers) +
        (strangers.length === 1 ? " is" : " are") +
        " not in this node's cluster. A proposal mixing two clusters is refused."
      : "";
    warning.hidden = strangers.length === 0;
  }

  function renderFound() {
    const answer = state.scan;
    element("cluster-network").textContent = answer.network;
    renderEvidence();
    const body = document.querySelector("#cluster-found tbody");
    body.replaceChildren();
    const here = answer.machines.find((machine) => machine.this_node);
    answer.machines.forEach((machine) => {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = machine.address;
      box.checked = state.chosen.includes(machine.address);
      box.disabled = !box.checked && state.chosen.length >= MACHINES;
      box.setAttribute("aria-label", "Make " + machine.hostname + " a member");
      box.addEventListener("change", () => {
        // Kept in the order of the table, which is the ring order the
        // proposal follows: this node, then by address.
        const ticked = new Set(state.chosen);
        if (box.checked) {
          ticked.add(machine.address);
        } else {
          ticked.delete(machine.address);
        }
        state.chosen = answer.machines
          .map((item) => item.address)
          .filter((address) => ticked.has(address));
        renderFound();
      });
      const name = make("span", machine.hostname || "(no name)");
      if (machine.this_node) {
        name.append(make("span", " this node", "help"));
      } else if (machine.member) {
        name.append(" ", make("span", "this node's cluster", "tag"));
      }
      const version = make("span", machine.version || "");
      if (here && machine.version && machine.version !== here.version) {
        version.append(make("span", " not this node's", "tag warn"));
      }
      const key = {
        local: "this node",
        accepted: "accepted",
        unknown: "not accepted yet",
      }[machine.host_key];
      body.append(row([box, name, machine.address, version, key]));
    });

    const others = answer.machines.length - 1;
    const asked = answer.whole
      ? "Asked every address of " + answer.network + "."
      : "Asked the " +
        answer.asked +
        " addresses nearest this node, " +
        answer.network +
        " being larger than that.";
    element("cluster-scan-note").textContent =
      asked +
      " " +
      (others
        ? others + (others === 1 ? " other machine answers." : " other machines answer.")
        : "No other machine answers. One whose service is not running does not " +
          "answer either, and an address typed above is asked the same way.");
  }

  // Step 2: access

  async function renderAccess() {
    const current = asking("access");
    busy("cluster-access-loading", true);
    let answers = null;
    let failed = null;
    try {
      answers = await Promise.all([
        API.get("/inventory/wizard"),
        API.get("/trust/site-key"),
      ]);
    } catch (failure) {
      failed = failure;
    }
    if (!current()) {
      return;
    }
    busy("cluster-access-loading", false);
    if (failed) {
      showError(failed.message);
      return;
    }
    [state.wizard, state.siteKey] = answers;
    const peers = state.chosen.filter((address) => address !== state.wizard.address);
    renderSiteKey();

    const missing = peers.filter((address) => !state.wizard.accepted.includes(address));
    const table = element("cluster-host-keys");
    const body = table.querySelector("tbody");
    body.replaceChildren();
    state.keys = [];
    element("cluster-host-keys-accept").hidden = true;
    if (!missing.length) {
      table.hidden = true;
      element("cluster-host-keys-state").textContent = peers.length
        ? "Accepted for " + names(peers) + "."
        : "Nothing to accept: only this node is chosen.";
      return;
    }
    element("cluster-host-keys-state").textContent =
      "Not accepted yet for " + names(missing) + ".";
    busy("cluster-host-keys-loading", true);
    let keys = [];
    try {
      keys = await API.post("/trust/host-keys/scan", { addresses: missing });
    } catch (failure) {
      failed = failure;
    }
    if (!current()) {
      return;
    }
    busy("cluster-host-keys-loading", false);
    if (failed) {
      showError(failed.message);
      return;
    }
    state.keys = keys;
    state.keys.forEach((key) => {
      body.append(
        row([
          plainName(key.address),
          key.address,
          key.key_type,
          make("code", key.fingerprint),
        ])
      );
    });
    const silent = missing.filter(
      (address) => !state.keys.some((key) => key.address === address)
    );
    if (silent.length) {
      showError("No host key could be read from " + names(silent) + ".");
    }
    table.hidden = state.keys.length === 0;
    element("cluster-host-keys-accept").hidden = state.keys.length === 0;
  }

  async function acceptKeys() {
    const button = element("cluster-host-keys-accept");
    button.disabled = true;
    showError("");
    try {
      await Chrome.answering(LEAVING, () =>
        API.post("/trust/host-keys", { keys: state.keys })
      );
      await renderAccess();
    } catch (failure) {
      showError(failure.message);
    } finally {
      button.disabled = false;
    }
  }

  // What the Deployment page shows of the key: its type and its fingerprint,
  // which is all that ever comes back out of the service.
  function renderSiteKey() {
    const key = state.siteKey;
    const summary = element("cluster-site-key-summary");
    summary.replaceChildren();
    if (key.installed) {
      const fingerprint = make("dd");
      fingerprint.append(make("code", key.fingerprint));
      summary.append(
        make("dt", "Type"),
        make("dd", key.key_type),
        make("dt", "Fingerprint"),
        fingerprint
      );
    } else {
      summary.append(
        make("dt", "Status"),
        make("dd", "No site key. This node reaches only itself.")
      );
    }
    element("cluster-site-key-compare").hidden = !key.installed;
    element("cluster-site-key-upload").hidden = key.installed;
    element("cluster-site-key-remove").hidden = !key.installed;
  }

  async function uploadSiteKey() {
    const file = element("cluster-site-key-file").files[0];
    if (!file) {
      return;
    }
    const button = element("cluster-site-key-go");
    button.disabled = true;
    showError("");
    try {
      const material = await file.text();
      await Chrome.answering(LEAVING, () =>
        API.put("/trust/site-key", { material })
      );
      element("cluster-site-key-file").value = "";
      await renderAccess();
    } catch (failure) {
      showError(failure.message);
      button.disabled = false;
    }
  }

  async function removeSiteKey() {
    const button = element("cluster-site-key-remove");
    button.disabled = true;
    showError("");
    try {
      await Chrome.answering(LEAVING, () => API.del("/trust/site-key"));
      await renderAccess();
    } catch (failure) {
      showError(failure.message);
    } finally {
      button.disabled = false;
    }
  }

  // Step 3: reading, and the links

  async function survey() {
    const key = state.chosen.join(" ");
    if (state.survey && state.surveyed === key && !Object.keys(state.survey.refused).length) {
      renderRead();
      return;
    }
    state.survey = null;
    state.probe = null;
    state.probing = null;
    state.proposal = null;
    element("cluster-read").hidden = true;
    renderProbe();
    const current = asking("survey");
    busy("cluster-survey-loading", true);
    let answer = null;
    let failed = null;
    try {
      answer = await API.post("/inventory/wizard/survey", {
        addresses: state.chosen,
      });
    } catch (failure) {
      failed = failure;
    }
    if (!current()) {
      return;
    }
    busy("cluster-survey-loading", false);
    if (failed) {
      showError(failed.message);
      return;
    }
    state.survey = answer;
    state.surveyed = key;
    renderRead();
  }

  function sizeOf(bytes) {
    const units = ["B", "kB", "MB", "GB", "TB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1000 && unit < units.length - 1) {
      value /= 1000;
      unit += 1;
    }
    return Math.round(value) + " " + units[unit];
  }

  function renderRead() {
    const answer = state.survey;
    const body = document.querySelector("#cluster-read tbody");
    body.replaceChildren();
    answer.machines.forEach((machine) => {
      const offered = answer.candidates[machine.address] || [];
      const links = offered
        .map((name) => {
          const nic = machine.network.interfaces.find((item) => item.name === name);
          const up = nic && nic.operstate === "up";
          return name + (up ? " (up)" : " (down)");
        })
        .join(", ");
      const disks = machine.disks
        .filter((disk) => disk.usable)
        .map(
          (disk) =>
            disk.device.name +
            (disk.device.size_bytes ? " " + sizeOf(disk.device.size_bytes) : "")
        )
        .join(", ");
      body.append(
        row([
          machine.identity.hostname,
          machine.address,
          String(machine.cpu.online),
          links || "none",
          disks || "none free",
        ])
      );
    });
    element("cluster-read").hidden = answer.machines.length === 0;

    const refused = element("cluster-refused");
    refused.replaceChildren();
    Object.entries(answer.refused).forEach(([address, reason]) => {
      refused.append(make("li", "ERROR on " + hostname(address) + ": " + reason));
    });
    refused.hidden = refused.childElementCount === 0;
    renderProbe();
  }

  function probeTargets() {
    return Object.entries(state.survey ? state.survey.candidates : {})
      .filter(([, interfaces]) => interfaces.length)
      .map(([address, interfaces]) => ({ address, interfaces }));
  }

  function askProbe() {
    const targets = probeTargets();
    const listed = targets
      .map((target) => hostname(target.address) + ": " + target.interfaces.join(", "))
      .join("; ");
    element("cluster-probe-question").textContent =
      "Probe " +
      listed +
      "? Those of these links that are down, with no address and no bridge, are " +
      "brought up for about twenty seconds, carry three Ethernet frames each, and " +
      "are brought down again.";
    element("cluster-probe-confirm").hidden = false;
  }

  async function launchProbe() {
    element("cluster-probe-confirm").hidden = true;
    showError("");
    try {
      const started = await Chrome.answering(LEAVING, () =>
        API.post("/inventory/wizard/probe", { targets: probeTargets() })
      );
      state.probing = started.run_id;
      state.probe = null;
      state.proposal = null;
    } catch (failure) {
      showError(failure.message);
      return;
    }
    renderProbe();
    poll(state.probing);
  }

  async function poll(id) {
    if (state.probing !== id || element("cluster-modal").hidden) {
      return;
    }
    let answer;
    try {
      answer = await API.get("/inventory/wizard/probe/" + encodeURIComponent(id));
    } catch (failure) {
      if (state.probing !== id) {
        return;
      }
      if (failure.status === 404) {
        state.probing = null;
        renderProbe();
        showError(failure.message);
        return;
      }
      // The run goes on without this page, and a probe brings links up and down.
      element("cluster-probe-state").textContent =
        "The probe could not be read, and is asked again: " + failure.message;
      setTimeout(() => poll(id), 3000);
      return;
    }
    if (state.probing !== id) {
      return;
    }
    if (GOING.includes(answer.state)) {
      element("cluster-probe-state").textContent = "The probe is " + answer.state + ".";
      setTimeout(() => poll(id), 1000);
      return;
    }
    state.probing = null;
    state.probe = answer;
    renderProbe();
  }

  function ownMac(address, name) {
    const machine = (state.survey ? state.survey.machines : []).find(
      (item) => item.address === address
    );
    const nic = machine ? machine.network.interfaces.find((item) => item.name === name) : null;
    return nic && nic.mac ? nic.mac.toLowerCase() : null;
  }

  // Who owns each MAC address, from the readings, so that what a probe saw
  // reads as a machine and a port rather than as an address.
  function owners() {
    const index = new Map();
    (state.survey ? state.survey.machines : []).forEach((machine) => {
      machine.network.interfaces.forEach((nic) => {
        if (nic.mac) {
          index.set(nic.mac.toLowerCase(), hostname(machine.address) + " " + nic.name);
        }
      });
    });
    return index;
  }

  function renderProbe() {
    const ready = state.survey && state.survey.machines.length === state.chosen.length;
    element("cluster-probe").hidden = !ready;
    element("cluster-probe-go").disabled =
      !ready || state.probing !== null || probeTargets().length === 0;
    element("cluster-probe-watch").hidden = !state.probing && !state.probe;
    const line = element("cluster-probe-state");
    const seen = element("cluster-probe-seen");
    seen.replaceChildren();
    if (state.probing) {
      line.textContent = "The probe is starting.";
      return;
    }
    if (!state.probe) {
      line.textContent = "Not probed. The questions will ask which links are which.";
      return;
    }
    const saw = state.probe.observations.length > 0;
    if (state.probe.state !== "success") {
      line.textContent =
        "The probe ended " +
        state.probe.state +
        (saw
          ? ". What the machines that answered saw is below, and the run says the rest."
          : ", and no machine answered. The run says why.");
    } else {
      line.textContent = saw
        ? "Probed. What each link saw:"
        : "Probed, and no link reported anything. The questions will ask which links are which.";
    }
    const index = owners();
    const observations = state.probe.observations;
    observations.forEach((seenOn) => {
      const peers = seenOn.neighbours.map((mac) => index.get(mac)).filter(Boolean);
      // A link that was up before the probe sent nothing, so the machine at
      // its other end heard nobody. What that end heard says where it goes.
      const mine = ownMac(seenOn.address, seenOn.interface);
      observations.forEach((other) => {
        const far = hostname(other.address) + " " + other.interface;
        if (other !== seenOn && mine && other.neighbours.includes(mine) && !peers.includes(far)) {
          peers.push(far);
        }
      });
      let text;
      if (peers.length) {
        text = "cabled to " + peers.join(" and ");
      } else if (seenOn.carrier && seenOn.sent) {
        text = "a carrier, and no machine of this cluster announced itself at the other end";
      } else if (seenOn.carrier) {
        text = "a carrier, up before the probe so nothing was sent on it, and nothing heard";
      } else {
        text = "no carrier";
      }
      seen.append(make("li", hostname(seenOn.address) + " " + seenOn.interface + ": " + text));
    });
  }

  // Step 4: the questions

  async function propose() {
    const versions = {};
    (state.scan ? state.scan.machines : []).forEach((machine) => {
      if (machine.version) {
        versions[machine.address] = machine.version;
      }
    });
    const current = asking("proposal");
    state.settled = false;
    busy("cluster-propose-loading", true);
    let proposal = null;
    let failed = null;
    try {
      proposal = await API.post("/inventory/wizard/proposal", {
        machines: state.survey.machines,
        links: state.probe ? state.probe.observations : [],
        this_address: state.survey.this_address,
        versions,
        answers: state.answers,
      });
    } catch (failure) {
      failed = failure;
    }
    if (!current()) {
      return;
    }
    busy("cluster-propose-loading", false);
    if (failed) {
      showError(failed.message);
      return;
    }
    showError("");
    state.settled = true;
    state.proposal = proposal;
    state.proposal.questions.forEach((question) => {
      // A password comes back hashed, and the hash is the answer from now on:
      // the clear text leaves this page with the one request that hashed it.
      if (question.kind === "password" && question.answered) {
        state.answers[question.id] = question.value;
      }
      if (question.required || question.unsure) {
        state.prominent.add(question.id);
      }
    });
    renderQuestions();
  }

  function answer(question, value) {
    state.answers[question.id] = value;
    propose();
  }

  function control(question) {
    const id = "cq-" + question.id.replace(/[^A-Za-z0-9_-]/g, "-");
    const wrap = make("div");
    const commit = (value) => answer(question, value);
    if (question.kind === "bool") {
      const label = make("label", null, "switch");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.id = id;
      box.checked = Boolean(question.value);
      box.addEventListener("change", () => commit(box.checked));
      label.append(box, " " + question.label);
      wrap.append(label);
      return wrap;
    }
    wrap.append(make("label", question.label));
    wrap.lastChild.htmlFor = id;
    if (question.kind === "choice") {
      const select = document.createElement("select");
      select.id = id;
      question.options.forEach((option) => {
        const item = make("option", option.label + (option.detail ? ", " + option.detail : ""));
        item.value = option.value;
        select.append(item);
      });
      select.value = question.value === null ? "" : String(question.value);
      select.addEventListener("change", () => commit(select.value));
      wrap.append(select);
    } else if (question.kind === "pair") {
      const pair = make("div", null, "cluster-pair");
      const value = Array.isArray(question.value) ? question.value : ["", ""];
      const selects = ["team0_0", "team0_1"].map((variable, at) => {
        const select = document.createElement("select");
        select.id = at === 0 ? id : id + "-1";
        select.setAttribute("aria-label", variable);
        select.append(make("option", "", null));
        question.options.forEach((option) => {
          const item = make("option", option.label + (option.detail ? ", " + option.detail : ""));
          item.value = option.value;
          select.append(item);
        });
        select.value = value[at] || "";
        return select;
      });
      selects.forEach((select, at) => {
        select.addEventListener("change", () => commit(selects.map((item) => item.value)));
        pair.append(make("span", at === 0 ? "team0_0" : "team0_1", "help"), select);
      });
      wrap.append(pair);
    } else if (question.kind === "disks") {
      const chosen = new Set(question.value || []);
      if (!question.options.length) {
        wrap.append(make("p", "No disk here could be given to Ceph.", "warning"));
      }
      question.options.forEach((option, at) => {
        const label = make("label", null, "switch");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.id = at === 0 ? id : id + "-" + at;
        box.value = option.value;
        box.checked = chosen.has(option.value);
        box.addEventListener("change", () => {
          const ticked = Array.from(
            wrap.querySelectorAll("input[type=checkbox]:checked")
          ).map((item) => item.value);
          commit(ticked);
        });
        label.append(box, " " + option.label);
        wrap.append(label);
        if (option.detail) {
          wrap.append(make("p", option.detail, "help"));
        }
        if (option.warning) {
          wrap.append(make("p", option.warning, "warning"));
        }
      });
    } else if (question.kind === "password") {
      const input = document.createElement("input");
      input.type = "password";
      input.id = id;
      input.autocomplete = "new-password";
      input.placeholder = question.value ? "Set, kept as its hash. Type another to replace it" : "None";
      input.addEventListener("change", () => {
        if (input.value) {
          commit(input.value);
        }
      });
      wrap.append(input);
      if (question.value) {
        const remove = make("button", "Remove it", "secondary");
        remove.type = "button";
        remove.addEventListener("click", () => commit(""));
        wrap.append(remove);
      }
    } else {
      const input = document.createElement("input");
      input.type = question.kind === "number" ? "number" : "text";
      input.id = id;
      input.spellcheck = false;
      input.autocomplete = "off";
      input.value =
        question.kind === "list"
          ? (question.value || []).join(", ")
          : question.value === null
            ? ""
            : String(question.value);
      input.addEventListener("change", () => {
        if (question.kind === "list") {
          commit(input.value.split(/[\s,]+/).filter(Boolean));
        } else if (question.kind === "number") {
          commit(Number(input.value));
        } else {
          commit(input.value.trim());
        }
      });
      wrap.append(input);
    }
    return wrap;
  }

  function renderQuestion(question) {
    const block = make("div", null, "cluster-question");
    if (question.required) {
      block.classList.add("required");
    } else if (question.unsure) {
      block.classList.add("unsure");
    }
    block.append(control(question));
    if (question.help) {
      block.append(make("p", question.help, "help"));
    }
    const settled = question.answered || !question.required;
    const value = question.value;
    if (!settled && value !== null && value !== "" && !(Array.isArray(value) && !value.length)) {
      const keep = make("button", "Keep what is proposed", "secondary");
      keep.type = "button";
      keep.addEventListener("click", () => answer(question, value));
      block.append(keep);
    }
    return block;
  }

  function renderGroup(target, questions) {
    target.replaceChildren();
    Object.keys(SECTIONS).forEach((section) => {
      const inSection = questions.filter((question) => question.section === section);
      if (!inSection.length) {
        return;
      }
      target.append(make("h3", SECTIONS[section]));
      inSection.forEach((question) => target.append(renderQuestion(question)));
    });
  }

  function renderQuestions() {
    const proposal = state.proposal;
    const focused = document.activeElement ? document.activeElement.id : "";
    // Typed since the last answer left, and read before the field is drawn again.
    const typed =
      state.typing && state.typing.id === focused ? state.typing.value : null;

    // The rules speak per machine, and three machines fresh from one ISO
    // draw the same remark three times: said once, naming the three.
    const notes = element("cluster-notes");
    notes.replaceChildren();
    const said = new Map();
    proposal.notes
      .map((note) => ({ level: note.level, message: note.message, host: null }))
      .concat(proposal.findings.filter((finding) => finding.level !== "info"))
      .forEach((item) => {
        const key = item.level + " " + item.message;
        if (!said.has(key)) {
          said.set(key, { level: item.level, message: item.message, hosts: [] });
        }
        if (item.host) {
          said.get(key).hosts.push(item.host);
        }
      });
    said.forEach((item) => {
      const where = item.hosts.length ? " on " + item.hosts.join(", ") : "";
      notes.append(make("li", item.level.toUpperCase() + where + ": " + item.message));
    });
    notes.hidden = notes.childElementCount === 0;

    const open = proposal.questions.filter(
      (question) => question.required && !question.answered
    );
    const errors = proposal.notes.filter((note) => note.level === "error");
    const line = element("cluster-ready");
    if (proposal.ready) {
      line.textContent =
        "The inventory is complete. Every question has a value: change what you know better, or go on.";
      line.className = "state-success";
    } else {
      const parts = [];
      if (open.length) {
        parts.push(open.length + (open.length === 1 ? " question" : " questions") + " to answer");
      }
      if (errors.length) {
        parts.push(errors.length + (errors.length === 1 ? " error" : " errors") + " to settle");
      }
      line.textContent = (parts.join(" and ") || "Not complete yet") + ".";
      line.className = "state-failed";
    }

    const first = proposal.questions.filter((question) => state.prominent.has(question.id));
    const rest = proposal.questions.filter((question) => !state.prominent.has(question.id));
    renderGroup(element("cluster-asked"), first);
    element("cluster-asked-none").hidden = first.length > 0;
    renderGroup(element("cluster-defaults-list"), rest);
    element("cluster-defaults").hidden = rest.length === 0;

    if (focused && element(focused)) {
      element(focused).focus();
      if (typed !== null) {
        state.typing = element(focused);
        state.typing.value = typed;
      }
    }
  }

  // Step 5: the file

  function renderDocument() {
    element("cluster-document").textContent = state.proposal.document;
    const members = state.proposal.machines.map((machine) => machine.name);
    element("cluster-members").textContent = names(
      state.proposal.machines.map((machine) => machine.address)
    );
    element("cluster-open").disabled = !state.hooks.admin();
    element("cluster-open").dataset.members = members.join(",");
  }

  // Moving between the steps, each checked before it is left.

  function refuse(step) {
    if (step === 0) {
      if (!state.scan) {
        return "Look for the machines first.";
      }
      if (state.chosen.length !== MACHINES) {
        return "Choose three machines: a SEAPATH cluster is three.";
      }
      const strangers = outsiders();
      if (strangers.length) {
        return (
          "Choose the machines of this node's cluster: " +
          joined(strangers) +
          (strangers.length === 1 ? " is" : " are") +
          " not one of them."
        );
      }
    }
    if (step === 1) {
      if (!state.wizard) {
        return "The access could not be read.";
      }
      const peers = state.chosen.filter((address) => address !== state.wizard.address);
      const missing = peers.filter((address) => !state.wizard.accepted.includes(address));
      if (missing.length) {
        return "Accept the host keys of " + names(missing) + " first.";
      }
      if (peers.length && !state.wizard.site_key) {
        return "Upload the site key first.";
      }
    }
    if (step === 2) {
      if (!state.survey || state.survey.machines.length !== state.chosen.length) {
        return "Every machine has to be read. Go back and settle what is refused above.";
      }
      if (state.probing) {
        return "The probe is still going.";
      }
    }
    if (step === 3) {
      if (!state.settled) {
        // On its way, or asked for again when it failed.
        if (element("cluster-propose-loading").hidden) {
          propose();
        }
        return "The inventory is being written with your last answer.";
      }
      if (!state.proposal || !state.proposal.document) {
        const error = state.proposal
          ? state.proposal.notes.find((note) => note.level === "error")
          : null;
        return error ? error.message : "There is no inventory to show yet.";
      }
      if (!state.proposal.ready) {
        return "Answer what is marked, or keep what is proposed there, first.";
      }
    }
    return null;
  }

  function show(step) {
    askNothing();
    state.step = step;
    document.querySelectorAll("#cluster-modal .wizard-page").forEach((page) => {
      page.hidden = Number(page.dataset.page) !== step;
    });
    document.querySelectorAll("#cluster-steps li").forEach((item) => {
      const at = Number(item.dataset.step);
      item.className = at === step ? "doing" : at < step ? "done" : "";
    });
    element("cluster-back").disabled = step === 0;
    element("cluster-next").hidden = step === STEPS - 1;
    element("cluster-open").hidden = step !== STEPS - 1;
    showError("");
    if (step === 0 && !state.scan) {
      scan();
    } else if (step === 1) {
      renderAccess();
    } else if (step === 2) {
      survey();
    } else if (step === 3) {
      propose();
    } else if (step === 4) {
      renderDocument();
    }
  }

  element("cluster-next").addEventListener("click", () => {
    const refusal = refuse(state.step);
    if (refusal) {
      showError(refusal);
      return;
    }
    show(state.step + 1);
  });

  element("cluster-back").addEventListener("click", () => {
    if (state.step > 0) {
      show(state.step - 1);
    }
  });

  element("cluster-scan").addEventListener("click", scan);
  element("cluster-extra").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      scan();
    }
  });
  element("cluster-host-keys-accept").addEventListener("click", acceptKeys);
  element("cluster-site-key-file").addEventListener("change", (event) => {
    element("cluster-site-key-go").disabled = !event.target.files.length;
  });
  element("cluster-site-key-go").addEventListener("click", uploadSiteKey);
  element("cluster-site-key-remove").addEventListener("click", removeSiteKey);
  ["cluster-asked", "cluster-defaults-list"].forEach((id) => {
    element(id).addEventListener("input", (event) => {
      state.typing = event.target;
    });
    // Before the listener of the field itself, which sends the answer.
    element(id).addEventListener("change", () => (state.typing = null), true);
  });
  element("cluster-probe-go").addEventListener("click", askProbe);
  element("cluster-probe-yes").addEventListener("click", launchProbe);
  element("cluster-probe-no").addEventListener("click", () => {
    element("cluster-probe-confirm").hidden = true;
  });
  element("cluster-probe-watch").addEventListener("click", () => {
    const id = state.probing || (state.probe && state.probe.run_id);
    if (id) {
      RunWatch.open(id);
    }
  });

  element("cluster-open").addEventListener("click", () => {
    const members = element("cluster-open").dataset.members.split(",");
    element("cluster-modal").hidden = true;
    state.hooks.load(state.proposal.document, members);
  });

  element("cluster-cancel").addEventListener("click", () => {
    element("cluster-modal").hidden = true;
  });

  function open() {
    state.scan = null;
    state.wizard = null;
    state.chosen = [];
    state.survey = null;
    state.surveyed = "";
    state.probe = null;
    state.probing = null;
    state.answers = {};
    state.proposal = null;
    state.settled = false;
    state.typing = null;
    state.prominent = new Set();
    element("cluster-extra").value = "";
    element("cluster-site-key-file").value = "";
    element("cluster-site-key-go").disabled = true;
    element("cluster-probe-confirm").hidden = true;
    document.querySelector("#cluster-found tbody").replaceChildren();
    element("cluster-scan-note").textContent = "";
    element("cluster-modal").hidden = false;
    show(0);
  }

  function attach(hooks) {
    Object.assign(state.hooks, hooks);
  }

  return { attach, open };
})();
