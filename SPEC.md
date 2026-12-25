<!--
Copyright (C) 2026, RTE (http://www.rte-france.com)
SPDX-License-Identifier: CC-BY-4.0
-->

# seapath-webui - specification

This is the design the service is built towards. A passage marked **planned,
not implemented** describes a part no code answers for yet. What exists is in
[docs/api.md](docs/api.md), which a test holds to the service.

## 1. Problem

A SEAPATH deployment needs an Ansible control machine and a hand written
inventory before the first machine does anything useful. Installing the ISO
leaves a hypervisor that is technically ready but operationally inert.

Proxmox VE solves the equivalent problem with a node local manager: install,
browse to the node, join nodes into a cluster from the UI, deploy Ceph or not.
The goal is that experience on SEAPATH.

The constraint that shapes everything: SEAPATH is sold as infrastructure as
code, and it is one, in the strong sense. SEAPATH **is** a function converting
an inventory into a running physical infrastructure. A UI that mutates machines
imperatively would destroy the property that defines the product.

## 2. The principle

**The UI does not configure machines. It edits the inventory, and asks the
cluster to converge.**

`f(inventory) -> infra` is preserved literally. The fourth machine disappears as
a machine, not as a function. Its two real jobs, holding the desired state and
running the playbooks, move into the cluster itself.

Four responsibilities, and nothing else:

1. **Hold and edit the inventory.** A git repository replicated across the
   nodes, edited as the folder of files it is, exportable at any time.
2. **Broker trust between nodes,** so that any node can act as the Ansible
   control machine for the others. The site key an operator uploads does it
   today. A manual secret exchange, Proxmox style, is planned to replace it.
3. **Run the upstream playbooks** with `ansible-runner`, and turn their event
   stream into something an operator can read.
4. **Expose the runtime plane,** meaning starting, stopping and migrating VMs,
   which is not configuration and does not belong in an inventory.

What follows from this, and what makes this design worth building rather than a
Proxmox clone:

- **No SEAPATH role is rewritten.** `configure_ha`, `cephadm`, the network
  roles, all keep their `delegate_to`, `add_host` and `run_once` logic. What the
  UI runs is exactly what the CI tests.
- **No file rendering is duplicated.** There is no second implementation of
  `corosync.conf` to keep in sync, and therefore no convergence contract to
  enforce with golden files.
- **The fourth machine stays possible.** It clones the same repository. Nothing
  in this design forbids it, and a site that wants one keeps it.
- **Conformance becomes visible.** A cluster can be checked against its
  inventory. Proxmox cannot answer that question at all. The real time tuning
  is checked today; a view of the whole inventory is planned, not implemented.

## 3. Scope

### In scope

- Node local HTTPS service on every SEAPATH machine, shipped in the ISO.
- An editor over the inventory folder, seeded by hardware discovery on first
  boot.
- The trust exchange that lets nodes drive each other. Planned, not
  implemented: see section 6.
- Running the upstream playbooks, with progress, logs, and history.
- Read only observation of what a node **is**: its hardware, its identity and
  its cluster membership, which is what an inventory is written against.
- Observation of what the **cluster** is doing: Pacemaker members and quorum,
  the resources and the node each runs on, and Ceph's health, capacity, daemons
  and pools. Read from the `ha_cluster_exporter` and the Ceph manager that
  every deployed cluster already runs, so this asks rather than duplicates.
  Refreshing sits beside the reading and is the only act offered there, on one
  resource or on all of them: it clears the operation history Pacemaker keeps,
  holds no state of its own, and runs as an ordinary one task run on a member. Deciding where things
  run stays Pacemaker's. See D29 in [decisions.md](docs/decisions.md).
- Real time conformance, meaning whether the tuning a machine came out with
  matches what the inventory declared for it, for every machine the inventory
  declares. Each node publishes its own tuning through the exporter it already
  runs, so the answer costs one HTTP GET per node and no SSH command. See D27
  in [decisions.md](docs/decisions.md).
- The measurements that back it. All are ordinary runs of upstream roles,
  `cyclictest` and `hwlatdetect` on the machines rather than inside this
  container, plus `cyclictest` inside one guest the operator has made reachable,
  which is what the application in that guest actually waits for. See D24 and
  D41 in [decisions.md](docs/decisions.md).
- VM runtime operations through the upstream modules, `cluster_vm` over
  `vm_manager` on a cluster and `community.libvirt.virt` on a standalone
  machine, called on the hypervisor by a run.
- The backups the `backup_restore` role already takes, of the guests and of
  the state of the container workloads (D71). Its scripts take
  every value as an argument, so the seven settings live in the inventory and a
  run passes them on the command line; its whiptail menu, which reads and
  writes `/etc/backup-restore.conf`, stays on the machine. What a full backup
  would weigh is `rbd du` read here; what the backup server holds, and whether
  the staging directories exist and have room, is read over one SSH connection
  to the member the backups run on. A staging directory short of room gets a
  local volume, created by a run of the `configure_local_storage` role on
  that machine alone and recorded with that run rather than in the
  inventory (D58). The members' keys reach the backup server
  with a password typed once, which is the one write this service makes on a
  machine outside SEAPATH. See D53 to D58 in
  [decisions.md](docs/decisions.md).
- The containers a site deploys, which are quadlets: `upload_extra_files` puts
  a `.container` file on the machines, podman's generator makes it a systemd
  unit, and on a cluster a workload of `cluster_containers` is deployed with
  its resource by `deploy_containers_cluster`.
  Reading them costs nothing new, since the unit state comes out of the
  exposition the CPU pool is already read from; starting and stopping one is
  the runtime plane, through Pacemaker where the cluster holds the resource and
  through systemd on one named machine where it does not. See D33 in
  [decisions.md](docs/decisions.md).

### Out of scope

- Reimplementing anything a role already does.
- Editing files on the host outside of an Ansible run. The service writes the
  inventory and the trust material, and nothing else.
- Fleet operations across several clusters.
- Replacing Cockpit, which keeps logs and low level access. The shell is the
  exception, and a deliberate one: the node view opens a terminal on the
  machine it runs on, over the same SSH path a run uses. See D19 in
  [decisions.md](docs/decisions.md).
- **Monitoring.** Unit states, the journal, the clock offset, load: every node
  runs `prometheus-node-exporter`, and that is where live state is read and
  alerted on. A node local UI holding a second source of truth for it earns
  nothing and costs this container a route to the host's systemd, which is the
  most expensive mount in the design. This was in scope once, and taking it
  back out removed eight bind mounts and about seven hundred lines. See
  [deployment.md](docs/deployment.md).

  The readings above stay inside that line, and it is worth saying where the
  line is. History, alerting and rates live in Prometheus. What a page here
  reads is one current value out of an exposition a node already publishes, by
  HTTP, on a port already open, and it adds no mount, no privilege and no
  second source of truth. D13, D26, D27 and D29 in
  [decisions.md](docs/decisions.md) are that boundary, held four times.

  The Usage page moves the line by one step, and D67 says where. It draws
  rates over the last five minutes, per machine and per guest and container,
  from pairs of readings of those same expositions. This service keeps those
  five minutes in memory, and reads only while somebody signed in is using
  it. History past them and alerting stay in Prometheus.

### Deliberately deferred

Arbitrary cluster sizes. The reference inventory encodes a **three node ring**:
`team0_0` and `team0_1` are the two cluster interfaces, with
`cluster_next_ip_addr` and `cluster_previous_ip_addr` naming the neighbours, and
`br_rstp_priority` breaking the loop. The cluster network is physically a ring,
so a fourth node is not a matter of adding a line to a file. Three nodes, in the
two hypervisors plus one observer or the three hypervisors variant, covers the
target deployment.

## 4. Reference flow

1. **Install.** The ISO is installed on three machines. Each boots as a SEAPATH
   standalone hypervisor running `seapath-webui`.
2. **First boot.** The node discovers its hardware and writes a minimal local
   inventory describing itself: admin interface and address, NICs, disks, CPU
   topology. The inventory is generated, not authored.
3. **Configure standalone.** The operator fills in the `TODO` fields of the
   inventory the node wrote about itself, then applies. The service runs
   `seapath_setup_main.yaml` against this machine only, over the same SSH path
   it would use for any other node. A standalone machine is configured by
   Ansible, exactly like a cluster one, which is why the self trust is
   provisioned at first boot and not at cluster formation.
4. **Let one node reach the others.** The operator uploads the site key, whose
   public half the ISO put on every machine, and accepts the host key of each
   machine after comparing its fingerprint. Planned, not implemented: an
   exchange in its place, where "Add a node" on node A produces a blob and
   node B takes it, and the two services provision the SSH trust between the
   `ansible` accounts of both nodes, in both directions.
5. **Form the cluster.** The inventories merge into one, the operator fills the
   cluster network fields, and applies. The service runs
   `cluster_setup_ha.yaml` from the node the operator is on, against the three
   machines. Corosync, the authkey and Pacemaker are set up by `configure_ha`,
   unchanged.
6. **Deploy Ceph, or not.** Select the OSD disks, which fills `ceph_osd_disks`,
   and apply `cluster_setup_cephadm.yaml`. Skipping it leaves a Pacemaker
   cluster with local storage, which is supported.
7. **Day two.** Every later change is the same loop: edit the inventory, see
   what will change, apply, keep the history. A fourth machine can join the
   party at any point by cloning the repository.

## 5. Architecture

### 5.1 Components

```
  browser
     |  HTTPS
     v
+--------------------------------------------------+
|  seapath-webui (container, one per node)         |
|                                                  |
|  inventory service  -> git repo, replicated      |
|  trust service      -> keys and host keys        |
|  run service        -> ansible-runner            |
|  runtime service    -> one task runs             |
|  read services      -> what this machine is      |
+--------------------------------------------------+
     |  SSH as the `ansible` user, sudo         |  reads only
     v                                          v
  every node of the cluster, including      the exporters of every
  the local one                             node (HTTP), Ceph, /sys
```

The service reaches **every** node over SSH, including the machine it runs on,
because the inventory sets `ansible_connection: ssh` for all hosts. The
consequence is worth stating plainly: the configuration plane never writes to
the host filesystem from inside the container. The runtime plane goes the same
way: starting a guest is a run of one task, on the machine that holds it. The
container needs the Ceph configuration, to read the images and the metadata of
the guests, and a read only `/sys` and `/dev/disk` to describe its own hardware.
It runs without `--privileged`, and with no route to libvirt, to the host's
systemd, to its bus or to its journal.

### 5.2 Two planes

Mixing them is the mistake Proxmox made and that this design refuses.

| Plane | Contents | Nature | Where the truth lives |
|---|---|---|---|
| Configuration | network, RT tuning, cluster membership, Ceph topology, hardening, defined VMs | declarative, converges | the inventory |
| Runtime | start, stop, move, console, and snapshots, which are planned | imperative, ephemeral | Pacemaker, libvirt and systemd |

A start button has nothing to do in an inventory. An OVS bridge has nothing to
do behind an imperative API call. `vm_manager` already draws roughly this line.

The line is about where the truth lives and not about where the button is. The
VMs page adds a guest in one act, uploading its image and its XML, committing
the entry and running the playbook, and every one of those is the configuration
plane doing what it always did. D30 records why the mechanism stays and stops
being the interface.

### 5.3 Running a playbook

`ansible-runner` drives the upstream playbooks and emits a JSON event per task
and per host, which is what makes a readable progress view possible instead of a
wall of text.

- Artefacts persist under `/var/lib/seapath-webui/runs/<run-id>/`: the inventory
  used, the exact command, the event stream, the final status per host.
- Every run records the inventory commit hash it was produced from. "Which
  version of the desired state is this machine actually running" has an answer.
- A run is **resumable by being re-run**. Ansible is idempotent, so an
  interrupted run is recovered by relaunching it, which is the entire point of
  declarative convergence. The UI says so rather than pretending to checkpoint.
- Interruption is a real case, not a theoretical one: `seapath_setup_hardening.yaml`
  ends with a reboot of every machine, including the one running the playbook,
  and the network roles can cut the connection under the process. The UI warns
  before launching those, and offers to relaunch after the reboot.
- One run at a time for the machines of an inventory, whichever node launches
  it. The lock is a file of the node that launches the run, and a node that has
  taken its own reads the others' before it starts anything. A machine that
  does not answer is named on the run, which starts. See
  [D84](docs/decisions.md#d84).
- `any_errors_fatal = True` means a single host failure aborts everything. The
  run view shows which hosts were done, which were not, and what to do next.

### 5.4 Preview, and its limits

Check mode is the preview, and it must not be oversold. Roles that write files
through `template`, `copy` and `lineinfile` produce an honest diff: network,
tuning, most of the host configuration. Roles built on `command` and `shell`,
which is most of `configure_ha` and `cephadm`, are either skipped or lie in
check mode.

The UI therefore labels each playbook as fully, partially or not previewable,
and never displays "no change" as a guarantee where it cannot be one.

## 6. Trust between nodes

Specified in [docs/cluster-join.md](docs/cluster-join.md). Summary:

- The target account is **`ansible` with sudo**, never `root`. The hardening
  role sets `PermitRootLogin no`, `PasswordAuthentication no` and
  `AuthenticationMethods publickey`, so a root based trust would break on the
  first hardened machine. The inventories already assume `ansible_user: ansible`.
- **Today** a node has a trust relation with itself, provisioned at every start,
  and reaches the others with the site key an operator uploads, after accepting
  each machine's host key by its fingerprint.
- **Planned, not implemented:** one manual paste per added node bootstraps
  mutual authentication between the two services. The SSH keys are then
  exchanged automatically over that authenticated channel, in both directions.
  Two pastes for a three node cluster, and no six way key ceremony.
- The trust is **permanent and restricted**: `from=` limited to the
  administration addresses, `restrict` options, and one dedicated key pair per
  direction once the exchange exists. It carries no command restriction,
  because Ansible legitimately needs arbitrary root, and pretending otherwise
  would be security theatre.
- The planned mesh is full, not star shaped. `cluster_remove_machine.yaml` runs from a
  surviving node to evict a dead one, so a single designated control node would
  mean losing the ability to repair when that node is the one that failed.

## 7. Inventory

Specified in [docs/inventory.md](docs/inventory.md). Summary: a git repository
per node, replicated to the other machines of the inventory by an explicit
push, the commit hash as the version, an editor over every file in the folder,
and hardware discovery to seed it.

The repository holds a folder rather than one file, because a dozen roles take
a path to a file the control machine holds. A run mounts that folder where a
checkout of `seapath-ansible` would be, so the paths an inventory already
carries mean the same thing here. The large files it names, VM images and
archives, live in a store beside the repository that git does not carry.

## 8. Security

- HTTPS only on port 8006, self signed certificate generated at first boot, the
  fingerprint printed on the console. It is what the operator verifies.
- Users authenticate through PAM against local Unix accounts. Roles by group:
  `seapath-admin`, `seapath-operator`, `seapath-viewer`. A script signs in the
  way a browser does.
- The services of two nodes never call each other. What one node does on another
  goes over SSH, as a run does.
- **Planned, not implemented:** bearer tokens for automation, node local and
  revocable.
- **Planned, not implemented:** node to node calls over mutual TLS against a
  cluster CA. The CA is created when a node issues its **first invitation**, not
  when the cluster is formed: the trust handshake happens before
  `cluster_setup_ha.yaml` has ever run, so a CA created at cluster formation
  would not exist when it is first needed. The SSH mesh is provisioned over that
  channel and never over an unauthenticated one.
- Audit: every inventory commit carries the authenticated user, every run
  records who launched it, and both are exported to the journal. `git log` is
  the configuration audit trail, which is a better answer than any UI log.

## 9. Real time safety

- The container runs on housekeeping CPUs only, with `CPUAffinity` computed from
  the isolated set, a `CPUQuota`, and a positive `Nice`. No real time priority,
  the exact opposite of the `rtperfui` quadlet. A `MemoryMax` keeps a leak away
  from the memory of the guests ([D86](docs/decisions.md#d86)).
- **A measurement runs on the target, never here.** `cyclictest` needs
  SCHED_FIFO on the machine being measured, and `hwlatdetect` holds its
  interrupts off; `rtperfui` pays for both with `--privileged` and
  `rtprio=99`. Running them through Ansible over the SSH path a convergence
  already uses keeps those privileges out of this container, and measures every
  machine of the inventory rather than this one. D24 records the reasoning.
- **Where a core's occupant is drawn is settled too.** `seapath-alloc` decides
  pinning locally at every VM start and publishes the result through
  `prometheus-node-exporter`. This service reads that exposition, for every
  machine the inventory declares, and edits the `seapath_alloc` that asks
  for it. Reading a published exposition is the opposite of holding a second
  source of truth for it. See D25 and D26.
- The service itself never restarts a service on the host. Only an explicit,
  named playbook run does, through the roles that already own those handlers.
- Applying an inventory change on a live substation restarts whatever the roles
  decide to restart. The UI shows the impacted machines and requires an explicit
  confirmation naming them. This is the single most dangerous button in the
  product and it must look like it.

## 10. Milestones

**M0 - skeleton and node view.** FastAPI service, PAM auth, TLS bootstrap, read
only node view, container, quadlet, test harness. No writing anywhere.

**M1 - standalone by inventory.** Self trust at first boot, hardware discovery,
inventory repository, the folder editor, `ansible-runner` integration, run view
with the event stream, and `seapath_setup_main.yaml` applied to the local
machine. At
the end of M1 the ISO produces a machine configurable from a browser with no
fourth machine, which is the core of the request.

**M2 - VMs and containers.** The `VMs` group is read as guests rather than as machines, the
VMs page joins what the inventory declares to what Pacemaker reports, and
adding a guest is one act on that page. Starting and stopping are one task
plays calling the upstream module, run over the SSH path a convergence uses.
Placement, the snapshots and the metadata follow the same shape. See D30 and
D34. A
container is the same page one layer down: the quadlets the inventory uploads,
the unit each machine made of them, and the Pacemaker resource where the
cluster holds one. See D33.

**M3 - cluster.** Trust exchange, inventory merge and replication, cluster
network forms, `cluster_setup_ha.yaml` and the rest of the cluster playbooks,
cluster wide views, node removal. The trust exchange is what is left, and the
site key stands in for it: see [docs/cluster-join.md](docs/cluster-join.md).

**M4 - Ceph.** Disk inventory and selection feeding `ceph_osd_disks`, cluster
network fields for `cephadm_network`, and `cluster_setup_cephadm.yaml`.

**M5 - integration.** Ansible role `seapath_webui`, ISO integration,
conformance view based on periodic check runs. The conformance view is planned,
not implemented.

## 11. Risks

| Risk | Mitigation |
|---|---|
| A UI apply restarts services under live VMs | Confirmation naming the impacted machines, preview where it is honest, and a catalogue that flags what each playbook disrupts |
| The inventory diverges between nodes | An explicit push over the SSH path a run uses, refused when it would lose commits, the commit each machine holds read from the machine itself, and the commit hash recorded on every run |
| The SSH mesh becomes the weak point of a hardened site | `ansible` user rather than root, `from=` restriction, and revocation from the UI. Keys per direction come with the exchange |
| A run dies with the machine it converges | Idempotent re-run, artefacts persisted, and explicit warnings on the playbooks that reboot |
| Scope creep towards a Proxmox clone | Section 2 is binding. The UI edits the inventory and runs playbooks. Anything that mutates a machine directly is a design bug |
