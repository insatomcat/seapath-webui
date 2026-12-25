// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The Backup page: the upstream `backup_restore` role, without its menu.
//
// Three readings and four acts. Where the backups go comes out of the
// inventory. What a full backup would weigh comes out of `rbd du`, and what
// the backup server holds, both read through a cluster member: nothing in
// this container can reach that server, since the SSH trust to it belongs to
// the cluster members, and `rbd du` is too much work for this container's
// half CPU.
//
// The one decision worth stating is what the confirmations say. Each script
// pauses on a `read -r` before it deletes something, and a run answers that
// prompt on purpose so the question is asked here instead. A full backup
// purges the snapshots of every image it exports, which retires the increments
// of the previous backup; a restore replaces a running guest, or the state of
// a running workload, with what a directory on another machine holds. Both windows say so in those words.

(function () {
  let canAct = false;
  let canWrite = false;
  let view = null;
  // The last two readings the staging card compares: the room on the machine
  // and what a full backup would write into it.
  let staged = null;
  let measured = null;
  // The local volume window: the machine it reads, and what it read there.
  let disks = null;
  let nameEdited = false;
  // The connection panel, opened by hand once there is nothing left to fix.
  let connectionOpen = false;
  // The last reading of the connection to the backup server.
  let connection = null;

  function element(id) {
    return document.getElementById(id);
  }

  function showBanner(message) {
    const banner = element("banner");
    banner.textContent = message;
    banner.hidden = !message;
  }

  function clear(node) {
    node.replaceChildren();
    return node;
  }

  function cell(text) {
    const node = document.createElement("td");
    node.textContent = text;
    return node;
  }

  function row(parent, cells) {
    const line = document.createElement("tr");
    cells.forEach((item) => line.append(item));
    parent.append(line);
    return line;
  }

  // Binary multiples, which is what `rbd du` counts in and what a storage
  // figure on the Cluster page is already shown in.
  function size(bytes) {
    if (!bytes) {
      return "0 B";
    }
    const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
      value /= 1024;
      unit += 1;
    }
    return (value >= 100 || unit === 0 ? Math.round(value) : value.toFixed(1)) +
      " " + units[unit];
  }

  // `202603110836` as `2026-03-11 08:36`. The scripts name every file after
  // the minute the backup started, and twelve digits is a string an operator
  // has to decode before deciding whether it is the right one.
  function readable(date) {
    if (!/^[0-9]{12}$/.test(date)) {
      return date;
    }
    return (
      date.slice(0, 4) + "-" + date.slice(4, 6) + "-" + date.slice(6, 8) +
      " " + date.slice(8, 10) + ":" + date.slice(10, 12)
    );
  }

  // Where the backups go

  function renderTarget(payload) {
    const configured = payload.configured;
    element("loading").hidden = true;
    element("target").hidden = !configured;
    element("acts").hidden = !configured || !canAct;
    element("acts-help").hidden = !configured || !canAct;
    element("empty").textContent = payload.note || "";
    element("empty").hidden = !payload.note;

    const lead = element("lead");
    const warnings = payload.warnings || [];
    lead.textContent = warnings.join(" ");
    lead.hidden = warnings.length === 0;

    if (!configured) {
      return;
    }
    const held = settingsByKey(payload);
    element("target-server").textContent = payload.target;
    element("target-filter").textContent =
      (held.include_vm || ".*") +
      (held.exclude_vm ? ", except " + held.exclude_vm : "");
    element("target-staging").textContent =
      held.local_dir + " for a backup, " + held.local_tmp_dir + " for a restore";
    element("target-containers").textContent = containersText(
      payload.containers || []
    );
    // One member runs every backup and answers every reading on this page,
    // so the staging room and the key that matter are that machine's.
    element("target-runner").textContent = payload.runs_on
      ? payload.runs_on + ", the first hypervisor of the cluster by name"
      : "no cluster member";
    if (payload.runs_on) {
      element("estimate-runner").textContent = payload.runs_on;
    }
  }

  // What a backup does with each workload of cluster_containers: the RBD
  // image it writes to is backed up with the guests, under the same filters,
  // with its definition and the container images it runs.
  const LEFT_OUT = {
    filters: "left out by the filters",
    no_rbd: "no RBD image, nothing to back up",
    no_images: "declares no images, so the scripts do not recognise its RBD image",
  };

  function containersText(plans) {
    if (!plans.length) {
      return "none declared in cluster_containers";
    }
    const taken = plans.filter((plan) => plan.backed_up).map((plan) => plan.name);
    const parts = [
      taken.length
        ? taken.join(", ") + ": the RBD image each writes to"
        : "none backed up",
    ];
    Object.keys(LEFT_OUT).forEach((reason) => {
      const names = plans
        .filter((plan) => plan.reason === reason)
        .map((plan) => plan.name);
      if (names.length) {
        parts.push(names.join(", ") + ": " + LEFT_OUT[reason]);
      }
    });
    return parts.join("; ");
  }

  // The member's role backs up the workloads only once it has
  // get_containers.py, which a run of seapath_setup_backup_restore installs.
  function renderContainersTool(tool, host) {
    const node = element("containers-tool");
    const wanted = (view.containers || []).some((plan) => plan.backed_up);
    node.hidden = tool !== false || !wanted;
    node.textContent =
      (host || "The member the backups run on") +
      " has no /usr/local/bin/get_containers.py: its backup_restore role " +
      "predates the backup of container workloads, so a backup taken now " +
      "leaves them out. A run of seapath_setup_backup_restore installs it.";
  }

  function settingsByKey(payload) {
    const held = {};
    (payload.settings || []).forEach((setting) => {
      held[setting.key] = setting.value;
    });
    return held;
  }

  // What a full backup would weigh
  //
  // Asked for rather than read with the page. With no fast-diff map `rbd du`
  // walks every object of the disks it measures, so a panel that fetched it on
  // every visit held the page up and then showed a timeout. It runs on the
  // member the backups run on, for the selected guests' and workloads' images
  // only.
  //
  // A ceiling, and the page says so in those words. The rows `rbd du` answers
  // are deltas between snapshots, so a guest or a workload is worth its images
  // and their snapshots added up, and a block rewritten since a snapshot is counted in
  // both rows. The service bounds the sum by what the disk provisions.

  function renderEstimate(estimate) {
    measured = estimate.error ? null : estimate;
    renderRoom();
    renderPlaces();
    const volumes = estimate.volumes || [];
    element("estimate-error").textContent = estimate.error || "";
    element("estimate-error").hidden = !estimate.error;
    element("estimate-table").hidden = volumes.length === 0;
    const workloads = volumes.filter((volume) => volume.container).length;
    const guests = volumes.length - workloads;
    element("estimate-total").textContent = volumes.length
      ? "at most " + size(estimate.used_bytes) + " over " +
        [
          guests ? guests + " guests" : "",
          workloads ? workloads + " container workloads" : "",
        ].filter(Boolean).join(" and ")
      : "";

    const body = clear(element("estimate-rows"));
    volumes.forEach((volume) => {
      row(body, [
        cell(volume.name + (volume.container ? " (container)" : "")),
        cell(String(volume.images.length)),
        cell(size(volume.used_bytes)),
        cell(size(volume.provisioned_bytes)),
      ]);
    });

    const excluded = estimate.excluded || [];
    element("estimate-excluded").textContent =
      (excluded.length ? "Left out by the filters: " + excluded.join(", ") : "") +
      (estimate.containers_tool === false
        ? (excluded.length ? ". " : "") +
          "No container workload counted: the backup_restore role on that " +
          "machine predates their backup."
        : "");
  }

  async function measure() {
    const button = element("estimate-go");
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    element("estimate-loading").hidden = false;
    element("estimate-error").hidden = true;
    try {
      renderEstimate(await API.get("/backup/estimate"));
    } catch (failure) {
      const error = element("estimate-error");
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      element("estimate-loading").hidden = true;
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }

  // The staging directories
  //
  // Read on the member the backups run on, since that is where a full backup
  // writes a qcow2 of every guest before sending anything. The root file
  // system of a machine installed from the ISO is a few tens of gigabytes, so
  // the room is the finding, and the estimate, once measured, is what it is
  // held against.

  const PURPOSES = { backup: "a full backup", restore: "a restore" };

  function renderStaging(reading) {
    staged = reading;
    renderContainersTool(reading.containers_tool, reading.host);
    element("staging-host").textContent = reading.host || "the cluster";
    element("staging-when").textContent = reading.read_at
      ? "read " + whenRead(reading.read_at)
      : "";
    element("staging-note").textContent = reading.note || "";
    element("staging-note").hidden = !reading.note;

    const directories = reading.directories || [];
    element("staging-table").hidden = directories.length === 0;
    const body = clear(element("staging-rows"));
    directories.forEach((item) => {
      const state = document.createElement("td");
      const badge = document.createElement("span");
      // The restore directory is absent between restores, which is its
      // ordinary state rather than a fault: the restore creates it and
      // empties it. Only the backup directory missing needs a run.
      const idle = !item.exists && item.purpose === "restore";
      badge.className = RunStream.stateClass(
        item.exists ? "success" : idle ? "cancelled" : "failed"
      );
      badge.textContent = item.exists
        ? "present"
        : idle
          ? "created by a restore"
          : "missing";
      state.append(badge);
      row(body, [
        cell(item.path),
        cell(PURPOSES[item.purpose] || item.purpose),
        state,
        cell(
          item.mountpoint
            ? item.mountpoint +
                (item.exists ? "" : " (where it would be created)")
            : "unknown"
        ),
        cell(
          item.free_bytes === null || item.free_bytes === undefined
            ? "unknown"
            : size(item.free_bytes) + " of " + size(item.size_bytes)
        ),
      ]);
    });

    const missing = directories.some(
      (item) => !item.exists && item.purpose === "backup"
    );
    element("staging-create").hidden = !missing;
    element("staging-help").hidden = !canWrite || !missing;

    element("staging-acts").hidden = !canWrite || !reading.host;
    renderPlaces();
    renderRoom();
  }

  // Where the staging can go: every local file system mounted on the member,
  // the one holding the staging now first, then the most room. A volume the
  // inventory declares but that is not mounted is listed without a choice:
  // the directories would be created on the file system below it, and the
  // role would then refuse to mount over a directory that is not empty.
  function renderPlaces() {
    const reading = staged || {};
    const backup = (reading.directories || []).find(
      (item) => item.purpose === "backup"
    );
    const places = (reading.volumes || []).slice();
    const holds = (place) =>
      backup && backup.path.startsWith(place.mountpoint.replace(/\/$/, "") + "/");
    // Where the staging is now, when that is a file system the list leaves
    // out, which on a machine from the ISO is the root: it is what every
    // other row is compared with.
    if (
      backup &&
      backup.mountpoint &&
      typeof backup.free_bytes === "number" &&
      !places.some((place) => place.mountpoint === backup.mountpoint)
    ) {
      places.push({
        mountpoint: backup.mountpoint,
        mounted: true,
        device: backup.mountpoint === "/" ? "the root file system" : "",
        free_bytes: backup.free_bytes,
        size_bytes: backup.size_bytes,
        current: true,
      });
    }
    places.forEach((place) => {
      place.current = place.current || holds(place);
    });
    places.sort(
      (a, b) =>
        Number(b.current) - Number(a.current) ||
        (b.free_bytes || 0) - (a.free_bytes || 0)
    );

    element("places").hidden = !reading.host || places.length === 0;
    const body = clear(element("places-rows"));
    places.forEach((place) => {
      const room = document.createElement("td");
      const known = typeof place.free_bytes === "number";
      room.textContent = known
        ? size(place.free_bytes) +
          (place.size_bytes ? " of " + size(place.size_bytes) : "")
        : place.mounted
          ? "unknown"
          : "not mounted";
      const verdict = document.createElement("td");
      if (!known) {
        verdict.textContent = "";
      } else if (!measured) {
        verdict.textContent = "measure the estimate to know";
        verdict.className = "pane-foot-note";
      } else {
        const badge = document.createElement("span");
        const fits = place.free_bytes >= measured.used_bytes;
        badge.className = RunStream.stateClass(fits ? "success" : "failed");
        badge.textContent = fits ? "fits" : "does not fit";
        verdict.append(badge);
      }
      const acts = document.createElement("td");
      acts.className = "acts";
      if (place.current) {
        const here = document.createElement("span");
        here.className = "pane-foot-note";
        here.textContent = "the staging is here";
        acts.append(here);
      } else if (canWrite && place.mounted) {
        const use = document.createElement("button");
        use.type = "button";
        use.className = "secondary";
        use.textContent = "Use it";
        use.addEventListener("click", () => confirmStageOn(place));
        acts.append(use);
      }
      row(body, [
        cell(place.mountpoint),
        cell(
          place.device ||
            (place.mounted ? "" : "declared in the inventory, not mounted")
        ),
        room,
        verdict,
        acts,
      ]);
    });
    element("places-help").textContent =
      "The local file systems mounted on " + reading.host + ", where the " +
      "backups run. A file system mounted from Ceph, such as an RBD image " +
      "under /mnt/rbd, is not room on the machine and is not listed. None " +
      "has enough room? Give them a volume of their own below.";
  }

  // The two staging directories under a chosen file system, in one window:
  // the ordinary settings commit, with every other setting as the inventory
  // holds it, then the run that creates the directories there.
  function confirmStageOn(place) {
    const root = place.mountpoint.replace(/\/$/, "");
    const local = root + "/seapath-backup/";
    const restore = root + "/seapath-restore/";
    const before = settingsByKey(view);
    confirm({
      title: "Stage the backups on " + place.mountpoint,
      body:
        "Commits backup_restore_local_dir " + local + " and " +
        "backup_restore_local_tmp_dir " + restore + " on cluster_machines, " +
        "then runs seapath_setup_backup_restore on every cluster member, " +
        "which creates both directories, readable by root only, and renders " +
        "/etc/backup-restore.conf. No service restarts, and no guest " +
        "or container is touched.",
      note:
        place.mountpoint + " is " + staged.host + "'s, where the backups " +
        "run. On a member without it the directories are created on the " +
        "file system below, which only matters if the backups move there. " +
        (before.local_dir
          ? before.local_dir + " is left as it is, with whatever it holds."
          : ""),
      label: "Stage them there",
      act: async () => {
        const payload = {};
        (view.settings || []).forEach((setting) => {
          payload[setting.key] = setting.value || "";
        });
        payload.local_dir = local;
        payload.local_tmp_dir = restore;
        await API.put(
          "/backup/settings",
          payload,
          view.commit ? { "If-Match": view.commit } : undefined
        );
        // Drawn again before the run, so a run refused here leaves the page
        // on the commit that landed, and trying again does not send the one
        // before it.
        await refresh(true);
        const started = await API.post("/runs", {
          playbook: "seapath_setup_backup_restore",
        });
        RunWatch.open(started.run_id, () => refresh(true));
      },
    });
  }

  // Whether a full backup fits, in one sentence per file system it fills.
  // Returns the sentence and whether anything is known not to fit, which is
  // what the confirmation of a full backup repeats.
  function fit() {
    const backup = ((staged && staged.directories) || []).find(
      (item) => item.purpose === "backup"
    );
    const space = connection && connection.space;
    const places = [];
    if (backup && typeof backup.free_bytes === "number") {
      places.push({
        where: "the staging directory on " + staged.host,
        free: backup.free_bytes,
      });
    }
    if (space && typeof space.free_bytes === "number") {
      places.push({
        where: space.directory + " on the backup server",
        free: space.free_bytes,
      });
    }
    if (!places.length) {
      return { text: "", short: false };
    }
    if (!measured) {
      return {
        text:
          places.map((place) => size(place.free) + " free in " + place.where).join(
            ", "
          ) +
          ". Measure the estimated volume below to know whether a full backup " +
          "fits.",
        short: false,
      };
    }
    const needed = measured.used_bytes;
    const short = places.filter((place) => place.free < needed);
    return {
      text:
        "A full backup of the selected guests and workloads writes up to " +
        size(needed) +
        ". " +
        places
          .map(
            (place) =>
              (place.free < needed ? "It does not fit in " : "It fits in ") +
              place.where + ", " + size(place.free) + " free."
          )
          .join(" "),
      short: short.length > 0,
    };
  }

  function renderFit() {
    const answer = fit();
    const node = element("fit");
    node.textContent = answer.text;
    node.className = answer.short ? "warning" : "help";
    node.hidden = !answer.text;
  }

  function renderRoom() {
    renderFit();
    const note = element("staging-room");
    const backup = ((staged && staged.directories) || []).find(
      (item) => item.purpose === "backup"
    );
    let text = "";
    if (backup && typeof backup.free_bytes === "number") {
      const where =
        backup.mountpoint === "/"
          ? "the root file system"
          : "the file system mounted on " + backup.mountpoint;
      // Whether it fits is said once, above the button that takes the
      // backup. What this card adds is where the room comes from.
      if (backup.mountpoint === "/") {
        text =
          backup.path + " is on " + where + ", with " +
          size(backup.free_bytes) + " free. A full backup writes a qcow2 " +
          "of every selected guest and workload there, and the container " +
          "images, before sending anything, so a " +
          "volume of its own is usually what it needs.";
      }
    }
    note.textContent = text;
    note.hidden = !text;
  }

  async function readStaging() {
    const button = element("staging-read");
    button.disabled = true;
    element("staging-loading").hidden = false;
    try {
      renderStaging(await API.get("/backup/staging"));
    } catch (failure) {
      renderStaging({ note: failure.message, directories: [] });
    } finally {
      element("staging-loading").hidden = true;
      button.disabled = false;
    }
  }

  function confirmCreateStaging() {
    const missing = ((staged && staged.directories) || [])
      .filter((item) => !item.exists)
      .map((item) => item.path);
    confirm({
      title: "Create the staging directories",
      body:
        "Runs seapath_setup_backup_restore on every cluster member. It creates " +
        missing.join(" and ") + ", readable by root only, installs the " +
        "backup scripts and renders /etc/backup-restore.conf from the " +
        "inventory. No service restarts, and no guest or container is " +
        "touched.",
      note:
        "The directories are created on the file system that holds them " +
        "today. If that is the root file system and a full backup needs " +
        "more room than it has, give them a volume of their own first.",
      label: "Create them",
      act: async () => {
        const started = await API.post("/runs", {
          playbook: "seapath_setup_backup_restore",
        });
        RunWatch.open(started.run_id, readStaging);
      },
    });
  }

  // A local volume
  //
  // A run of `configure_local_storage` on that machine alone, given the one
  // volume, with nothing written to the inventory (D58). The window reads the
  // disks first, offers only those the role would accept, and says in its
  // last sentence which disk is about to be partitioned.

  async function openVolume() {
    element("volume").hidden = false;
    element("volume-error").hidden = true;
    await readVolume(staged && staged.host);
  }

  // The machine is chosen in this window and each choice is a reading over SSH,
  // so only the last one asked for is drawn: the disk that is about to be
  // partitioned is on the machine the operator chose.
  let volumeReading = null;

  async function readVolume(host) {
    const asked = {};
    volumeReading = asked;
    element("volume-loading").hidden = false;
    element("volume-form").hidden = true;
    element("volume-go").disabled = true;
    try {
      const path = "/storage/local" + (host ? "?host=" + encodeURIComponent(host) : "");
      const reading = await API.get(path);
      if (volumeReading !== asked) {
        return;
      }
      renderVolume(reading);
    } catch (failure) {
      if (volumeReading !== asked) {
        return;
      }
      renderVolume({ note: failure.message, disks: [], hosts: [] });
    }
    element("volume-loading").hidden = true;
  }

  function renderVolume(reading) {
    disks = reading;
    const hosts = clear(element("volume-host"));
    (reading.hosts || []).forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent =
        name + (view && name === view.runs_on ? ", where the backups run" : "");
      hosts.append(option);
    });
    hosts.value = reading.host || "";

    element("volume-note").textContent = reading.note || "";
    element("volume-note").hidden = !reading.note;

    const declared = reading.declared || [];
    element("volume-declared-block").hidden = declared.length === 0;
    const entries = clear(element("volume-declared"));
    declared.forEach((volume) => {
      const state = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = RunStream.stateClass(
        { mounted: "success", blocked: "failed", created: "interrupted" }[
          volume.state
        ] || "cancelled"
      );
      badge.textContent =
        {
          mounted: "mounted",
          blocked: "refused by the role",
          created: "not mounted",
          pending: "to create",
        }[volume.state] || "unknown";
      state.append(badge);
      if (volume.detail) {
        const why = document.createElement("div");
        why.className = "pane-foot-note";
        why.textContent = volume.detail;
        state.append(why);
      }
      const acts = document.createElement("td");
      acts.className = "acts";
      const forget = document.createElement("button");
      forget.type = "button";
      forget.className = "secondary";
      forget.textContent = "Remove";
      forget.title = "Remove this entry from the inventory";
      forget.addEventListener("click", () => forgetVolume(volume, forget));
      acts.append(forget);
      row(entries, [
        cell(volume.mountpoint),
        cell(
          volume.name + ", " +
          (volume.lvm_vg ? "LVM " + volume.lvm_vg + "/" + volume.lvm_lv : "direct")
        ),
        state,
        acts,
      ]);
    });
    // Entries the inventory still declares, written by a site or by an
    // earlier version of this page. A volume created here does not depend on
    // them, since its run is given its own volume; a convergence of
    // seapath_setup_local_storage from the Deployment page still applies them
    // in order and fails the machine on the first one the role refuses.
    const blocked = declared.filter((volume) => volume.state === "blocked");
    element("volume-blocked").textContent = blocked.length
      ? "A run of seapath_setup_local_storage from the Deployment page " +
        "applies these entries in order and fails " + reading.host +
        " at " + blocked.map((volume) => volume.mountpoint).join(" and ") +
        ". Removing an entry changes the inventory only: the role never " +
        "removes what exists on the disk."
      : "";
    element("volume-blocked").hidden = !blocked.length;

    const body = clear(element("volume-disks"));
    const usable = (reading.disks || []).filter((disk) => disk.usable);
    // The system disk first: on a machine from the ISO it is where the room
    // is, and it is the case this window was written for.
    const preferred =
      usable.find((disk) => disk.system) || usable[0] || null;
    (reading.disks || []).forEach((disk) => {
      const pick = document.createElement("td");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "volume-disk";
      radio.value = disk.path;
      radio.disabled = !disk.usable;
      radio.checked = disk === preferred;
      radio.setAttribute("aria-label", disk.path);
      radio.addEventListener("change", summarise);
      pick.append(radio);
      const notes = [];
      if (disk.system) {
        notes.push("holds the running system");
      }
      if (disk.reason) {
        notes.push(disk.reason);
      }
      row(body, [
        pick,
        cell(disk.path + (disk.model ? " (" + disk.model + ")" : "")),
        cell(size(disk.size_bytes)),
        cell(disk.usable ? size(disk.free_bytes) : "none usable"),
        cell(notes.join(". ")),
      ]);
    });

    const groups = clear(element("volume-vg"));
    const fresh = document.createElement("option");
    fresh.value = "";
    fresh.textContent = "A new group";
    groups.append(fresh);
    (reading.volume_groups || []).forEach((group) => {
      const option = document.createElement("option");
      option.value = group.name;
      option.textContent =
        group.name + ", " + size(group.free_bytes) + " free of " +
        size(group.size_bytes);
      groups.append(option);
    });

    // A mount point nothing on this machine uses or declares yet: /data, then
    // /data2.
    const taken = new Set([
      ...declared.map((volume) => volume.mountpoint),
      ...(reading.mounts || []),
    ]);
    const mountpoint = element("volume-mountpoint");
    let count = 1;
    mountpoint.value = "/data";
    while (taken.has(mountpoint.value.trim())) {
      count += 1;
      mountpoint.value = "/data" + count;
    }

    element("volume-form").hidden = !preferred;
    summarise();
  }

  function choice(name) {
    const checked = document.querySelector('input[name="' + name + '"]:checked');
    return checked ? checked.value : "";
  }

  // What the window would write, or null when it cannot write anything yet.
  function volumeEntry() {
    const disk = choice("volume-disk");
    if (!disk) {
      return null;
    }
    const lvm = choice("volume-layout") === "lvm";
    const group = element("volume-vg").value;
    const gib = parseInt(element("volume-gib").value, 10);
    return {
      name: element("volume-name").value.trim(),
      disk,
      mountpoint: element("volume-mountpoint").value.trim(),
      size: choice("volume-size") === "some" && gib > 0 ? gib + "G" : "100%",
      fstype: element("volume-fstype").value,
      lvm_vg: lvm ? group || element("volume-vg-name").value.trim() : "",
      lvm_lv: lvm ? element("volume-lv").value.trim() : "",
    };
  }

  function summarise() {
    const lvm = choice("volume-layout") === "lvm";
    element("volume-lvm").hidden = !lvm;
    const group = element("volume-vg").value;
    element("volume-vg-name").hidden = !lvm || Boolean(group);
    element("volume-vg-name-label").hidden = !lvm || Boolean(group);
    element("volume-vg-help").textContent = group
      ? "The new partition joins " + group + " as another PV, and its other " +
        "PVs stay where they are. A logical volume of all the free space " +
        "then takes what the group already had free as well."
      : "A group of its own, holding the new partition alone.";
    if (!nameEdited) {
      const last = element("volume-mountpoint").value.trim().split("/").pop();
      element("volume-name").value = last || "data";
    }

    const entry = volumeEntry();
    const summary = element("volume-summary");
    element("volume-go").disabled = !entry;
    if (!entry) {
      summary.hidden = true;
      return;
    }
    const disk = (disks.disks || []).find((item) => item.path === entry.disk);
    const free = size(disk ? disk.free_bytes : 0) + " free after its last partition";
    summary.textContent =
      "Runs configure_local_storage on " + disks.host + " alone, which " +
      "partitions " + entry.disk +
      (disk && disk.system ? ", the disk the system runs from," : "") +
      " with " +
      (entry.size === "100%" ? "all of the " + free : entry.size + "iB of the " + free) +
      ", " +
      (entry.lvm_vg
        ? "makes it a PV of " + entry.lvm_vg + " with a logical volume " + entry.lvm_lv + ", "
        : "") +
      "formats it " + entry.fstype + " and mounts it on " + entry.mountpoint +
      " by UUID. The partitions already there are neither moved nor " +
      "resized, and nothing is written to the inventory.";
    summary.hidden = false;
  }

  // The entry only. The role never removes a partition, a file system or a
  // mount, so the machine is left exactly as it is, and later runs stop
  // applying the entry.
  async function forgetVolume(volume, button) {
    const error = element("volume-error");
    error.hidden = true;
    button.disabled = true;
    try {
      await API.del(
        "/storage/local/" + encodeURIComponent(disks.host) + "/volumes/" +
          encodeURIComponent(volume.name)
      );
      await readVolume(disks.host);
      await refresh(true);
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      button.disabled = false;
    }
  }

  async function createVolume() {
    const go = element("volume-go");
    const error = element("volume-error");
    const entry = volumeEntry();
    error.hidden = true;
    go.disabled = true;
    go.setAttribute("aria-busy", "true");
    try {
      const started = await Chrome.answering(["volume-cancel"], () =>
        API.post(
          "/storage/local/" + encodeURIComponent(disks.host) + "/volumes",
          entry
        )
      );
      element("volume").hidden = true;
      RunWatch.open(started.run_id, () => refresh(true));
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      go.disabled = false;
    } finally {
      go.removeAttribute("aria-busy");
    }
  }

  // The connection to the backup server
  //
  // Three steps, and the card offers whichever comes next. A dedicated key is
  // a commit of the server's confirmed host key, the key path and a shell
  // using it; the role then generates the key on every member; and the keys
  // reach the server with a password typed once. Every member is then asked
  // to connect the way a backup does.

  function renderConnection(reading) {
    connection = reading;
    element("connection-when").textContent = reading.read_at
      ? "checked " + whenRead(reading.read_at)
      : "";
    element("connection-note").textContent = reading.note || "";
    element("connection-note").hidden = !reading.note;

    const members = reading.members || [];
    element("connection-facts").hidden = !reading.server;
    element("connection-hostkey").textContent = (reading.host_keys || []).length
      ? reading.host_keys
          .map((key) => key.key_type + " " + key.fingerprint)
          .join(", ") + ", confirmed in the inventory"
      : "not confirmed: the members accept whatever answers only if their " +
        "known_hosts already holds it";
    element("connection-key").textContent = reading.key_path
      ? reading.key_path +
        (reading.uses_key
          ? ", which the remote shell uses"
          : ", which the remote shell does not name yet")
      : "root's default key on each member";
    const space = reading.space;
    element("connection-space").textContent = !space
      ? "unknown until a member reaches the server"
      : typeof space.free_bytes === "number"
        ? size(space.free_bytes) + " of " + size(space.size_bytes) + " in " +
          space.directory + ", on " + space.mountpoint + ", read from " +
          space.read_from + missingText(space)
        : space.directory + " could not be measured from " + space.read_from +
          ": " + space.note;
    renderFit();

    element("connection-table").hidden = members.length === 0;
    const body = clear(element("connection-rows"));
    members.forEach((member) => {
      const reach = document.createElement("td");
      const badge = document.createElement("span");
      const state =
        member.reaches === true
          ? "success"
          : member.reaches === false
            ? "failed"
            : "interrupted";
      badge.className = RunStream.stateClass(state);
      badge.textContent =
        member.reaches === true ? "yes" : member.reaches === false ? "no" : "unknown";
      reach.append(badge);
      if (member.message) {
        const why = document.createElement("span");
        why.className = "pane-foot-note";
        why.textContent = " " + member.message;
        reach.append(why);
      }
      row(body, [
        cell(member.host),
        cell(
          member.key
            ? member.key.split(" ")[0] + " " + member.key.split(" ")[2]
            : reading.key_path
              ? "not generated yet"
              : "root's default key"
        ),
        reach,
      ]);
    });

    const dedicated = Boolean(reading.key_path && (reading.host_keys || []).length);
    const keyless = members.some((member) => member.reaches !== null && !member.key);
    const refused = members.some((member) => member.reaches === false);
    const prepare = !dedicated || !reading.uses_key;
    const generate = dedicated && keyless;
    const install =
      dedicated && refused && members.some((member) => member.key);
    // Once everything reaches the server the panel is only open because it was
    // asked for, and what it then offers is the first step again: the
    // server's host key read and confirmed, for a server that was reinstalled
    // or moved.
    const again = !prepare && !generate && !install;
    element("connection-prepare").hidden = !prepare && !again;
    element("connection-prepare").textContent = again
      ? "Confirm the server's host key again"
      : "Use a dedicated key";
    element("connection-generate").hidden = !generate;
    element("connection-install").hidden = !install;
    element("connection-acts").hidden = !canWrite || !reading.server;

    // Every member through and nothing left to offer: the panel has done its
    // job, and what it found is one line in the card above. It comes back the
    // first time a reading finds something to do, a directory on the server
    // no backup could land in included.
    const settled =
      !reading.note &&
      members.length > 0 &&
      members.every((member) => member.reaches === true) &&
      !(space && space.missing > 1) &&
      !(prepare || generate || install);
    element("connection-card").hidden =
      !view || !view.configured || (settled && !connectionOpen);
    element("target-connection-label").hidden = !settled;
    element("target-connection").hidden = !settled;
    element("connection-toggle").textContent = connectionOpen
      ? "Hide the details"
      : "Details and keys";
    element("target-connection-text").textContent = settled
      ? (members.length === 1
          ? members[0].host + " reaches the server"
          : "all " + members.length + " members reach the server") +
        (space && typeof space.free_bytes === "number"
          ? ", " + size(space.free_bytes) + " free in " + space.directory +
            (space.missing === 1
              ? ", which the first backup creates"
              : space.missing > 1
                ? ", which does not exist and which a backup cannot create"
                : "")
          : "") +
        (reading.read_at ? ", checked " + whenRead(reading.read_at) : "")
      : "";

    const help = element("connection-help");
    help.textContent = prepare
      ? "The backups are pushed by root on the member that runs them, with no " +
        "password. A key of their own, generated by the backup_restore role, " +
        "can be revoked on the server without touching anything else root " +
        "trusts."
      : generate
        ? "The inventory names the key, and some members do not have it yet. " +
          "Generating it is a run of seapath_setup_backup_restore, which " +
          "creates it once on every member and never replaces it."
        : install
          ? "Installing the keys is what ssh-copy-id does, for every member at " +
            "once: one connection to " + reading.server + " with its password, " +
            "and each member's public key appended to authorized_keys there."
          : "Every member reaches the server. Confirming its host key again " +
            "is for a server that was reinstalled or moved. The role " +
            "generates each member's backup key once and never replaces it, " +
            "since the server trusts it, so a key is not changed from here.";
    help.hidden = !canWrite || !help.textContent;
  }

  // The backups end in `rsync`, which creates the directory they land in
  // but not its parent: one missing level is the first backup's to make, and
  // more fails every backup at the very end, after the hour of export.
  function missingText(space) {
    if (space.missing === 1) {
      return ". It is not there yet, and the first backup creates it.";
    }
    if (space.missing > 1) {
      return (
        ". It is not there, nor is its parent, and rsync creates only the " +
        "last directory: a backup would fail once everything is exported. " +
        "Create it on the server."
      );
    }
    return "";
  }

  async function readConnection() {
    const button = element("connection-read");
    button.disabled = true;
    element("connection-loading").hidden = false;
    try {
      renderConnection(await API.get("/backup/connection"));
    } catch (failure) {
      renderConnection({ note: failure.message, members: [] });
    } finally {
      element("connection-loading").hidden = true;
      button.disabled = false;
    }
  }

  async function openTrust() {
    element("trust").hidden = false;
    element("trust-error").hidden = true;
    element("trust-compare").hidden = true;
    element("trust-go").disabled = true;
    const list = clear(element("trust-keys"));
    element("trust-loading").hidden = false;
    try {
      const keys = await API.post("/backup/connection/scan");
      clear(list);
      const host = connection.server.split("@").pop();
      element("trust-compare").textContent =
        host + " answered with the keys below. Compare each fingerprint with " +
        "what the server itself prints for `ssh-keygen -lf " +
        "/etc/ssh/ssh_host_ed25519_key.pub` before trusting it: a key read " +
        "over the network comes from whoever answered.";
      element("trust-compare").hidden = false;
      keys.forEach((key) => {
        const label = document.createElement("label");
        label.className = "switch";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = true;
        box.value = key.line;
        box.addEventListener("change", () => {
          element("trust-go").disabled = !list.querySelector("input:checked");
        });
        const text = document.createElement("code");
        text.textContent = key.key_type + " " + key.fingerprint;
        label.append(box, text);
        list.append(label);
      });
      element("trust-go").disabled = keys.length === 0;
    } catch (failure) {
      element("trust-error").textContent = failure.message;
      element("trust-error").hidden = false;
    } finally {
      element("trust-loading").hidden = true;
    }
  }

  async function trustServer() {
    const go = element("trust-go");
    const error = element("trust-error");
    const lines = Array.from(
      element("trust-keys").querySelectorAll("input:checked")
    ).map((box) => box.value);
    go.disabled = true;
    go.setAttribute("aria-busy", "true");
    error.hidden = true;
    try {
      const started = await Chrome.answering(["trust-cancel"], async () => {
        await API.put(
          "/backup/connection/key",
          { host_keys: lines },
          view.commit ? { "If-Match": view.commit } : undefined
        );
        return API.post("/runs", { playbook: "seapath_setup_backup_restore" });
      });
      element("trust").hidden = true;
      RunWatch.open(started.run_id, () => refresh(true));
      await refresh(true);
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      go.disabled = false;
    } finally {
      go.removeAttribute("aria-busy");
    }
  }

  function confirmGenerate() {
    confirm({
      title: "Generate the backup keys",
      body:
        "Runs seapath_setup_backup_restore on every cluster member. Where a " +
        "member has no key at " + connection.key_path + " yet, the role " +
        "generates one; an existing key is never replaced, since the server " +
        "trusts it. It also renders /etc/backup-restore.conf and trusts the " +
        "server's host key. No service restarts, and no guest or container " +
        "is touched.",
      label: "Generate them",
      act: async () => {
        const started = await API.post("/runs", {
          playbook: "seapath_setup_backup_restore",
        });
        RunWatch.open(started.run_id, readConnection);
      },
    });
  }

  function openInstall() {
    const server = connection.server;
    const user = server.includes("@") ? server.split("@")[0] : "the account";
    const keys = (connection.members || []).filter((member) => member.key);
    element("install-what").textContent =
      "Appends the backup key of " +
      keys.map((member) => member.host).join(", ") +
      " to ~/.ssh/authorized_keys of " + server + ". A key already there is " +
      "left alone and nothing is removed.";
    element("install-label").textContent =
      "Password of " + user + " on " + server.split("@").pop();
    element("install-password").value = "";
    element("install-error").hidden = true;
    element("install").hidden = false;
    element("install-password").focus();
  }

  async function installKeys() {
    const go = element("install-go");
    const error = element("install-error");
    const password = element("install-password");
    go.disabled = true;
    go.setAttribute("aria-busy", "true");
    error.hidden = true;
    try {
      const answer = await Chrome.answering(["install-cancel"], () =>
        API.post("/backup/connection/install", { password: password.value })
      );
      password.value = "";
      element("install").hidden = true;
      renderConnection(answer);
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      go.disabled = false;
      go.removeAttribute("aria-busy");
    }
  }

  // What the server holds, and a restore out of it
  //
  // One window. The list is its first face, and choosing a row turns it into
  // the confirmation of that restore, so the operator never loses the list
  // they chose from and going back does not ask the server again.

  function renderCatalogue(catalogue) {
    const backups = catalogue.backups || [];
    element("catalogue-note").textContent = catalogue.note || "";
    element("catalogue-note").hidden = !catalogue.note;
    element("catalogue-table").hidden = backups.length === 0;
    element("catalogue-when").textContent = catalogue.read_at
      ? "Read from " + catalogue.read_from + ", " + whenRead(catalogue.read_at)
      : "";
    element("catalogue-when").hidden = !catalogue.read_at;

    const body = clear(element("catalogue-rows"));
    backups.forEach((backup) => {
      (backup.guests || []).forEach((guest) => {
        const dates = guest.dates || [];
        row(body, [
          cell(readable(backup.date)),
          cell(guest.guest),
          cell(String(guest.disks)),
          cell(
            dates.length
              ? readable(dates[0]) +
                  (dates.length > 1
                    ? " to " + readable(dates[dates.length - 1])
                    : "")
              : "no libvirt XML"
          ),
          restoreCell(backup, guest, guest.guest, false),
        ]);
      });
      // A container workload's state is its one RBD image, and it can be
      // restored to every date whose metadata is there, provided the image
      // of the full backup they replay onto is there too.
      (backup.containers || []).forEach((container) => {
        const dates = container.dates || [];
        row(body, [
          cell(readable(backup.date)),
          cell(container.name + " (container)"),
          cell("1"),
          cell(
            dates.length
              ? readable(dates[0]) +
                  (dates.length > 1
                    ? " to " + readable(dates[dates.length - 1])
                    : "")
              : "no image of the full backup"
          ),
          restoreCell(backup, container, container.name, true),
        ]);
      });
    });
  }

  // An ISO timestamp the run record carries, shown to the minute like every
  // other date on this page.
  function whenRead(iso) {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) {
      return iso;
    }
    return at.toLocaleString();
  }

  function restoreCell(backup, item, name, container) {
    const node = document.createElement("td");
    node.className = "acts";
    if (!canWrite || !(item.dates || []).length) {
      return node;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.textContent = "Restore";
    button.addEventListener("click", () =>
      showRestore(backup, { name, dates: item.dates, container })
    );
    node.append(button);
    return node;
  }

  // The confirmations

  function confirm({ title, body, note, label, act }) {
    element("confirm-title").textContent = title;
    element("confirm-disruption").textContent = body;
    element("confirm-note").textContent = note || "";
    element("confirm-note").hidden = !note;
    element("confirm-error").hidden = true;

    const go = element("confirm-go");
    go.textContent = label;
    go.disabled = false;
    go.onclick = async () => {
      go.disabled = true;
      go.setAttribute("aria-busy", "true");
      try {
        await Chrome.answering(["confirm-cancel"], act);
        element("confirm").hidden = true;
      } catch (failure) {
        const error = element("confirm-error");
        error.textContent = failure.message;
        error.hidden = false;
        go.disabled = false;
      } finally {
        go.removeAttribute("aria-busy");
      }
    };
    element("confirm").hidden = false;
  }

  function confirmFull() {
    const room = fit();
    confirm({
      title: "Back up every guest and container workload, in full",
      body:
        "Exports from Ceph, as qcow2, the disks of every selected guest and " +
        "the RBD image of every selected container workload, with their " +
        "metadata and the container images the workloads run, and sends them " +
        "to " + view.target + ". The guests and the workloads keep running " +
        "throughout. Expect an hour or more on a cluster holding a dozen of " +
        "them, and the cluster takes no other run until it ends." +
        (room.text ? " " + room.text : ""),
      note:
        "Before it exports the image of a guest it removes every snapshot " +
        "that image carries, with `rbd snap purge`; on the image of a " +
        "workload, only the snapshots of previous backups, the ones taken " +
        "before a new version staying. It then takes the base snapshot this " +
        "backup and the increments after it are made against. The increments " +
        "of the previous full backup can no longer be applied afterwards. It " +
        "also empties the staging directory on the machine, which is where " +
        "the previous full backup was kept.",
      label: "Back it all up",
      act: async () => {
        RunWatch.open((await API.post("/backup/full")).run_id);
      },
    });
  }

  function confirmIncremental() {
    confirm({
      title: "Back up what changed",
      body:
        "Exports what each image changed since its latest snapshot, as an RBD " +
        "diff beside the full backup it belongs to, and sends the directory " +
        "to " + view.target + " again, with the metadata of every guest and " +
        "workload and the container images a new version brought. The " +
        "guests and the workloads keep running.",
      note:
        "A disk or a workload added since the last full backup has no " +
        "snapshot to diff " +
        "against. It is skipped with a warning in the log and stays out of " +
        "every incremental backup until a new full one is taken.",
      label: "Back up the changes",
      act: async () => {
        RunWatch.open((await API.post("/backup/incremental")).run_id);
      },
    });
  }

  // Whether cluster_containers declares the workload now. One it does not is
  // declared again from the definition its backup holds, and deployed.
  function declared(name) {
    return ((view && view.containers) || []).some((plan) => plan.name === name);
  }

  // `item` is a guest or a container workload: its name, the dates it can be
  // restored to, and which of the two it is.
  function showRestore(backup, item) {
    if (item.container && !declared(item.name)) {
      element("restore-title").textContent =
        "Restore " + item.name + " from " + readable(backup.date) +
        " and deploy it again";
      element("restore-disruption").textContent =
        item.name + " is not declared in cluster_containers. Its entry and " +
        "the files it names are read from the backup, as they were on the " +
        "chosen date, and committed to the inventory. The run then recreates " +
        "its RBD image from the backup, brings back the image archives the " +
        "artefacts lack from the images the backup saved, and runs " +
        "deploy_containers_cluster, which puts its images and quadlets on " +
        "every hypervisor, creates its Pacemaker resource on the restored " +
        "image and starts it.";
      element("restore-note").textContent =
        "A backup taken before deploy_containers_cluster recorded the " +
        "definition of its workloads holds none, and is refused: declare the " +
        "workload first, and the restore brings back its state. A restore " +
        "that fails ends the run before anything is deployed. The restore " +
        "staging directory on the machine is emptied first.";
    } else if (item.container) {
      element("restore-title").textContent =
        "Restore the state of " + item.name + " from " + readable(backup.date);
      element("restore-disruption").textContent =
        "Stops the container workload " + item.name + ", puts its RBD image " +
        "aside, recreates the image from the backup and starts the workload " +
        "again, unless it was stopped already. Its quadlets, images and " +
        "configuration stay as the inventory has them: it runs the version " +
        "the inventory gives it, on the state the backup holds.";
      element("restore-note").textContent =
        "What " + item.name + " wrote since the date chosen here is no longer " +
        "on the image it restarts with. It is on the image put aside, " +
        item.name + ".<date>-restore, which a recreation or a removal of the " +
        "workload prunes. The restore staging directory on the machine is " +
        "emptied first.";
    } else {
      element("restore-title").textContent =
        "Restore " + item.name + " from " + readable(backup.date);
      element("restore-disruption").textContent =
        "Recreates " + item.name + " from the backup and starts it. " +
        "`vm-mgr create --force` replaces whatever is there under that name: " +
        "the disks it has now, its Pacemaker resource and the metadata on its " +
        "image are all overwritten by what the backup carries.";
      element("restore-note").textContent =
        "Everything written to " + item.name + " since the date chosen here " +
        "is gone, and nothing on this page brings it back. If it is running " +
        "now, the running guest is destroyed. The restore staging directory " +
        "on the machine is emptied first.";
    }
    const picker = clear(element("restore-date"));
    item.dates.forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = readable(value);
      picker.append(option);
    });
    // The newest is what an operator almost always wants, and the list is
    // oldest first because that is the order the diffs are replayed in.
    picker.value = item.dates[item.dates.length - 1];
    element("restore-error").hidden = true;
    const go = element("restore-go");
    go.disabled = false;
    go.onclick = () => restore(backup, item);
    element("catalogue-list").hidden = true;
    element("restore").hidden = false;
    go.focus();
  }

  function showList() {
    element("restore").hidden = true;
    element("catalogue-list").hidden = false;
  }

  async function restore(backup, item) {
    const go = element("restore-go");
    const error = element("restore-error");
    go.disabled = true;
    go.setAttribute("aria-busy", "true");
    error.hidden = true;
    try {
      const date = element("restore-date").value;
      const started = await Chrome.answering(
        ["catalogue-close", "restore-back"],
        () =>
          item.container
            ? API.post("/backup/restore/container", {
                name: item.name,
                full_date: backup.date,
                date,
              })
            : API.post("/backup/restore", {
                guest: item.name,
                full_date: backup.date,
                date,
              })
      );
      element("catalogue").hidden = true;
      showList();
      RunWatch.open(started.run_id);
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      go.disabled = false;
    } finally {
      go.removeAttribute("aria-busy");
    }
  }

  // A read, over one SSH connection, so it answers here rather than launching
  // a run and asking the operator to watch it. It used to be a run, which held
  // the cluster's lock while somebody browsed.
  async function readServer() {
    const button = element("catalogue-read");
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    element("catalogue-loading").hidden = false;
    element("catalogue-note").hidden = true;
    try {
      renderCatalogue(await API.get("/backup/catalogue"));
    } catch (failure) {
      renderCatalogue({ note: failure.message, backups: [] });
    } finally {
      element("catalogue-loading").hidden = true;
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }

  function openCatalogue() {
    showList();
    element("catalogue").hidden = false;
    readServer();
  }

  // Where they go

  // The commit the form was filled from. The page may be read again under it,
  // and the later commit would let the save replace a change nobody here saw.
  let filledAt = null;

  function showSettings(open, overrides) {
    filledAt = view && view.commit;
    element("settings").hidden = !open;
    element("settings-error").hidden = true;
    if (!open) {
      return;
    }
    const settings = view.settings || [];
    // While the inventory says nothing about the backups, the fields start
    // from what this machine's own /etc/backup-restore.conf says, because a
    // site that has been driving the whiptail menu decided those values years
    // ago and retyping them is how they get typed wrong. Once the inventory
    // holds any of the seven it is the source of truth, a field it leaves
    // empty is empty, and the role renders the file from it: falling back per
    // field brought a value back after an operator had removed it, from a
    // file the next convergence rewrites without it.
    const adopted = settings.some((setting) => setting.value);
    const fields = clear(element("settings-fields"));
    settings.forEach((setting) => {
      const label = document.createElement("label");
      label.setAttribute("for", "set-" + setting.key);
      label.textContent = setting.label + (setting.required ? "" : " (optional)");
      const input = document.createElement("input");
      input.type = "text";
      input.id = "set-" + setting.key;
      input.value = setting.value || (adopted ? "" : setting.on_machine || "");
      input.placeholder = setting.placeholder || "";
      input.autocomplete = "off";
      input.spellcheck = false;
      const help = document.createElement("p");
      help.className = "help";
      help.textContent = setting.help + " Written as `" + setting.name + "`.";
      if (setting.on_machine && setting.on_machine !== setting.value) {
        const said = document.createElement("span");
        said.className = "assumed";
        said.textContent =
          " " + view.conf_path + " on this machine says " + setting.on_machine + ".";
        help.append(said);
      }
      if (overrides && overrides[setting.key]) {
        input.value = overrides[setting.key];
      }
      fields.append(label, input, help);
    });

    const fromFile = settings.filter((setting) => setting.on_machine);
    element("settings-from-file").textContent = view.conf_found
      ? view.conf_path +
        " on this machine holds " +
        fromFile.length +
        " of the seven" +
        (adopted
          ? ". The inventory holds the backup settings now, and the next " +
            "convergence renders that file from them."
          : ", and the fields below start from them. Committing puts them " +
            "under the inventory, which is what reaches the other machines.")
      : "";
    element("settings-from-file").hidden = !view.conf_found || !fromFile.length;
    element("settings-take-row").hidden = !fromFile.some(
      (setting) => setting.on_machine !== setting.value
    );
  }

  // Every field back to what the machine's own file says. One button, because
  // the alternative is seven copies by hand out of a panel the operator cannot
  // see while the form is open.
  function takeFromMachine() {
    (view.settings || []).forEach((setting) => {
      if (setting.on_machine) {
        element("set-" + setting.key).value = setting.on_machine;
      }
    });
  }

  async function saveSettings() {
    const save = element("settings-save");
    const error = element("settings-error");
    error.hidden = true;
    save.disabled = true;
    save.setAttribute("aria-busy", "true");
    try {
      const payload = {};
      (view.settings || []).forEach((setting) => {
        payload[setting.key] = element("set-" + setting.key).value.trim();
      });
      await Chrome.answering(["settings-cancel"], () =>
        API.put(
          "/backup/settings",
          payload,
          filledAt ? { "If-Match": filledAt } : undefined
        )
      );
      // The commit is the answer, and the page redrawn from it says what it
      // holds: the form has nothing left to show.
      showSettings(false);
      refresh(true).catch((failure) => showBanner(failure.message));
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      save.disabled = false;
      save.removeAttribute("aria-busy");
    }
  }

  const KEPT = "backup";

  function draw(answer) {
    view = answer;
    renderTarget(answer);
    element("settings-open").hidden = !canWrite;
    // Both panels are about a backup that has somewhere to go. Until the
    // inventory says where, the page is the form and the sentence that sends
    // an operator to it.
    element("estimate-card").hidden = !answer.configured;
    element("staging-card").hidden = !answer.configured;
    // Shown by its own reading, and only when it finds something to do.
    if (!answer.configured) {
      element("connection-card").hidden = true;
    }
  }

  async function refresh(fresh, pending) {
    draw(await (pending || API.get(API.reading("/backup", fresh))));
    Kept.keep(KEPT, view);
    Kept.release();
    // One SSH connection, a second on a machine that answers. Not awaited:
    // the rest of the page is drawn off the disk and should not wait for it.
    if (view.configured) {
      readStaging();
      readConnection();
    }
  }

  element("settings-open").addEventListener("click", () => showSettings(true));
  element("settings-cancel").addEventListener("click", () => showSettings(false));
  element("settings-take").addEventListener("click", takeFromMachine);
  element("settings-save").addEventListener("click", saveSettings);
  element("act-full").addEventListener("click", confirmFull);
  element("act-inc").addEventListener("click", confirmIncremental);
  element("act-list").addEventListener("click", openCatalogue);
  element("catalogue-read").addEventListener("click", readServer);
  element("catalogue-close").addEventListener("click", () => {
    element("catalogue").hidden = true;
  });
  element("restore-back").addEventListener("click", showList);
  element("estimate-go").addEventListener("click", measure);
  element("staging-read").addEventListener("click", readStaging);
  element("staging-create").addEventListener("click", confirmCreateStaging);
  element("staging-volume").addEventListener("click", openVolume);
  element("volume-cancel").addEventListener("click", () => {
    element("volume").hidden = true;
  });
  element("volume-host").addEventListener("change", (event) =>
    readVolume(event.target.value)
  );
  element("volume-go").addEventListener("click", createVolume);
  element("connection-read").addEventListener("click", readConnection);
  element("connection-toggle").addEventListener("click", () => {
    connectionOpen = !connectionOpen;
    if (connection) {
      renderConnection(connection);
    }
    // The panel sits below the other cards, out of sight on a short screen.
    if (connectionOpen) {
      element("connection-card").scrollIntoView({
        behavior: "smooth",
        block: "nearest",
      });
    }
  });
  element("connection-prepare").addEventListener("click", openTrust);
  element("connection-generate").addEventListener("click", confirmGenerate);
  element("connection-install").addEventListener("click", openInstall);
  element("trust-go").addEventListener("click", trustServer);
  element("trust-cancel").addEventListener("click", () => {
    element("trust").hidden = true;
  });
  element("install-go").addEventListener("click", installKeys);
  element("install-cancel").addEventListener("click", () => {
    element("install-password").value = "";
    element("install").hidden = true;
  });
  element("volume-name").addEventListener("input", () => {
    nameEdited = true;
  });
  [
    "volume-vg",
    "volume-vg-name",
    "volume-lv",
    "volume-gib",
    "volume-fstype",
    "volume-mountpoint",
  ].forEach((id) => element(id).addEventListener("input", summarise));
  document
    .querySelectorAll('input[name="volume-layout"], input[name="volume-size"]')
    .forEach((input) => input.addEventListener("change", summarise));
  element("confirm-cancel").addEventListener("click", () => {
    element("confirm").hidden = true;
  });

  async function start() {
    const me = Chrome.current();
    // Taking a backup and asking the server what it holds change no desired
    // state, so they are the operator's, the way starting a guest is.
    canAct = me.role === "operator" || Chrome.isAdmin(me);
    // Where the backups go is a commit, and a restore destroys a running
    // guest or the state of a running workload. Both are the administrator's.
    canWrite = Chrome.isAdmin(me);
    // Never on the timer. Reading this page again asks every cluster member
    // over SSH, for its staging directories and its connection to the backup
    // server, which is not something to do every ten seconds.
    Reread.attach(
      element("reread"),
      async (fresh) => {
        showBanner("");
        await refresh(fresh);
      },
      (failure) => showBanner(failure.message),
      { timer: false }
    );
    const pending = API.started("/backup");
    const age = Kept.paint(KEPT, draw);
    if (age !== null) {
      Kept.rereading(["loading"], age);
      Kept.hold([
        "card-backup",
        "estimate-card",
        "staging-card",
        "connection-card",
      ]);
    }
    await refresh(false, pending);
  }

  start().catch((failure) => {
    showBanner(failure.message);
    Kept.unread(["loading"]);
  });
})();
