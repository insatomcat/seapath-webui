<!--
Copyright (C) 2026, RTE (http://www.rte-france.com)
SPDX-License-Identifier: CC-BY-4.0
-->

# Decisions

Settled decisions are recorded with their reasoning, because the reasoning is
what a later reader needs in order to know whether the decision still holds.
Open ones carry a recommendation so implementation is never blocked.

<a id="d1"></a>
## D1 - Settled: the UI edits the inventory, it does not configure machines

**The structural decision of the project.** Three candidates were weighed:

- **A. Reimplement the logic** in Python, writing `corosync.conf` and running
  `cephadm` directly, coordinating nodes over an mTLS channel between the
  services.
- **B. Pull convergence,** each node running Ansible against `localhost` from a
  shared inventory, with the services orchestrating the ordering.
- **C. Push convergence,** a manual secret exchange establishing SSH trust
  between nodes, after which any node runs the existing playbooks against the
  others.

**C is chosen.** A destroys the property that defines SEAPATH: the product is a
function from an inventory to an infrastructure, and a UI that mutates machines
imperatively is no longer that product. It also duplicates the most dangerous
logic in the codebase, cluster formation and OSD handling, into a second
implementation that CI does not test.

B preserves the paradigm but requires making `configure_ha` and `cephadm`
mono-host, since both are multi-host by construction through `delegate_to`,
`add_host` and a `fetch` of the corosync authkey through the control machine.
That means rewriting tested code on the most dangerous path, for the sole
benefit of avoiding SSH between nodes.

C keeps every role untouched, keeps the CI tested execution paths, and pays for
it with an SSH mesh whose trust is established by an explicit operator gesture.
The three machines already share a corosync secret, a Ceph cluster and each
other's VM storage, so the mesh makes an existing trust domain explicit rather
than creating a new one.

<a id="d2"></a>
## D2 - Settled: the trust targets the `ansible` account, permanently, restricted

Root SSH is not an option: `configure_hardening` sets `PermitRootLogin no`,
`PasswordAuthentication no` and `AuthenticationMethods publickey`, so a root
based trust breaks on the first hardened machine. The target is the `ansible`
account with sudo, which the reference inventories already assume.

The trust is permanent rather than armed per run. Ephemeral trust sounds safer,
but every day two operation goes through a playbook, so it would be re-armed
constantly, and a cleanup that fails leaves exactly the state it was meant to
avoid. Permanent and visible beats ephemeral and unreliable.

Restriction means `from=` bound to the peer's administration and cluster
addresses, `restrict`, one key pair per direction, and revocation from the UI.
The only exception is `pty` on the relation a node has with itself, which the
console needs and D19 explains; sudo needs none, the ISO sets
`Defaults:ansible !requiretty`. It does not mean a command restriction,
because Ansible needs arbitrary root and pretending otherwise would be theatre.
Say so in the security documentation rather than implying a limit that is not
there.

<a id="d3"></a>
## D3 - Settled: the inventory is a git repository replicated across nodes

The commit hash as the version of the desired state, `git log` as the audit
trail, `git revert` as the rollback, and export as a tarball for a site that
wants a conventional control machine. Each node owns its copy and accepts
writes to it; [D32](#d32) settles how the copies are brought together.

Rejected alternatives: plain files synchronised by the service, which loses
history and still has to solve concurrent edits; and an external git remote,
which is the most orthodox infrastructure as code answer but makes an offline
commissioning impossible, and commissioning is precisely when a substation is
least connected.

<a id="d4"></a>
## D4 - Settled: three nodes

Not an arbitrary limit. The reference cluster inventory encodes a physical ring:
`team0_0` and `team0_1` are the two cluster interfaces, `cluster_next_ip_addr`
and `cluster_previous_ip_addr` name the neighbours, and `br_rstp_priority`
breaks the loop. `/etc/cluster.conf` also has room for exactly three entries and
`vm_manager` reads `observer` from it. A fourth node is a topology question, not
a form field. Two hypervisors plus one observer, or three hypervisors, covers
the target deployment.

<a id="d5"></a>
## D5 - Open: VM console

A serial or VNC console is what makes a UI feel complete, and it is also a
websocket proxy into a guest.

**Recommendation: out of scope until M5.** Then reconsider, starting with the
serial console for `operator` and above, proxied through the owning node, bound
to the authenticated session, with a hard timeout.

*Recommendation followed. Nothing is built, and the API surface has no room
reserved for it, which is deliberate: reserving room is how scope creeps.*

*A shell over SSH into a guest that carries an `ansible_host` is
[D51](#d51), and settles nothing here: it reaches the guest the way a run does,
and a guest with no address, or one whose network is down, still needs the
console this entry is about.*

*Settled by [D52](#d52): the serial console is `vm-mgr console`, run over the
console's own connection, for `admin` by default. And by [D62](#d62) for the
screen: a guest's VNC display, relayed over the same connection.*

<a id="d6"></a>
## D6 - Open: first login credentials

The ISO must produce a machine reachable from a browser immediately, with no
prior Ansible run.

**Recommendation: accept `root` through PAM** with the installer requiring a
root password. It is the Proxmox behaviour and needs no new machinery. Note the
interaction with D2: this is local PAM authentication to the web service, not
SSH, so `PermitRootLogin no` does not affect it. If hardening later forbids
even that, fall back to a one time token printed on the console at first boot.

*Recommendation followed at M0.* `root` resolves to the `admin` role without
being a member of any group, since the groups are created by the Ansible role
and therefore do not exist on a machine that has never converged. The behaviour
is behind `SEAPATH_WEBUI_ALLOW_ROOT_LOGIN`, default true, so a site that has
created real operator accounts can turn it off without a new release.

<a id="d7"></a>
## D7 - Open: where this repository ends up

The service manages SEAPATH machines and ships the SEAPATH collection. It may
belong under the SEAPATH organisation rather than as a personal project.

**Recommendation:** develop here, keep Apache-2.0 and SPDX discipline from day
one so upstreaming is a move rather than a relicensing, and raise it with the
maintainers once M1 is demonstrable.

*Recommendation followed.* Every source file carries an SPDX header,
`Apache-2.0` for code and `CC-BY-4.0` for documentation, and the RTE copyright
line the sibling repositories use. Nothing in the tree assumes this URL.

<a id="d8"></a>
## D8 - Settled: whole playbooks, scoping later if the need is proven

A full `seapath_setup_main.yaml` on a live cluster restarts a lot, so scoping by
tags is tempting. It is refused for now: the tags in `seapath-ansible` were
never designed as a public interface, `ansible.cfg` already skips
`package-install` by default, and a tag selector produces combinations nobody
has run. A whole playbook is what the CI executes, which makes it the only
granularity with evidence behind it.

If scoping proves necessary, each scoped operation becomes its own catalogue
entry with its tags baked in. A free form tag field never appears in the UI.

The catalogue is [playbooks.md](playbooks.md), and it is deliberately smaller
than the list of playbooks in the repository.

<a id="d9"></a>
## D9 - Open: run the Ansible process in a sibling container

Would let a run survive a restart of the service itself, at the cost of access
to the podman socket, which is root on the host.

**Recommendation: do not.** The interruptions that matter are reboots and
network changes, which a sibling container does not survive either. Persisted
artefacts plus idempotent relaunch cover the need. Revisit only if operators
report losing runs for reasons other than a reboot.

*Recommendation followed.* The quadlet asks for no podman socket, and M1 runs
`ansible-runner` in the service process.

<a id="d10"></a>
## D10 - Settled: a node cannot report its SEAPATH version

Found while implementing the node view, and it contradicted the first draft of
[api.md](api.md). The version is written into the installation media metadata by
`generate_seapath_metadata.py` in `seapath-build_debian_iso`, and lands nowhere
on the installed system: `/etc/os-release` is plain Debian, and no role writes a
version file.

Rather than invent one, `GET /node` reports `seapath_version: null` and carries
the **collection version** baked into the image at build time. That is the
better answer anyway: what decides which playbooks exist and what they do is the
collection this service will run, not the image the machine was installed from.
A run is identified by the pair "inventory commit, collection version".

If a SEAPATH release later writes a version marker on the installed system, the
field is already there to fill.

<a id="d11"></a>
## D11 - Settled: the service ships its own ansible.cfg

`galaxy.yml` lists `ansible.cfg` under `build_ignore`, so the installed
`seapath.ansible` collection carries none of the repository's Ansible
configuration. Running a collection playbook with Ansible's defaults would
gather facts on every host, continue past a failed one, and install packages,
because `gathering = explicit`, `any_errors_fatal = True` and
`[tags] skip = package-install` all live in that file.

The run adapter therefore writes an `ansible.cfg` per run, reproducing the
settings that change **behaviour** and leaving out the ones that only change
how a terminal looks, since `ansible-runner` owns stdout. The file is kept in
the run's artefact directory, so what a run was configured with is as
recoverable as what it did.

The consequence for reproducibility is worth stating: a run is identified by
the inventory commit, the collection version **and** this configuration. The
first two are reported by the API, and the third is an artefact.

<a id="d12"></a>
## D12 - Settled: an entry the shipped collection lacks is not offered

The catalogue names playbooks in a collection released on its own schedule, so
a SEAPATH release can add or rename one underneath this service. Rather than
discovering that at the first task of a convergence, the catalogue is checked
against the collection installed in the image, and an entry that is not there
is reported unavailable naming the collection version.

Found by building the image: `seapath_setup_prometheus_exporters` and
`seapath_setup_deploy_seapath_alloc` exist on the `seapathalloc` branch of
`seapath-ansible` and not on `main`, so an image built from `main` correctly
offers neither. The image is built from `seapathalloc`, which is what makes the
two entries offerable, and the check stays: it is what a SEAPATH release
renaming a playbook underneath this service runs into next.

<a id="d13"></a>
## D13 - Settled: live state is the exporter's, this service reads what a machine *is*

The node view first served both halves of "what about this machine": what it
**is**, meaning its hardware, identity and cluster membership, and what it is
**doing**, meaning unit states, the journal, the clock offset and the tuned
profile. Only the first half survives, and the split is the useful decision
rather than the deletion.

Every SEAPATH node runs `prometheus-node-exporter`. Live state is therefore
already collected, already kept with history, and already alerted on, and none
of that is true of a page in a browser nobody has open. A second source of
truth for it earned nothing.

What it cost is the part worth recording, because the reasoning has to survive
the next person who wants a services table. Reading a unit state from inside a
container needs a route to the host's systemd: `systemctl` as root uses
`/run/systemd/private`, whose peer credentials cannot cross a PID namespace, so
the reading has to run under an unprivileged uid to reach the bus instead. That
took two deployments to work out. It brought `/run/systemd/system`, `/run/dbus`,
`/var/log`, `/run/log` and `/etc/machine-id` into the quadlet, `systemd` and
`chrony` into the image, and thirty five lines about `SO_PEERCRED` into a file
whose whole virtue is being short enough to read.

The line drawn, for the next reading somebody proposes:

- it stays if it answers **what the machine is** and comes from a file the
  container already sees, meaning its own `/proc`, the read only `/sys`, or a
  mount that is already there for another reason;
- it goes if it answers **what the machine is doing** and needs a route to a
  host daemon, whether that is systemd, the journal, chronyd or dbus.

`load_average` and the per CPU busy ratio sit on the near side of that line and
stayed: `/proc` is not namespaced for either, so they cost no mount, and the
CPU grid they feed is read while choosing an isolated set rather than as
monitoring.

The reverse is enforced rather than remembered:
`test_the_container_is_given_no_route_to_the_live_state` in
`tests/test_packaging.py` fails if one of those mounts returns.

This also settles what the cluster view will be at M3. Corosync ring state and
Pacemaker resource placement are live state by the same definition. What this
service can add that Prometheus cannot is **conformance**: whether the machines
match the inventory they were converged from, which is a question about the
desired state and belongs here.

<a id="d14"></a>
## D14 - Settled: the service earns the right to write a file by reproducing it

Adoption of an existing inventory was specified in
[inventory.md](inventory.md#adopting-an-inventory-that-already-exists) before
any inventory written by somebody else had been read. Then one was: a three node
cluster deployed the conventional way, from a fourth machine. The service read
three host entries out of it and would have destroyed everything else on the
first form save.

Five shapes did it, and all five are ordinary:

| Shape in the file | What the service did |
|---|---|
| Groups under `all.children` | Read no group at all, so a three node cluster parsed as `standalone` |
| Variables on groups | Read none of them: the model reads host variables and `hypervisors.vars.isolcpus` |
| `mons`, `osds`, `clients` | Unknown groups, absent from anything the renderer writes |
| `hostname: elabo1` under the key `node1` | Would write `hostname: "{{ inventory_hostname }}"`, renaming three running machines at the next network run |
| No `subnet` | Would write `subnet: 24` on every host, a value nobody chose |

The tempting reading is that the parser needs a few more cases. The durable one
is that **a writer that cannot reproduce a file has no business writing it**,
and that this has to be checked rather than believed, because the failure is
silent: a form save that drops thirty group variables produces a valid
inventory, a clean commit, and a cluster that breaks on the next convergence for
reasons nobody connects to the save.

The first answer was to serve such a file read only, listing what a save would
have destroyed. It shipped, it was checked on the cluster above, and it lasted
one conversation: the target is that an ISO and an inventory are enough to
deploy a cluster, and an inventory nobody can edit fails that on the second
word.

So the writer changed instead. A save against a file this service did not
produce is an **edit**:

- `app/inventory/resolve.py` resolves a document the way Ansible does, groups
  included, in both declaration shapes;
- `app/inventory/editor.py` uses `ruamel.yaml` as a parser that reports the line
  and column of every value, and writes a change as a splice into the original
  text. One changed variable is one changed line, and the comments an engineer
  wrote for the next engineer are still there;
- `app/inventory/fidelity.py` resolves both versions after every edit and
  refuses the commit unless the difference is exactly what the form asked for.

Where a change lands is itself a decision. A variable already on the host is
changed in place. A variable inherited from a group is written **on the host**,
as an override, because the form edits one machine and rewriting
`cluster_machines` would silently reconfigure the other two.

Three consequences worth stating:

- **A freshly installed machine is unaffected.** A file the renderer produces
  round trips exactly, which is how the service recognises its own work, and it
  keeps being rendered rather than edited.
- **The resolver is anchored to Ansible rather than to our belief about
  Ansible.** A test asserts it agrees with `ansible-inventory --list` variable
  for variable on both reference inventories and on the real one. A resolver
  wrong in the same way in both directions would make every check here say
  "safe" and mean nothing.
- **The verification survived its own bug.** The first editor spliced a value
  and swallowed the line below it, and the resolved comparison named the
  swallowed variable before anything was committed. That failure is now a test.

What the editor refuses, rather than approximates: adding or removing a machine,
and changing a role, which means moving a host between groups. Both are cluster
formation and arrive with it at M3.

<a id="d15"></a>
## D15 - Settled: the site key is an interim path to the other machines, and it is explicit

An ISO and an inventory have to be enough to deploy a cluster. Importing and
editing an inventory landed with [D14](#d14); applying it to three machines
needs this node to reach the other two, and the mutual handshake that gets it
there properly is M3.

The interim answer uses what the site already has. Every machine from the ISO
trusts a site key, a control machine holds its private half, and an operator can
hand that half to one node. `PUT /trust/site-key` takes it, `0600`, no read
back, no logging, fingerprint only. `ssh` is given it alongside this node's own
key with `IdentityFile`, resolved at each launch so adding or removing it takes
effect on the next run.

The cost is stated where an operator reads it rather than in a footnote: that
key is root on every machine that trusts it. The mitigation is that it is
visible, revocable in one click, and temporary by design.

Host keys are the other half and get the same treatment. `ssh-keyscan` is trust
on first use, so the scan reports fingerprints and writes nothing, and an
operator compares them against the machines before accepting. Accepting is what
writes. `StrictHostKeyChecking=no`, which several real inventories carry in
`ansible_ssh_common_args`, would have made all of this unnecessary and pointless
at the same time.

Two things this deliberately does not do. It does not generate a key and install
it on the peers, which would need the peers' cooperation and is the handshake.
And it does not accept a passphrase protected key: nothing here can type a
passphrase during a run at three in the morning, and storing the passphrase next
to the key it protects is a decision dressed as a feature.

<a id="d16"></a>
## D16 - Superseded by [D20](#d20): the guided form and the file are both editors, on the same page

Kept here for its reasoning, which [D20](#d20) answers point by point after the
form met the workflow it was built for. The page split it describes still
holds.

Once the inventory could be edited as a file, the per machine form looked
redundant, and the question was asked directly: why is there a machine section
inside the inventory page at all?

It is not redundant, and what it holds is everything a text area cannot:

- **discovery.** The interface selector lists the NICs this machine actually
  has, with link state and PTP capability; the disks come with their stable
  `by-path` name; the CPU count is what `isolcpus` is chosen against. Nobody
  types `eno12429` into a text area without first knowing it exists.
- **values that must not be typed.** `grub_password` has to be a PBKDF2 hash.
  The form takes the password once and stores only the hash. By hand it means
  running `grub-mkpasswd-pbkdf2` in a shell, and a password typed in clear into
  the file is in the git history for good.
- **guard rails.** `isolcpus` behind a collapsed expert section, CPU 0 refused,
  the machine's name typed out before a real time change.

On a machine fresh from the ISO with an empty inventory, the form **is** the
commissioning path. For a site arriving with a complete inventory it is nearly
useless, which is exactly why it felt redundant to the first site that did.

What was actually wrong was the page: two editors of one file stacked on each
other, under a heading that read like "this machine's settings" while it edited
YAML. So the page split along the line the whole design already draws:

| Page | Question |
|---|---|
| `/inventory` | What should these machines be? The folder and its history |
| `/deployment` | What makes it so? The site key, the host keys, and the runs |

The related request was for a "system configuration" tab, for fixing a machine
when the ISO got something wrong. It is answered by `/inventory` plus `/deployment`
and by nothing else, because **there is no path in this design where the UI
writes to a machine's files.** A wrong administration address is fixed by
declaring the right one and applying, which is the ordinary commissioning flow
and the reason reachability is not a commit rule. What genuinely cannot be
fixed from here is a missing `ansible` account or a missing key, since the
service refuses to create an account nobody reviewed. That is a console job or
a reinstall, and saying so is better than a button that half works.


<a id="d17"></a>
## D17 - Settled: the inventory is a folder, mounted where a control machine would put it

The first real inventory this service met uploads two quadlets:

```yaml
upload_extra_files_upload_files:
  - { src: '../inventories_private/node-exporter.container.j2', dest: '/etc/containers/systemd/node-exporter.container', mode: "0644" }
  - { src: '../inventories_private/nginxquadlet.container', dest: '/etc/containers/systemd/nginxquadlet.container', mode: "0644" }
```

That is an ordinary inventory. A dozen roles take a path to a file the control
machine holds: `iptables_rules_path`, `iptables_rules_template_path`,
`syslog_conf_template` and the three syslog certificates, `cephadm_spec_path`,
`configure_hypervisor_tuned_path`, `hosts_path`, `update_swu_image_path`,
`vm_disk`, `vm_template`, `additional_disk`, `cloud_init.user_data_file`. A
repository holding `inventory.yaml` and nothing else describes machines that no
playbook run from here could converge.

So the repository holds a **folder**, and every file in it is versioned with the
inventory: one commit per upload, `git log` as the audit trail, `git revert` as
the rollback, the export carrying all of it.

Where the folder is mounted at run time is the part that had to be discovered
rather than decided. When Ansible resolves a relative `src`, the anchors it uses
are the role's own directories and **the directory the playbook sits in**
(`DataLoader.path_dwim_relative_stack`). The directory holding the inventory has
no say in it, and neither does the working directory or the command line. On a
control machine that is a checkout of `seapath-ansible`, the playbooks are in
`<checkout>/playbooks`, so `../inventories_private/x` means
`<checkout>/inventories_private/x`, and that is the convention every inventory
in the field is written against. Run out of the installed collection, the same
path means a file inside `seapath.ansible`, which the site does not own and
`galaxy.yml` does not ship.

Three ways out were considered:

| Option | Why not |
|---|---|
| Rewrite the paths on import | The service would edit an inventory nobody asked it to edit, against everything [D14](#d14) settles |
| Require absolute paths under `/etc/seapath/inventory` | Every existing inventory has to be rewritten by hand, and the exported one no longer runs on a control machine |
| Copy the site's files into the image's collection | Writes into the tree whose fingerprint identifies the code a run used |

What ships instead is a **mirror of the collection, per run**, in the run
directory: one symlink per entry of the installed collection, the site's folder
overlaid at its root, and `ANSIBLE_COLLECTIONS_PATH` naming the mirror before
the image's own root so the dependency collections still resolve. The playbook
is still addressed by its fully qualified name.

`playbooks/` inside the mirror is a real directory holding one symlink per
playbook, and that detail is the whole trick: `..` is resolved by the kernel
after a symlink, so a symlinked `playbooks/` would send every relative `src`
straight back into the installed collection.

The result is that a path means the same thing here as on a control machine,
which is the property this service has claimed since its first page and could
not previously honour for anything but the inventory itself. `tests/test_run_staging.py`
ends by handing the staged tree to a real `ansible-playbook`, with the `copy`
task of the real `upload_extra_files` role and the `src` quoted above, and
asserting the file arrived. Ansible is the only authority on how Ansible
resolves a path.

Two consequences worth stating:

- **A run copies the folder rather than pointing at it.** The repository moves
  on and the trace must not, which is the reason a run has kept a copy of the
  inventory since the first version. The copy is what the mirror overlays.
- **A file the inventory names and nothing holds is a warning, never a
  refusal.** Committing the variable before uploading the file is an ordinary
  order of work. `GET /inventory/references` answers where each path resolves,
  and where a missing one should be uploaded, which is worth more than a
  refusal: the alternative is finding out three minutes into a convergence,
  from a task that failed on every host at once because `any_errors_fatal` is
  on.

<a id="d18"></a>
## D18 - Settled: the large files live beside the repository

`vm_disk: "../files/guest.qcow2"` names the same kind of thing as a quadlet
does, resolves the same way, and has to be in the same tree at run time. Putting
it in git is where the resemblance has to stop. A twenty gigabyte image in a
repository stays in its history forever, one copy per upload, and takes the
export, the clone and the whole "the inventory is a small git repository" idea
with it. `git-lfs` is not on a SEAPATH node and adding it would put the desired
state behind a server that has to be reachable.

So there are two stores, and a run overlays both under the same root:

| Store | Holds | Answers to |
|---|---|---|
| `/etc/seapath/inventory` | The inventory and the configuration files it names, up to 4 MB each | `git log`, `git revert`, the export |
| `/var/lib/seapath-webui/artefacts` | VM images, archives, anything larger | The run record, which lists what it staged |

The cost is stated rather than hidden: **a change to an artefact leaves no trace
in the history, and the export carries the desired state without the images it
names.** What remains is the run record, which lists every file the run was
given with its size and its store, so "which image did that run actually push"
has an answer even though `git log` has nothing to say about it.

The limit between the two is a size rather than a file type. A file over the
limit is refused by the versioned folder with the artefacts named in the
refusal, because the alternative is an operator who cannot tell why one upload
worked and another did not.

<a id="d19"></a>
## D19 - Settled: the shell is served here, over the connection a run makes

[SPEC.md](../SPEC.md) put the shell with Cockpit, and this takes it back. The
node view has a button that opens a terminal on the machine the service runs
on, in the browser, beside the readings the same page shows.

The reasoning is that the alternative was worse in the one way that matters
here. Sending an operator to Cockpit for a shell means a second service, a
second port, a second authentication and a second certificate to trust, at the
moment when what is wanted is one command on the machine already on screen. The
first minutes of a node are exactly when something is wrong with it, and D6
exists because that machine must be usable from a browser before anything has
converged.

What keeps this from being a hole in [D1](#d1---settled-the-ui-edits-the-inventory-it-does-not-configure-machines):

- **It opens no access this service did not already have.** The console is one
  `ssh` to the `ansible` account with the key the self trust provisioned, over
  the loopback, with the `known_hosts` the startup wrote. That is the
  connection every run makes. A console gives what `ansible-runner` is given,
  and this service holds no other credential to offer.
- **It costs one option on one line.** `restrict` forbids a terminal, so the
  self relation carries `pty` after it and a peer relation does not. That was
  found the way these things are found: the first console on a real machine
  answered "PTY allocation request failed on channel 0". The option grants
  nothing that key could not already do, since it carries no `command=` and
  can spawn a pty of its own, and the startup rewrites the line, so an
  existing node picks it up when the service restarts.
- **It configures nothing.** The service still writes only the inventory and
  the trust material. What an operator types is theirs, and the panel says, on
  every open, that it is invisible to the inventory and undone by the next run
  that touches it.
- **It is bounded.** The container spawns the client the image already carries,
  in a pseudo terminal, with `BatchMode` so a refused key cannot become a
  prompt nobody can answer, without the multiplexed connection a run holds
  open, and with the ssh client configuration ignored so the connection is what
  the command line says it is. Sessions are capped and idle ones are closed.

The cost, stated rather than hidden: **the `ansible` account may run `/bin/sh`
as root with no password, so a console is root on this node.** The rule is the
ISO's `NOPASSWD:EXEC:SETENV: /bin/sh` and nothing wider: `sudo sh` is root,
while `sudo systemctl ...` or `sudo -s` under bash asks for a password nobody
has. It changes how an operator gets there and nothing about where they end
up. That is what fixes the default at
`admin`, and the rule it follows is that a console hands out the access the
role already commands and nothing beyond it:

| Role | What it can do through the API | A shell as `ansible` |
|---|---|---|
| `seapath-viewer` | GET requests, nothing else | root, from a read only account |
| `seapath-operator` | the above, plus cancelling a run | root, from one extra verb |
| `seapath-admin` | launch runs, write the inventory, the trust operations | what a run already runs as, on every machine of the inventory |

An admin loses nothing by being handed a shell, since `POST /runs` already
executes `ansible-playbook` as that account with that `sudo` on every machine
the inventory declares. For the other two the console would be the thing that
grants root, which is a decision no service should make on a site's behalf.

The first version of this decision defaulted to `viewer`, on the argument that
someone who can sign in here can already ssh to the machine. The argument does
not hold. Signing in proves the account authenticates against PAM and sits in
a SEAPATH group; it says nothing about that account holding `sudo`. The groups
are supplementary ones, added to ordinary Unix accounts by
`usermod --append --groups seapath-viewer alice`, and the console does not
offer alice a shell as alice: it offers one as `ansible`. Read only in the UI
and root on the hypervisor were one `usermod` apart, which is the opposite of
what putting somebody in `seapath-viewer` is meant to express.

`SEAPATH_WEBUI_CONSOLE_MIN_ROLE` still moves the bar in both directions, and
`SEAPATH_WEBUI_CONSOLE_ENABLED=0` turns the endpoint off along with the button.
A site that wants every account to reach a shell lowers it knowingly, which is
a different act from inheriting it.

The audit story is honest and thin. `git log` records who changed the desired
state and a run record records who launched it; a shell records neither, so
what exists is a journal line naming the account that opened the console and
one naming its exit. That is the whole trace, which is the reason the panel
says what it says.

This decision covers the shell on **this** node. [D51](#d51) extends it to the
other machines and to the guests a run reaches over SSH. A serial or VNC
console into a guest is still [D5](#d5---open-vm-console): it is a proxy into a
machine through libvirt, which no run ever uses.
<a id="d20"></a>
## D20 - Settled: the inventory page is an editor over the folder, and the form is gone

[D16](#d16) kept the guided form beside the file and argued that what it held
could not be typed into a text area. Use answered it: the operator's whole
workflow was "Edit the inventory file" and save. The form modelled eleven
variables of a file that holds fifty, so the page offered two ways to change
one file, agreeing about a fraction of it, under a heading that read like a
machine's settings.

SEAPATH configures a machine through an inventory, standalone included. The
page is now the shape of what it edits: the folder on the left, the open file
on the right, and the acts a folder has. Open, edit, save, add, delete, each
one a commit.

What that costs, named rather than discovered:

- **Discovery no longer fills fields in.** It fills the file instead: "Propose
  a standalone inventory" renders what this machine describes for itself,
  through `GET /inventory/proposed`, into the editor as an unsaved candidate.
  That is the seed of first boot offered at any time, and it covers the machine
  re-cabled since installation as well as the one whose discovery failed then.
  The NIC names, the disks by their stable path and the CPU count are also on
  `/`, which is the page that answers what this machine is, and an operator
  writing `eno12429` reads them there.
- **`grub_password` has to be hashed elsewhere.** `grub-mkpasswd-pbkdf2`, or
  `PATCH /inventory/hosts/{name}` with `grub_password_plain`, which hashes it
  and commits only the hash. Typing a password into the file in clear puts it
  in the git history for good, and the file editor cannot stop that.
- **The expert section went with the form**, so `isolcpus` is typed like every
  other variable. The rule it served, that the UI never makes a real time
  relevant change look routine, now lives entirely where the machine actually
  changes: the apply confirmation on `/deployment`, which names the disruption and
  the machines before anything runs. Editing the file changes no machine.

What the page gained is the folder. Every file the inventory names is listed,
editable in place, and the ones it names that nothing here holds are listed
too, in the colour of a warning: a missing quadlet is a convergence that stops
at the task copying it, on every host at once, and the answer is now one click
rather than a search.

<a id="d21"></a>
## D21 - Settled: the catalogue is the collection, read, with the reviewed entries on top

The catalogue was thirteen entries written by hand against one version of
`seapath-ansible`. The collection ships thirty-five playbooks. An operator told
to run `seapath_setup_prerequisitesdebian` opened the page and did not find it,
and nothing on the page said whether it was missing, forbidden or simply
unknown here. A list that answers "what can this node run" with a subset chosen
in another repository, months earlier, is a list an operator cannot trust.

So the list is now the collection. `analysis.py` opens every playbook the
installed collection carries, follows its `import_playbook` chain and its
roles, and derives what the UI has to know before it may offer a button: the
groups the plays target, what check mode is worth, whether it reboots and
behind which variable, and the variables the playbook refuses to start without.
The reviewed entries keep every word: where one exists, its prose and its
judgement win whole, and analysis is attached beside it as counts.

The two disagree, and the disagreement is instructive rather than alarming.
`seapath_setup_snmp` is reviewed `full`; the reader finds one command in its
role chain and says `partial`. Both are right. The command detects the
distribution and writes nothing, which a human knows and a counter cannot.
That asymmetry is the whole reason the reviewed value wins.

What the reader refuses to do:

- **It offers no `ci_*` or `test_*` playbook.** They reinstall an ISO, restore
  a snapshot, reboot on a USB drive. They build a machine from nothing, and no
  reading of a YAML file makes them safe next to the network configuration.
- **It guesses no variable.** A playbook that needs `machine_to_update` is
  listed, with the variable named, and stays unavailable: a free text field
  wired to an Ansible run is the extra vars box this service refuses to have,
  and typing a value into it is how a UI becomes a shell.
- **It withdraws a check it cannot make useful.** Whether a preview would
  crash on a task reading the output of a skipped command is answerable, and
  the answer fired on twenty of twenty-six playbooks: nearly all of them import
  `detect_seapath_distro`, which reads the `rc` of a `grep` inside a block
  guarded by a condition that is almost never true. A warning on three quarters
  of a list is not a warning.
- **It guesses no polarity.** A reboot behind `skip_reboot_setup` is gated and
  the checkbox is offered. A reboot behind any other condition is reported as a
  reboot, because a checkbox reading "converge without rebooting" that reboots
  a substation hypervisor is worse than a warning that overstates.

An entry nobody reviewed is marked as such in the list, under its own heading,
and its description says in its first sentence that it was counted rather than
written. The way to promote one is to read the playbook and add it to
`CATALOGUE`, which is the same deliberate act it always was. What changed is
that not having done it yet no longer hides the playbook. The five
`prerequisites` playbooks were promoted that way, and section 4 of
[playbooks.md](playbooks.md) carries what reading them found.

The reader turned out to be worth having as a second opinion on the reviewed
entries too. `seapath_setup_network` was described as playing cluster and
standalone machines; it also plays `hypervisors`, for the SR-IOV pools and the
NIC IRQ affinity, and the scope line an operator read before confirming an
apply was wrong by two plays. Two tests now hold that line, skipped where no
collection is installed and run where one is: no reviewed entry may understate
the machines it plays, and none may say a playbook does not reboot when it
does. Both are the dangerous direction, and both are exactly what a human
writing thirteen entries by hand gets wrong.


<a id="d22"></a>
## D22 - Settled: the prerequisites are filtered by what this machine runs

The five `prerequisites` playbooks are the only entries in the catalogue where
picking the wrong one is both easy and silent. `seapath_setup_main` chooses
between them after `detect_seapath_distro`; launched on their own they choose
nothing, and the Debian one runs `configure_seapath_distro` with `update-grub`
on whatever it reaches.

The node view already reads `/etc/os-release`, so the service knows which of
the five distributions this machine runs. It now uses that to refuse the other
four, with a sentence naming both distributions. The reasoning that makes this
sound rather than convenient: a run plays every machine the playbook's pattern
matches, this node among them, so a playbook for another distribution is wrong
for at least this machine whatever the others run. [D39](#d39) narrows a run to
a group or a machine and leaves this check where it is, for the reason it
records.

Two silences are deliberate, and both leave the entry available:

- **An unreadable `/etc/os-release` blocks nothing.** Refusing all five because
  the container was mounted without `/run/host/etc` is a worse failure than the
  one the check guards against, and it would be indistinguishable from a
  catalogue bug.
- **An inventory that does not declare this node blocks nothing.** The check
  rests entirely on this machine being one of the machines the run plays. Where
  it is not, the service knows nothing about the distributions involved and
  says nothing.

What this is not is a claim about the other machines. The service reads one
`/etc/os-release`, its own. An inventory mixing distributions still needs
`seapath_setup_main`, and the note on every one of the five says so.


<a id="d23"></a>
## D23 - Open: the collection is updated as an artefact, the image by a playbook

Everything a run executes is built into the image. The collection is cloned and
installed by a dedicated stage, its version is stamped at build time, and the
quadlet points at `:latest`. [deployment.md](deployment.md) draws the
consequence and states it plainly: the image has to be released in step with
SEAPATH. A site that needs one corrected playbook waits for an image build, a
push, a pull and a restart of the service.

Two different objects are frozen in there, and they deserve different answers:
the **collection**, which is what a run executes, and the **image**, which is
this service.

### The collection: a volume, fed by the artefact store

**Recommendation: move the collection out of the image and into a volume**,
with the image keeping the one it builds as the fallback under
`/opt/ansible/collections`. Where the volume carries a collection, it wins.

The code is most of the way there already, and that is the argument rather than
a coincidence:

| Piece | Where | What it already does |
|---|---|---|
| The root is a setting | `app/core/settings.py`, `SEAPATH_WEBUI_COLLECTIONS_PATH` | A source checkout is already pointed elsewhere |
| The version is observed | `RunService.collection_version`, `app/runs/service.py` | Read from `FILES.json` on disk at launch, so a run records the code it ran rather than the code the image shipped |
| The roots stack | `app/runs/staging.py` | `ANSIBLE_COLLECTIONS_PATH` already takes a list, so a site collection layers over the image's |
| An unknown collection is survivable | [D12](#d12), [D21](#d21) | A missing entry is offered as unavailable, and a playbook nobody reviewed is offered as read from the collection |

That last row is what makes this safe. The service was already written for a
collection released on its own schedule, so a 2.0.1 dropped underneath it lands
as reviewed entries where a fiche exists and counted entries everywhere else,
which is the behaviour [D21](#d21) chose on purpose.

Delivery is the artefact store, [D18](#d18). A substation hypervisor may have
no route to a registry and no route to GitHub, so the transport that has to
work is a file: `ansible-galaxy collection build` produces a tarball, an
administrator uploads it the way a VM image is uploaded, the service verifies a
sha256 against what the upload declared, installs it into the volume and reads
the new fingerprint. No registry to reach, no image to build, and the node's
network is not involved at all.

The trace needs a home. A run already records the fingerprint it used, so the
history stays true with no work. What has no home yet is the installation
itself, meaning who replaced the collection and when. The inventory repository
is the audit trail of this service, so an empty commit there is the cheapest
answer that keeps one place to look.

*Recommendation followed.* The service reads two roots and runs one whole, the
site's where it holds a collection, and says in the journal when that is what
is running. `PUT /api/v1/collection` takes the archive, inspects it, seeds the
new tree from the image's so it stays self contained, unpacks with
`ansible-galaxy` and renames it over the live one. It takes the run lock, so
nothing is swapped under a convergence, and the root is resolved at every
access, so the next run executes what just landed with no restart. `DELETE`
falls back to the image's collection, which is the undo that makes installing
on a live node safe to attempt. The volume is the state volume the quadlet
already mounts, so this asked for no new mount and no new host surface.

### The image: a playbook, over the SSH path that already exists

**Recommendation: the service updates itself the way it changes anything else,
by running a playbook against its own machine.** The image reference becomes an
inventory variable, the `deploy_seapath_webui` role at M5 templates the quadlet
from it, and `ansible-runner` reaches `localhost` over the SSH connection every
other run uses. Nothing new is granted to the container, and the rule of
[AGENTS.md](../AGENTS.md) holds: a machine changes because a playbook changed
it.

Three things this has to get right:

- **Pin the tag first.** The quadlet ships `Image=...:latest` today, which makes
  "which code ran here" unanswerable from the machine. Every line of this
  decision rests on the reference being exact.
- **The killer has to survive the victim.** The task restarts the unit, the
  container dies, the SSH session dies with it, and the run never records its
  own end. The restart therefore has to be detached from the run that asks for
  it, with `systemd-run --unit=... --no-block` or an `async` task polled zero
  times, so the pull and the restart happen after the run has finished writing
  its trace.
- **Refuse while a run is in flight.** [D9](#d9) keeps `ansible-runner` in the
  service process, so restarting the service kills whatever it is applying to a
  live hypervisor. The precondition is the same shape as `peer_reachable`, and
  the confirmation names the interruption like every other one here.

*Recommendation followed, for the half that belongs to this repository.* The
tag is pinned, `seapath_webui_image` is the variable, and the catalogue carries
`seapath_setup_deploy_seapath_webui` with what it costs written into the
confirmation. `GET /api/v1/node/update` reports the version answering next to
the one the inventory names for this machine, since an operator who edits the
variable and never applies it has changed nothing. A run of that entry ends
without a final status on the machine it was launched from, and the record says
that is what applying it looks like rather than calling it a failure. The role
itself, with the detached restart that lets the run reach its last task, lands
with M5 and its contract is written down in
[deployment.md](deployment.md#the-one-constraint-the-role-has-to-honour-the-restart-is-detached).

Which versions exist is asked of the registry the reference already names.
`GET /api/v1/node/update/latest` reads the tag list of that repository over
HTTPS, orders the tags carrying a version and reports the highest one.
`POST /api/v1/node/update` writes it as the tag of every machine that names an
image, keeping each machine's repository, and produces a commit like every
other change to the desired state. The tag goes on the group that already
carries the variable when the pin covers every machine of that group and they
pull from one repository, and the host lines repeating the value are removed.
The editor overrides on the host because a form edits one machine, and a pin
writes them all: that rule applied here leaves the group naming a version
nobody runs, a second answer to "which code is this machine meant to run"
waiting for somebody to delete a host line. The two acts stay two: the commit
stands on its own, and applying it is the catalogue entry with the
confirmation every convergence gets, naming the machines and the interruption.
The registry is asked once when an administrator's session opens, then on a
click, and never again on page load, since asking leaves the machine. A
substation hypervisor may have no route to one, and a registry that cannot be
reached is a sentence rather than a page that fails: in the title of the button
for the question the session asked on its own, in a banner for the one an
operator asked.

The pin is seeded rather than typed. The read only adapter reads the image
reference out of the quadlet installed on the machine, and the seed inventory
writes it into `seapath_webui_image`, resolving the `latest` the ISO installs to
the version answering. So a node nobody has edited already names the code it is
meant to run, and the role's default stopped carrying a version: a default
pinned by hand rots, and rots into a downgrade of every machine an ISO installed
on something newer. What a site pins stays a site's decision, and it is written
where every other decision about a machine is written.

**An update whose role changed takes two applies, and the page says so.** The
collection travels in the image, so the run that installs a version is played
by the version before it, with the role that one carries. The new image then
starts under the old unit: 0.3.267 raised its CPU quota and answered for two
hours under the previous one, with nothing on any page to tell. The role signs
the unit with a hash of the three files that decide its content, handed to the
container as `SEAPATH_WEBUI_UNIT_ROLE`. The service hashes the same files in
the collection a run would execute, and offers one more apply when the two
differ. A unit with no signature is left alone: the ISO drops one, and a site
may have written its own.

Rendering the unit here to compare it with the one in place was refused. It
would reimplement the role, variables and facts included. Launching the second
run without asking was refused too: it restarts the service, and a convergence
is an operator's act.

### What is refused, and what stays available

`podman-auto-update` alone is refused as the answer. `AutoUpdate=registry` on
the container and the shipped timer would work, with the host's systemd doing
the pull and the restart and the container asking for nothing, which is the
appealing part. It is a timer, so nobody decides, nobody confirms, and it can
restart the service in the middle of an apply. A site that wants it can enable
it, and this service should keep the label out of the quadlet it ships.

The podman socket stays refused. It is root on the host, and [D9](#d9) already
declined it for a weaker version of this same wish.

### What does not change

A run is still identified by the pair "inventory commit, collection version",
and that pair gets stronger here rather than weaker: the version stops being a
build label and becomes a fingerprint of what is on disk, which it already is
in the code. What moves is the schedule. The collection stops being tied to the
release of this image, and the image stops being something an operator updates
by hand on a machine they had to ssh into.

<a id="d24"></a>
## D24 - Settled: the real time measurement runs on the target, over SSH

`rtperfui` is a separate node local service that measures real time
performance: `cyclictest`, `hwlatdetect`, a page of system checks, and a CPU
map showing which VM each core is pinned to. Its four tabs are useful and its
job is one this service should carry, so the question was how to absorb it
rather than whether to.

The obstacle is one line of its quadlet, and that line is load bearing:

```ini
PodmanArgs=--privileged
AddCapability=CAP_SYS_NICE
Ulimit=rtprio=99
```

`cyclictest` measures scheduling latency, so it must run at real time priority
on the machine being measured. `rtperfui` runs it inside its own container and
pays for that with `--privileged` and `rtprio=99`. This service's quadlet says
the opposite in its own comment: `CPUAffinity` on the housekeeping set,
a `CPUQuota`, `Nice=5`, "the exact opposite of the rtperfui quadlet". Porting
the code as it stands means granting real time privileges to the container that
serves the management UI on a substation hypervisor, where it would compete
with the guests it exists to describe. Two services on one machine, one of them
privileged, is the same problem wearing a second port number.

**The measurement is an Ansible run.** SEAPATH already ships a `cyclictest`
role, and this service already reaches every node over SSH, the local one
included ([D1](#d1)). So `cyclictest` executes on the target through
`ansible-runner`, the role fetches its histogram to the controller, and this
service parses the artefact and charts it. What runs inside the container is a
regular expression.

That buys three things beyond the privileges:

- **Every machine, rather than this one.** `rtperfui` measures the node it runs
  on. A run plays every machine the inventory declares, so a three node cluster
  is measured in one act and compared in one view.
- **One lock, one history, one confirmation.** Loading three hypervisors at
  SCHED_FIFO 90 is exactly the kind of act the run lock and the naming
  confirmation exist for. A second subsystem with its own launch path would
  have neither, and could start while a convergence is in flight.
- **The measurement carries its desired state.** A run records the inventory
  commit it was produced from, so a latency figure is filed against the
  isolation that produced it. A number with no idea what the machine was
  configured as is an anecdote.

### What the four tabs became

| `rtperfui` | Here |
|---|---|
| `cyclictest` | A catalogue entry, run through Ansible, histogram parsed from the fetched artefact and charted on `/realtime` |
| `systemcheck` | The conformance report on `/realtime`, with every check that has an inventory variable behind it compared against the inventory rather than against an opinion |
| `seapath`, the CPU map | The core grouped map on `/realtime`, drawn from `/node/cpu`. The per VM colouring waits for M2, which is when VM definitions enter the inventory |
| `hwlatdetect` | A role and a playbook written for `seapath-ansible`, and a second catalogue entry here |

`systemcheck` is the tab that gained the most from moving. It ran ten checks
and judged each against a fixed opinion, which is all a standalone tool can do.
Here, `isolcpus` and the tuned profile it selects are declared in the
inventory, so those two become **conformance**: the machine is compared with
what it was told, and the commonest finding is a machine converged and never
rebooted, which the kernel's boot-time reading of `isolcpus` makes invisible
any other way. That is the one thing [D13](#d13) says this service can add that
`prometheus-node-exporter` cannot. The other eight stay **advice**, reported
with what they cost and never as a failure: nothing in a SEAPATH inventory has
an opinion about SMT, and a red badge over a site's own decision would be this
service voting.

The reading costs the container no new mount. The tuned profile comes from
`/etc/tuned/active_profile` through the host `/etc` that PAM already needs at
`/run/host/etc`, and everything else is the container's own `/proc` or the read
only `/sys`. `/run/tuned`, which is the daemon's running profile, stays refused
by the test in `test_packaging.py`: the configured profile is what an inventory
can be held against, and the running one is live state.

The CPU map is worth one note. `rtperfui` reads the Pacemaker CIB and pulls
each VM's libvirt XML out of Ceph RBD metadata, falling back to `nsenter` into
PID 1 when it cannot reach `cibadmin`. None of that is carried: resource
placement is live state by [D13](#d13)'s definition, and `nsenter` into the
host's namespaces is a larger version of the route [D9](#d9) already declined.
What the map shows is the topology and the isolated set, which is what an
operator reads while choosing an isolation. Per VM pinning arrives with M2,
from the VM definitions in the inventory, which is the declarative side of the
same question.

### What was written upstream to make this possible

Neither measurement was reachable as a playbook. `cyclictest` had a role, used
only from `ci_all_machines_tests.yaml`, which runs it after the Yocto
functional tests and is therefore unusable on a Debian machine or on a running
deployment. `hwlatdetect` had no role at all.

Both now exist in `seapath-ansible`: `test_run_cyclictest.yaml` wraps the
existing role, and `hwlatdetect` is a new role plus `test_run_hwlatdetect.yaml`.
Writing them there rather than carrying the commands here is the same decision
as everything else in this document: what a machine runs comes from the
collection the CI tests, and a measurement is no exception. Where a site pins a
collection that predates them, both entries report themselves unavailable
through `playbook_present`, which is what [D12](#d12) prescribes.

`hwlatdetect` earns its place next to `cyclictest` rather than inside it,
because only one of the two has anything to do with the inventory. Every
conformance check on this page reads something the kernel knows, and an SMI is
what the kernel is never told about. So a machine that passes every check and
still misses its deadline is either a firmware problem or a configuration one,
and this is the only measurement that separates them. Nothing in an inventory
reaches it, and the page says so: the fix is in the BIOS.

The role records the absence of the `hwlat` tracer in its fetched result
instead of failing. A measurement plays every machine the inventory declares
and the collection sets `any_errors_fatal`, so a kernel built without
`CONFIG_HWLAT_TRACER` would otherwise take down a run that has already loaded
the others. The page keeps that case visibly apart from a clean result:
reporting an unmeasurable machine as a machine with no interruptions would tell
an operator their firmware is clean when nobody looked.

### The consequence for `rtperfui`

It can be retired. All four of its tabs are answered here or by something that
already existed: `cyclictest` and `hwlatdetect` as runs, `systemcheck` as the
conformance report, and the CPU map by [D25](#d25), which found that
`seapath-alloc` had already removed the problem that map was drawing.

Retiring it is the point rather than a side effect: a second web service on
every hypervisor, privileged, with its own port and its own trust story, is
host surface this design spent considerable effort not having.

<a id="d25"></a>
## D25 - Settled: the per VM CPU map is dropped, because seapath-alloc removed the problem it drew

[D24](#d24) deferred `rtperfui`'s per VM CPU map to M2, on the grounds that it
needed VM definitions in the inventory. That reading was wrong about what the
map was for, and reading `deploy_seapath_alloc` is what corrected it.

### What the map was working around

In `rtperfui`, a core's occupant is answered by correlating two remote sources:
the Pacemaker CIB says which node a VM is running on, and the VM's libvirt XML,
fetched out of Ceph RBD image metadata, says which cores its `<cputune>` asked
for. The tool also falls back to `nsenter` into PID 1 when it cannot reach
`cibadmin` from its container.

That machinery exists because of a fact that is no longer true: pinning was
**declared statically in the libvirt XML**, so the XML lived with the disk in
Ceph, and **placement was decided by Pacemaker**, so answering "which core is
this VM on" meant first answering "which node is this VM on". Two remote
lookups for a question about one machine.

`seapath-alloc` deleted both halves. Pinning is now decided **locally, at VM
start and at every migration**, by the node the VM landed on, and the result is
read back from `/proc`. `ARCHITECTURE.md` states the principle: *no daemon, no
persistent allocation database, the kernel is always the source of truth*. So
there is nothing to correlate across a cluster any more. The user's reading is
right, and it goes further than deferring the feature.

### Why the map does not move here either

Two reasons, and either is sufficient.

**It cannot be read from this container.** `status.collect()` derives occupancy
from `/proc/*/task/*/status`, the affinity of every QEMU thread on the machine.
This container has its own PID namespace and sees none of them.
[AGENTS.md](../AGENTS.md) forbids `--pid=host` by name, which is precisely the
mount-and-namespace fight [D13](#d13) refused, and `rtperfui`'s `nsenter`
fallback is a larger version of the route [D9](#d9) already declined.

**It is already published.** `seapath-alloc export` writes
`/var/lib/prometheus/node_exporter/seapath-alloc.prom`, served by the
`node_exporter` every SEAPATH node runs, and the repository ships two Grafana
dashboards for it. Which core a VM's vCPU landed on *this boot, after this
migration* is live state by [D13](#d13)'s own definition, it is collected with
history, and it is alerted on. A page in a browser nobody has open would be a
second source of truth for it, worse in every respect.

So what stays on the Real time page is the topology and the isolated set:
which cores exist, which are isolated, and which physical core each thread
belongs to. That is what a machine **is**, it comes from the read only `/sys`
this container already has, and it is what an operator reads while choosing an
isolation.

### What this service should interface with instead

The **declarative** half, which is the half Prometheus cannot answer and the
half that belongs in an inventory. `deploy_vms_cluster` and
`deploy_vms_standalone` already take a `seapath_alloc` variable per VM,
carried to the machine as RBD image metadata (`_seapath_alloc`) in a cluster or
as `/etc/seapath/alloc.d/<vm>.yaml` on a standalone node. It is an ordinary
inventory variable applied by an ordinary Ansible run, which is exactly the
shape this service exists to edit.

That gives M2 a sharper target than "a CPU map with VM colours":

- **Edit `seapath_alloc`** with the rest of the VM's definition, as
  inventory, validated against the profile schema `config.py` documents.
- **Report conformance**, which is the question no exporter answers: does this
  node's pool match what the profiles asked for. `seapath-alloc` already
  computes the answer and exports it as `seapath_alloc_active_fallbacks`: a
  *hard* fallback means an actor that asked for isolation is running on
  housekeeping cores. That is a machine failing to deliver its declared state,
  and saying so belongs on the conformance list beside `isolcpus` and the tuned
  profile.

Neither is built yet, and both are M2. What is settled here is the direction:
this service edits the profile and checks the outcome against it, and never
draws the placement.

<a id="d26"></a>
## D26 - Settled: the pool is read from each node's exporter, and the page aggregates the cluster

[D25](#d25) dropped the per VM CPU map on two grounds: this container cannot
see the threads, and the placement is live state that
`prometheus-node-exporter` already publishes. Both facts are still true. The
conclusion drawn from them was wrong, and the page proved it: a map showing
only isolated against housekeeping repeats a row of the conformance list and
tells an operator nothing they did not already have.

What D25 missed is that reading the exporter and duplicating it are opposites.

### Asking rather than computing

`seapath-alloc` derives occupancy from the affinity of every QEMU thread in
`/proc`, which is exactly the reading this container cannot make. It runs on
the host, sees all of it, and writes `seapath_alloc_cpu_detail` to a Prometheus
textfile every fifteen seconds. `node_exporter` serves that on port 9100 on
every SEAPATH machine, because `deploy_prometheus_exporters` puts it there and
[PROMETHEUS.md](https://github.com/seapath/ansible/blob/seapathalloc/roles/seapath_alloc/PROMETHEUS.md)
tells a site to scrape it.

So this service asks. One HTTP GET per node, no mount, no privilege, no route
to a host daemon, and nothing computed twice. The metric carries everything the
Grafana dashboard the collection ships draws with: the CPU, whether it is
isolated, its physical core and HT sibling, its state, the actor on it, and the
members of a shared slot.

That is a narrower thing than the observation plane [D13](#d13) removed. D13
refused a **second source of truth** for live state, and the cost it refused was
a route from this container to the host's systemd. Reading a published
exposition is neither: the exporter stays the source, Prometheus stays the
history and the alerting, and this reads the current value into the page an
operator already has open.

Two properties keep it honest, and both are tested:

- **The reading carries its age.** The collector runs on a fifteen second
  timer, so the pool is never quite now, and a page implying otherwise would
  read as live for the whole minute after a node stopped exporting.
- **A node that cannot be reached is reported with its reason, beside the
  nodes that answered.** A cluster half built is the ordinary state of a
  cluster being built, and an exporter that answers without the seapath-alloc
  metrics is a different fault from an unreachable one, fixed by a different
  role. The page names which.

### The page aggregates, and that settles a scope question

The Real time page was incoherent about scope: the conformance list and the CPU
map read the local machine, while a measurement brought back one file per
machine because a measurement plays every machine the inventory declares. Two
answers were available, local only or cluster wide, and the pool decides it:
once every node's pool is on the page, showing one machine's measurement would
make the measurement the odd panel out.

So the page aggregates. The local node is marked and sorted first, because it
is the machine the operator is standing on and the one the conformance list is
still about.

**Two checks reach every node, and the rest stay local.** The exporter
publishes `isolated` per CPU, so the set each machine actually booted with
comes back from all of them, and `node_uname_info` carries the kernel. Those
two are compared against each node's own inventory entry beside its grid, and
the first is the one that matters most: `isolcpus` is read at boot, so a
machine converged and never rebooted reads exactly like one where the change
never happened, and until now that could only be caught on the node the browser
happened to be pointed at.

The other eight need a reading only the local node can make. The tuned profile,
transparent hugepages, the scheduler sysctls, the boot parameters and the
interrupt affinity are all files under `/sys` and `/proc` that no exporter
publishes. Extending them across the cluster means either running the checks on
each node over SSH, which turns a page refresh into a command execution, or
adding them to what SEAPATH exports, which is upstream work. The page says
which pane is which in its own heading rather than leaving the reader to infer
it.

> The second was written. [D27](#d27) adds those eight readings to what
> `seapath-alloc` publishes, and the whole conformance list now answers for
> every machine. The paragraph above is kept because it is the question D27
> answers.

### What was refused

**Querying Prometheus.** It would give history and one query for the whole
cluster. This repository deliberately does not deploy Prometheus and cannot
know its address: PROMETHEUS.md says it is shared across sites and its
configuration lives with the monitoring infrastructure. Asking each node
directly needs no address a site has not already given us, since the inventory
names every machine.

**An HTTP client dependency.** `urllib` makes this request, and an unused
dependency tree in a substation image is only its CVEs. The requests run in a
thread pool because the page waits on the slowest node, and three nodes in
series with one down is six seconds before anything renders.

**Reading the textfile through a mount.** `/var/lib/prometheus/node_exporter/`
would give the local node with one bind mount and no network. It answers for
one machine, which is the design this decision is moving away from, and it adds
host surface to avoid a request to a port the cluster already serves.

<a id="d27"></a>
## D27 - Settled: the tuning is published by the exporter, and the checks answer for every machine

[D26](#d26) left the Real time page split down the middle. The CPU pool came
from every node, and the conformance list came from the machine the browser
happened to be pointed at. The readings forced that split, and D26 named the
two ways out of it and left them for later.

Eight of the ten checks read files. The tuned profile is
`/etc/tuned/active_profile`, the throttling window is two sysctls, the hugepage
pools are directories under `/sys/kernel/mm`, the interrupt affinities are
masks under `/proc/irq`, and none of it is published by
`prometheus-node-exporter`. So the eight answered for one machine, and the
question an operator actually has is about three.

### The two ways out, and why the second one wins

**Run the checks on each node over SSH.** This service already reaches every
machine that way ([D1](#d1)), so it is a few lines. It turns a page refresh
into a command execution on live substation hypervisors, on a path that has no
run lock, no confirmation naming the machines, and no run record. Every other
thing this service does to a machine goes through `ansible-runner` for exactly
those three reasons, and a reading that quietly becomes an execution is how
that property is lost.

**Publish the readings.** `seapath-alloc` already runs on every node, on a
fifteen second timer, and already writes a Prometheus textfile that
`node_exporter` serves. Adding the tuning to what it writes costs one file read
per tick on a host the collector is already on, and turns the question into the
HTTP GET this service was already making for the pool.

The second is chosen, and the work is upstream: `conformance.py` in
`deploy_seapath_alloc`, publishing `seapath_rt_*` beside `seapath_alloc_*` in
the same file, under the same `node` job, with no new port, no new daemon and
no new scrape configuration. That is the same decision as [D24](#d24)'s: what a
machine runs and what a machine publishes come from the collection the CI
tests, and this service reads it.

It also pays for itself twice. The same metrics reach Prometheus, so a site
gets history and alerting on values that used to be visible only by logging
into the machine: a tuned profile selected but installed nowhere is an alert
rule now, and it was a phone call before.

### What the service does with it

One implementation of the checks, for every machine. `app/services/checks.py`
holds the ten and takes a `RealtimeReading` and a `CpuReading`, without caring
which machine they describe. `app/cluster/tuning.py` turns an exposition back
into those readings, and `app/hosts/local.py` reads them from this machine's
own files as it always did.

The local node keeps reading its own files rather than its exporter. It needs
no collector, it is never stale, and it answers on a machine where nothing has
been deployed yet, which is exactly the machine an operator reads the tuning of
before writing an isolation down. **Narrowed by [D36](#d36):** a local node
whose exporter published the block is judged on it like every other, and its
own files are what answers when there is nothing else.

The page becomes a matrix: one row per check, one column per machine, local
first. That is the shape the question has. Two nodes converged from the same
inventory answering differently is the finding, whatever the answers are, and a
list of one machine's ten answers had no way to express it.

### Three silences, kept apart

A cell with nothing in it is never a failed check, and there are three reasons
a machine has nothing to say. They are distinguished all the way from the
exporter to the page, because each is fixed by a different act:

| What happened | What it means | What fixes it |
|---|---|---|
| The node did not answer | The exporter is not up, or the machine is not | Deploy the exporters, or look at the machine |
| It answered with no `seapath_rt_*` | The collector predates the block | Upgrade the collection on that node |
| It answered with an empty label | It read, and there was nothing there | Read the check: it is a finding or it is not |

The exporter carries that distinction with two conventions, both tested there
and relied on here: an info family is published even when every reading in it
came back empty, and a numeric gauge is omitted rather than defaulted, because
every value it could carry is a legitimate one. `-1` is a correctly tuned
`sched_rt_runtime_us` and a hugepage pool of `0` is a real answer.

### What was refused

**Ten grey rows for a node with an old collector.** They read as ten failures
and bury the one act that fixes it. The node gets no rows and one sentence
naming the role.

**One series per interrupt.** A machine that keeps nothing off its isolated
cores has every interrupt reaching one, which would be hundreds of series per
node on every scrape, forever. The exporter names the first eight and publishes
the true count beside them, and the count is what the check reports.

**A second endpoint for the cluster conformance.** The pool and the tuning
arrive in one exposition, so the page asks each node once. A second endpoint
would have doubled what a page refresh costs a hypervisor to display two panels
of the same reading.

**Judging in the exporter.** It has no inventory and cannot have one: whether
`isolcpus=4-7` is right for a machine is a question about what that machine was
told, which lives in the repository this service writes. The collector reports
what it read, and the comparison stays here.

<a id="d28"></a>
## D28 - Settled: the Real time page is four views and a bar that summarises them

[D26](#d26) and [D27](#d27) made every panel of the Real time page answer for
the whole cluster, and the layout did not survive it. Three panels shared one
screen: ten conformance rows across four machines on the left, four pools of
forty-eight threads and a measurement of four histograms on the right. Each
panel got a third of the room its content needs, and each answered by cutting.
`4-23,28-47` and `4-6,17-18` were both drawn as `4-23,28-…` in the column where
the difference between them is the finding. The fourth machine of the pool sat
below the fold. A histogram lost its axis, and an operator reading a result
pressed Expand, which hid the other two panels, which is this decision taken
one panel at a time.

**One panel at a time, and a bar that carries what the other three found.** The
page is a bar of four tabs, Conformance, CPU pool, Latency and Firmware, and
the panel one of them points at. Each tab holds its own worst status as a dot
and the one line its panel would lead with: `9 worth a look on 4 machines`,
`1 machine worth a look, 4 of 4 nodes answered, 12s ago`,
`worst 26us on ccv-admin`. The glance the old layout paid for by truncating
everything is what the bar does, and the panel behind it has the screen.

Switching is local. Every reading the page shows is fetched before the first
tab is drawn, so a view is a show and a hide: an operator who looks at the pool
and comes back costs a substation hypervisor nothing.

### What the dots may claim

A dot is the worst thing the panel found, and no panel is given a verdict it
cannot support. Conformance and the pool have one, because both compare a
machine with what the inventory told it. hwlatdetect has one, because the
threshold is the operator's own and anything above it is time the kernel never
saw.

**Latency has none.** Nothing in the inventory declares a latency budget, so a
number is a number: the tab reports the worst case and the machine it happened
on, in the colour that means "nothing to compare", and the deadline it is held
against is the one the application has. A green dot here would be this page
inventing a threshold that no one wrote down.

### What was refused

**A machine picker, with everything about the machine chosen on one screen.**
It answers "is this machine tuned right" and makes "do these machines agree"
the thing an operator has to assemble by clicking through four of them. The
comparison across machines is what [D27](#d27) was for.

**Keeping the three panels and showing only the status dots, values on click.**
It fits, and it costs the reading that makes the matrix worth having: the
values are the finding, and a page that hides them behind a click is a page
where nobody sees that two machines isolate different CPUs.

<a id="d29"></a>
## D29 - Settled: the cluster view reads the exporters, and administers nothing

An operator running a SEAPATH cluster has one question this service could not
answer at all: what is the cluster doing right now. Which node is that VM on.
Does the cluster have quorum. Did an OSD go down last night. The Inventory page
holds what the machines should be, the Deployment page makes it so, the Runs
page says what a convergence did, and none of them says where a resource is
running at this moment.

The answer is the one [D26](#d26) reached for the CPU pool, applied twice more.

### Asking rather than computing, again

`configure_ha` deploys `ha_cluster_exporter` on every member, where it runs
`crm_mon`, `corosync-quorumtool` and `cibadmin` and publishes what they said on
port 9664. `roles/cephadm` enables the Ceph manager's own Prometheus module,
which serves the whole cluster on port 9283: health, daemons, the OSD map,
pools, placement groups. Both are already scraped by the site's Prometheus, and
this repository ships a Grafana dashboard over each of them.

So this service asks. One HTTP GET per machine per reading, no mount, no
privilege, no route to a host daemon, and nothing computed twice. The same
narrow thing [D26](#d26) established and [D13](#d13) allows: the exporter stays
the source, Prometheus stays the history and the alerting, and this reads the
current value into the page an operator already has open.

### Whose answer is believed

The two readings are gathered differently, because the two exporters differ.

**Pacemaker: the coordinator's.** Every member's exporter reports the whole
cluster, because `crm_mon` does. The members agree while the cluster is healthy
and stop agreeing exactly when this page matters: a node cut off from the
others reports itself online and everything else lost. The designated
coordinator holds the CIB the cluster is acting on, so its exposition is the one
reported, it is found by the member that names itself DC, and the page says
which node answered and whether it was the coordinator. The SUSE dashboard
takes the same view through a `dc_instance` variable.

**Ceph: the active manager's.** Only one machine serves those metrics; a
standby manager answers the request and publishes nothing. Every machine is
asked and the first exposition carrying `ceph_health_status` is the cluster's,
which finds the manager without asking Ceph where it is, and survives a
failover with no configuration.

Every machine of the inventory is asked in both cases, including the ones that
turn out not to be members. A machine that cannot be reached is a row with its
reason, because on a cluster half joined that row is the finding.

### The line this page does not cross

The page is called Cluster and it monitors. It does not administer, and that is
a decision rather than an unfinished feature.

Standby a node, clean up a failure count, move a resource, evict an OSD: every
one of them is a `crm` or a `ceph` command running inside this container, which
AGENTS.md forbids in the same words it forbids writing `corosync.conf`. The
argument is not squeamishness about shelling out. It is that a cluster whose
state can be moved from a web form is a cluster whose state is no longer a
function of its inventory, and that function is the product.

So each of them is offered where it belongs:

| What an operator wants | Where it is |
|---|---|
| Add or remove a machine | The inventory, then `cluster_setup_ha` or `cluster_remove_machine` |
| Add storage | `ceph_osd_disks` in the inventory, then `cluster_setup_cephadm` |
| Move a VM, put a node in standby, clear a failure | `crm` on the machine, or Cockpit. The console is one click away ([D19](#d19)) |
| Replace a failed OSD | The `ceph` CLI, for the reason [ceph.md](ceph.md) gives |
| Alerting, history, capacity trends | Prometheus and the dashboards, which is what [D13](#d13) settled |

This is the same boundary `docs/ceph.md` drew when it refused to offer the
removal of a single OSD, generalised: the UI shows the failure, names it, and
points at the thing that owns the operation.

### What the page does with the room

Three views on the layout [D28](#d28) settled, one panel at a time, each tab
carrying its own worst status and the line an operator reads from it.
Membership leads with quorum, because a cluster without it moves nothing and
everything below is then a description of a cluster that is idle. Resources is
the table with the failure in it, which in SEAPATH is usually a VM: `vm_manager`
creates one Pacemaker resource per guest. Storage is Ceph, and it is hollow
rather than amber when there is none, because a Pacemaker cluster with local
storage is a supported SEAPATH configuration.

### What was refused

**Throughput, IOPS and latency histories.** Every one of them is a counter, a
rate needs two scrapes and a memory of the first, and a service that keeps that
memory is a monitoring system. The Grafana dashboards draw them because they
have a time series database behind them. This page has one scrape, and says so.

*Revised in part by [D67](#d67): the Usage page draws rates over the last five
minutes, which this service keeps in memory while somebody is using it. The
histories past that, and the Ceph ones above, stay with the dashboards.*

**One combined "cluster health" verdict.** Pacemaker and Ceph fail
independently and are repaired by different people with different urgency. A
cluster that is quorate with a degraded pool is not the same page as a cluster
that has lost a member, and one dot for the pair hides whichever is worse.

**Reading the local node only.** It is one GET instead of three and it answers
the wrong question. The node the browser happens to be pointed at is the one
node whose state an operator can already see; the cluster is what they cannot.

### Amended: one act sits beside the reading, and it is a run

The page grew a **Refresh** button per resource, which runs `crm resource
refresh <resource>` and clears the operation history Pacemaker keeps for it,
failures included.

"Administers nothing" was the right rule and it named the wrong boundary. What
it protects is the desired state: a page that put a node in standby, moved a
resource or evicted an OSD would hold a second source of truth for what the
cluster should be, and the inventory would stop being the only thing that
configures a machine. Clearing a failure count holds nothing. Pacemaker records
what an operation did, a failure that has been dealt with keeps holding the
resource down until that record is deleted, and deleting it is how the cluster
is told to look again. There is no version of that fact for this service to
own.

The bounds are [D30](#d30)'s, unchanged, and it is why this cost one enum
member rather than a mechanism:

- **It is a run.** One generated task, on `cluster_machines[0]`, over the SSH
  path a convergence uses, under the same lock and in the same history. No
  `crm` runs inside this container, and the operator watching it reads the same
  event stream a convergence produces.
- **`ansible.builtin.command` rather than a module,** because no module covers
  it: `cluster_vm` builds and moves guests, and a Pacemaker resource is not
  always a guest. `argv` as a list, so no shell parses it, and the name is
  checked against the resources the cluster itself reported before it gets
  there.
- **Two scopes, and the page says which is which.** The button on a row
  refreshes that resource. A second one refreshes every resource on every node,
  which is `crm resource refresh` with nothing named, and it costs a probe per
  resource per node. The row is the act an operator came to the page for, and
  the wide one is there because a cluster whose history is stale in several
  places is exactly when clicking thirty rows is the wrong shape. Both name
  their scope before they run.

What stays refused is what the rule was always about: standby, migrate, evict,
and every other verb that decides where things run. Pacemaker decides that, and
where a resource is *allowed* to run is a constraint the roles write.

<a id="d30"></a>
## D30 - Settled: a VM is added from one page, and the mechanism underneath is unchanged

The VMs page in its first form was a reading. It listed what the inventory
declared, whether a run would find each file, and what Pacemaker reported. Use
answered it the way use answered [D16](#d16): to add a VM an operator had to
upload an image on the Inventory page, upload an XML there too, write an entry
into a group called `VMs` by hand, then cross to the Deployment page and pick a
playbook out of a list of twenty. Four screens, one of which asked them to know
a group name and a YAML shape.

The reading was also wrong about the files. A VM deployed from a conventional
control machine has no image and no XML on this node, and there is no reason it
should: in a cluster the disk lives in Ceph and the image is a seed a creation
started from. The page reported four such VMs as eight missing files, which is
a page inventing work.

So the page performs the act. **Add a VM** takes a name, a disk image and a
libvirt XML, and does the four things itself: the image to the artefacts, the
XML committed with the inventory, the guest declared in the `VMs` group, and
the deployment playbook run.

### What does not change, which is the point

Every one of those four is a write this service already made:

- the two uploads go to the two stores of [D18](#d18), through the endpoints
  the Inventory page uses;
- the entry is a splice into `inventory.yaml`, checked by `fidelity` the way
  every other write is, and committed with the authenticated user. `git log`
  still holds it, `git revert` still undoes it;
- the run is a whole playbook of the collection, `deploy_vms_cluster` or
  `deploy_vms_standalone`, launched through `/runs` with its own preconditions
  and its own lock.

No machine is touched outside an Ansible run. The rule that overrides
everything is intact, and it is worth saying why plainly: the rule governs what
this service **writes**, and it says nothing about how many screens an operator
crosses to ask for it. Making the mechanism the interface was a habit.

### Adopting a VM needs no files at all

The corollary, and the thing that removes the noise rather than hiding it. A
guest that already runs is declared by its name alone:

```yaml
VMs:
  hosts:
    ABB15:
```

`deploy_vms_cluster` asks `cluster_vm status` first and skips its whole
creation block when the guest exists and carries no `force`. `vm_disk` and
`xml_path` are read inside that block, so an adopted guest never needs them.
The service therefore writes a file reference only where it was given the file,
and a guest with nothing to upload has nothing reported missing.

### The runtime plane, and how it will reach a machine

Starting, stopping and migrating a guest are next, and they are the first thing
this service will do that is neither a commit nor a whole playbook of the
catalogue. The decision is taken here so the VMs page is designed against a
settled answer:

**A runtime action is a one task play calling the upstream `cluster_vm`
module,** run through `ansible-runner` over the SSH path a convergence already
uses. Start and stop are built on it; migration and the snapshots follow the
same shape.

The play is generated into the run's own staged tree, beside the collection's
own playbooks, and the run is otherwise ordinary: the same lock, so a start
cannot slip in under a convergence; the same event stream and the same record,
so an operator watches it on the Runs page like anything else; and a recorded
command line naming a path inside the run directory, so the record never
claims the collection wrote the play. A standalone machine has no Pacemaker,
so there the module is `community.libvirt.virt`, which is what
`deploy_vms_standalone` already uses.

[D8](#d8) says whole playbooks, and its reasoning is that the tags of
`seapath-ansible` were never designed as a public interface, so a tag selector
produces combinations nobody has executed. A module's `command:` argument is
the opposite of that: it is the module's documented interface, one value at a
time, and `cluster_vm` is the same module `deploy_vms_cluster` calls. The rule
does not extend to it, and this is where that is written down rather than
assumed.

The alternative was the libvirt socket and `vm_manager` in process, which
[section 5.1 of SPEC.md](../SPEC.md) contemplates. It reaches the local node
only, and the guests of a three node cluster move between all three, so the
page would answer for one machine and stay silent about the others. The run
reaches any node and adds no mount.

One constraint is worth recording before it is discovered: the module reads
metadata and does not write it. `list_metadata` and `get_metadata` are
commands; there is no `set_metadata`, and `seapath_alloc` is a parameter of
`create` and `clone`. Changing `_seapath_alloc` on a running guest is
`vm_manager set-seapath-alloc` on the target, so it waits for a
`set_metadata` command upstream rather than being done with a `command:` task
here. And `preferred_host`, `pinned_host`, `priority` and `live_migration` are
baked at creation: a panel presenting them beside the things that change live
would be lying about half of them.

<a id="d31"></a>
## D31 - Settled: the RBD metadata is asked of Ceph, directly

A guest's Pacemaker configuration lives as metadata on its system disk image.
`_preferred_host`, `_pinned_host`, `_priority`, `_live_migration`,
`_migration_user`, `_stop_timeout`, `_migrate_to_timeout`,
`_migration_downtime`, `_crm_config_cmd`, `_disk_bus`, `_pacemaker_meta` and
its family, `_seapath_alloc`, and the libvirt domain itself under `xml` and
`_base_xml`. `vm_manager` writes them in `create`, and `enable_vm` reads them
all back to build the Pacemaker primitive.

Changing one on a guest that exists has no supported path, and the search for
one is recorded so it is not repeated:

- **`cluster_vm` has no `set_metadata`.** Its nineteen commands include
  `list_metadata` and `get_metadata`; the two that write metadata are `create`
  and `clone`, which build a guest rather than change one.
- **The CLI cannot write these keys either.** `vm_manager set_metadata` runs
  `_check_name`, which is `^[a-zA-Z0-9]*$` and rejects every name with an
  underscore in it. It is for a site's own labels, which nothing in SEAPATH
  reads. The exception is `set-seapath-alloc`, which writes `_seapath_alloc`
  by going around `_check_name`.
- **`create` with `force` works and costs the disk.** It is what
  `deploy_vms_cluster` does for a guest whose entry carries `force`: the guest
  is destroyed and recreated from its seed image, so everything it had written
  is gone. Fine for a guest that takes its configuration from cloud-init on
  every boot, useless for one with state.

So the metadata is read and written with `rbd image-meta`, **from this service
directly**, as the request is served.

### Why directly, having first done it through Ansible

The first version of this ran `rbd` in a generated play, through
`ansible-runner`, on a cluster member. That was the rule "nothing reaches a
machine except through ansible-runner" applied where it does not belong. The
rule is about the configuration of a host, so that the roles keep what is
theirs. RBD metadata is a Ceph object, and running `rbd` through Ansible made
the same act no safer while adding a hop, a run record, a lock question and a
results file round trip.

The architecture already does the direct thing everywhere else it reads cluster
state. The Cluster page asks `ha_cluster_exporter` for Pacemaker over HTTP and
the Ceph manager for the pool, which is [D29](#d29): ask the thing that owns the
state, over its own protocol. Ceph owns this, and the quadlet has mounted
`/etc/ceph` since the first version, documented as the runtime plane's mount.
The container is on the host network, so the monitors are reachable.

What it costs is one package. `ceph-common` is by a distance the largest thing
in the image, and it buys the only way to change a guest's placement without
recreating it from its seed image. The Dockerfile says so beside it.

What it buys, beyond size: the page opens filled instead of launching a run and
polling it, a read needs no SSH trust with another node, and there is no
question of whether reading should take the convergence lock.

### The bounds

This is the one place where the service touches state a role would normally
own, and these are what keep it as narrow as it looks:

- it reads and writes metadata on an RBD image, and nothing else. No file on a
  host, no service restarted, no `crm` command;
- the pool and the `system_` prefix are `vm_manager`'s own constants,
  hardcoded there and hardcoded here, named so the two can be compared;
- commands go through the injected runner `app/hosts/reader.py` already
  defines, so what this service may execute stays a short list in one place and
  a test replays recorded output;
- every invocation is `argv`, a list, so no shell parses it and a value holding
  a quote or a newline is one argument either way. Keys are checked against a
  pattern and values capped at 64 KB, which takes a pinning profile and a
  libvirt domain and refuses a file;
- every write is one `audit_event` line naming the guest, the key, the user and
  whether anything moved.

### Applying a change is an outage, and the page says so

`enable_vm` reads those keys **only when the guest is not already a Pacemaker
resource**. So a write changes nothing about a running guest until the resource
is created again, and creating it again means `disable` then `enable`:
`disable_vm` force-deletes the resource, which stops the guest.

The page therefore separates the two acts. Writing is immediate and harmless.
Applying is a second, explicit button that names the outage, and it is offered
only when the two readings actually differ. Every write reads the image before
and after, so a set that wrote the value already there offers nothing, and
"did this change anything" is answered by the image rather than by what a
browser believed a minute ago.

Applying stays an ordinary run of `cluster_vm`, and that line is the principled
one: reading and writing a Ceph object is a Ceph client operation, stopping a
guest and rebuilding its Pacemaker resource is an operation on machines.

### What this is not

It is not a second way to configure a machine. The inventory still holds the
desired state, `deploy_vms_cluster` still creates guests from it, and a guest
recreated from the inventory gets the metadata the inventory names. What this
covers is the gap between those two facts: an existing guest whose Pacemaker
options have to change without losing its disk.

The clean fix stays upstream, and it is two small changes: a `set_metadata`
command on `cluster_vm` with an allow-list of the `_` keys, and a way for
`enable_vm` to re-read them without a full stop. The second is the one that
matters, because it is what would turn the outage into a reconfiguration.

<a id="d32"></a>
## D32 - Settled: the inventory is replicated by an explicit push, over the SSH path a run already uses

[D3](#d3) settled that the inventory is a git repository replicated across the
nodes. How it replicates was left as a lead elected under quorum, an automatic
push after every commit, and a write from a non lead node relayed to the lead
over the mutual TLS channel of [cluster-join.md](cluster-join.md).

The mechanism is now an operator act. A button on the inventory page pushes
this node's repository to the other machines the inventory declares, over the
same SSH connection a run makes.

### Why the smaller mechanism is the right one

**The transport is already there, and it is the one the product is built on.**
The service reaches every machine of the inventory over SSH as the `ansible`
account: the self trust at first boot, the site key in the interim path of
[cluster-join.md](cluster-join.md) §2b, the full mesh at M3. Replication asks
for no new credential, no new port and no new listener.

**The cluster CA was a dependency of the relay, and of nothing else here.** A
write accepted on node B and forwarded to the lead on node A needs an
authenticated node to node HTTP channel. Removing the relay removes that
requirement from the replication path. The CA keeps the job it was created for,
which is the invitation handshake, and the two concerns stop being tangled.

**The cadence of the thing being replicated is an operator's cadence.** An
inventory changes when someone edits it, and every change worth propagating is
already followed by a confirmation naming machines. A synchronisation that
happens because a human asked for it fits that rhythm, and it costs no lead
election in the window where corosync is not yet running, which was the
hardest part of the automatic design to get right.

### The mechanism is `git push`

The obvious implementation of "copy the folder to the other nodes" is `rsync`
over the same SSH connection, and pushing a branch does three things it cannot:

- **The ref moves atomically.** An `rsync` over a live `.git` can arrive while
  the receiving node's own service is committing, and there is no moment at
  which the tree is guaranteed consistent.
- **A divergence is refused and named.** Git rejects a push that is not a fast
  forward, so a copy carrying commits this node lacks produces an error
  identifying the machine. `rsync` would overwrite those commits leaving
  nothing behind, and `git log` as the audit trail is a product claim.
- **The receiving node keeps its history.** It ends up with the same commits,
  reachable by the same hashes, which is what makes the commit hash usable as
  the version of the desired state on any node.

The receiving repository has a worktree checked out at
`/etc/seapath/inventory`, and git refuses by default to push into the branch a
non bare repository has checked out. `receive.denyCurrentBranch=updateInstead`
is the setting for exactly this shape: the worktree is updated with the push,
and the push is refused when that worktree has uncommitted changes. That
refusal is a feature, so it is configured rather than worked around.

### The branch a machine serves, which is what a push has to move

Found on a real cluster, and worth keeping written down because the failure
was silent. A repository created before this version sits on `master`, since
`git init` made that branch and nothing moved it. A push of `main` into it is
accepted, creates `refs/heads/main` there, and leaves the worktree exactly as
it was: the machine holds the commit in a branch nobody reads, and its
inventory is still empty. Reading `refs/heads/main` back then answers this
node's own commit, so three machines reported themselves up to date while
their files were empty.

Three things follow, and all three are the same rule: what a machine serves is
its `HEAD`, and nothing else is worth asking about.

- **The survey asks for `HEAD`.** What that machine's own service reads is its
  worktree, and the worktree is whatever `HEAD` points at. A branch it holds
  without serving is not its desired state.
- **The push targets the ref that machine serves**, learned from `ls-remote
  --symref` in the same call.
- **The result is read back.** A push git accepted can still leave a machine's
  files where they were, and its exit code says nothing about that. So `HEAD`
  is asked again afterwards, and a machine that took the commit without serving
  it comes back as `not_served` with what to do about it, rather than as a
  success.

And a repository this service owns is moved to `main` at every start, unborn or
not, so a node updated to this version stops being that machine.

### Forcing, which makes a machine match this one

The refusal that protects a machine's own commits is the safety of the design,
and an operator still needs a way to say that this node holds the copy that
wins. `force` is that way: the machine's branch moves to this node's commit
whatever it held, and its files follow. It is asked for by name, it is an
administrator's act, and it writes an audit line naming the machines, because
it is the only thing here that can destroy work someone else did.

**The files, and not only the branch.** The first version of this stopped at
the branch, on the reasoning that deleting an operator's file on another host
is not something this service does. On a real cluster that made the checkbox
useless: a peer held an `inventories/` directory nobody had committed, and
every replication stopped there, forced or not. A machine that ends a forced
replication still holding a file this inventory carries is not the copy the
operator asked for, so a forced replication overwrites it. The narrower rule
survives where it belongs, which is the ordinary replication: it never
overwrites a file nobody committed, whether or not the two are byte for byte
identical.

**It takes two hooks, because git splits the two halves of the answer.** Git
carries a push option to `pre-receive` and does not carry it to
`push-to-checkout`, which is the hook that owns the working tree. So the first
records the request against the commit it arrives with, the second consumes it,
and both run in the same `git-receive-pack`. The second replaces git's own
`updateInstead` behaviour entirely, which is why its ordinary path reproduces
that behaviour exactly, refusal included, and only its forced path differs.

Both hooks are written by the receiving node itself, on its own repository, at
every start. So the machine that is overwritten is the one that installed the
means of overwriting it, and a node that has not been updated advertises no
push options: a forced replication towards it reports that it cannot be forced,
rather than quietly doing the ordinary thing under a button that says Force.

### What has to exist on the far side, which is this service and not git

The helper runs the peer's own `git` when its host has one, and otherwise the
`git` in the peer's `seapath-webui` container, which the quadlet binds
`/etc/seapath/inventory` into at the same path. Both branches reach the same
repository, so `"$0"` is the same argument either way.

The fallback is there because the first version required git on the host, and
that was a requirement invented here rather than one the design already had. A
SEAPATH observer can be a Yocto machine that ships no git, and a cluster's
third node answering "exec: git: not found" made it unreplicable while running
this service perfectly well. Every machine worth replicating to runs
`seapath-webui`, whose image carries git because the audit trail needs it, so
"the far side runs this service" is a condition that is already true.

When neither branch can run, the message says which: a host with no podman
either is not a SEAPATH node, and one whose container is stopped has a service
that is down rather than a replication that is broken.

### Who receives, and what happens when one of them does not

The targets are the machines the inventory declares, minus this one and minus
the guests of the `VMs` group. The confirmation names them, as every act that
reaches other machines does.

Each target is pushed to independently and each result is reported on its own:
a partial success is the ordinary outcome of a node being down, and it is shown
as such. Nothing is rolled back on the machines that succeeded, since they hold
a commit that is the desired state either way.

A machine with no repository at that path is reported by name with that reason.
It is not created from here. Every node running this service has one, written
at first boot, so a machine without one is a machine that does not run the
service, and pushing an inventory into it would be a guess about what it is
for.

### Which node holds which commit is asked, never remembered

The inventory page reads the commit each machine holds with `git ls-remote`
over the same connection, when the page is opened. No replication state is
stored, and there is no cached notion of which node is behind that could
disagree with the machines.

This is the boundary [D13](#d13), [D26](#d26), [D27](#d27) and [D29](#d29) draw
everywhere else in this service, applied once more: ask the thing that owns the
state, over its own protocol, rather than hold a second copy of the answer.

### What is deliberately dropped

- **The lead, the quorum gate and the write relay.** Every node accepts writes
  to its own copy. Which copy wins is decided by git, when someone pushes.
- **"Applying from a stale copy is refused."** A node that is behind is visible
  on the page, with the commit it holds and the commit the others hold, and a
  run records the commit it ran from, which it already did. Refusing the run
  outright would block a repair on the one node still standing.
- **Pulling.** The act has one direction, from the node the operator is on to
  the others. A refused push names the node holding the commits this one lacks,
  and the operator goes there and pushes from it. One direction keeps the
  question "which copy am I looking at" answerable by looking at the address
  bar.

### What travels, and what does not

The repository travels, which is the inventory and the configuration files it
names. The artefacts store does not, by the same reasoning as [D18](#d18): it
holds VM images and archives, git does not carry them, and a replication that
silently pushed a few gigabytes over the administration network would be a
surprise. A replica therefore holds an inventory that names images it does not
have, and the run record listing every file a run was given remains the answer
to which image a run pushed.

The trust material and the TLS keys never travel. They are per node by
construction.

### The bound this keeps

`AGENTS.md` allows this service to write two things: the inventory repository,
and its own trust material. This extends the first from the local copy to the
copy held by a machine the inventory declares, at the path
`settings.inventory_dir` names, and it writes nothing else there. No host
configuration file, no unit restarted, no command beyond what `git push` runs
on the far side. A machine still changes only when a playbook converges it.

<a id="d33"></a>
## D33 - Superseded in part by [D68](#d68) and [D72](#d72): a container is a quadlet, and the page reads the three variables that already deploy one

Containers were the one thing running on a SEAPATH machine that this service
could not see. They appeared in the Cluster page's resource table, as rows
whose agent happened to start with `systemd:`, and nothing anywhere said what
they were or let an operator stop one.

The first question was what to build, and the answer was that most of it
already existed.

### The mechanism, which is not this service's to invent

A container in SEAPATH has no role of its own and needs none:

- `upload_extra_files_upload_files` copies a `.container` file to
  `/etc/containers/systemd`. podman's generator reads that directory at every
  `daemon-reload` and writes a systemd unit from each file.
- `upload_extra_files_commands_to_run_after_upload` carries the
  `systemctl daemon-reload` that makes it happen.
- On a cluster, `extra_crm_cmd_to_run` is loaded into the CIB by
  `configure_ha`, and a `primitive <name> systemd:<unit>` hands the unit to
  Pacemaker's systemd resource agent.

Every one of those is a variable the upstream roles already read, and
[D17](#d17) met the first of them in the first real inventory this service was
given: two quadlets, uploaded to three machines by one entry. The image behind
a container is either baked into the ISO or pulled at the first start, which
the quadlet's own `Image=` line decides, and neither is an act this service has
any business performing.

So there is **no container variable to invent, no group to add and no schema to
extend.** The page reads those three variables back, joins them to what the
machines publish, and writes entries of exactly the same shape. A site that
exports this inventory and runs the playbooks from a conventional control
machine gets the same containers, which is the acceptance criterion in
`AGENTS.md` and the whole reason this shape was chosen over a `containers:`
section of our own.

### What a container is doing, from the exposition already fetched

The unit half is read from the `systemd` collector of
`prometheus-node-exporter`, which every SEAPATH machine runs. It costs no new
scrape at all: `PoolReader` already fetches that machine's whole exposition on
port 9100 for the CPU pool, and this reads a handful of `node_systemd_unit_state`
series out of it.

The line [D13](#d13) drew is still where it was. What is read here is the state
of the units **this inventory declares**, which are objects this service
already holds the desired state for. Reading every unit a machine runs is
Cockpit and Prometheus, and it stays there. A machine whose exporter answers
without any unit metrics is reported as a collector to turn on, which is a
different sentence from a machine that cannot be reached.

The resource half is `ha_cluster_exporter`, already read for the Cluster page,
filtered to the `systemd` agent. Resources are matched to quadlets on the
**unit** rather than on the resource id: the id is the site's to choose, the
unit is what the agent was given, and a resource called `mqtt` holding
`mosquitto.service` is the quadlet called `mosquitto`.

### Who owns the container decides which button it carries

This is the decision the whole page hangs on.

| The cluster holds a resource | Nothing holds one |
|---|---|
| `crm resource start\|stop <id>` on a member | `ansible.builtin.systemd_service` on one machine |
| One act for the whole cluster | One act per machine, and the machine is named |
| Pacemaker chooses the node | The operator chose the machine |

A page offering one button for both would be asking Pacemaker and systemd to
disagree about the same container. The same reasoning refuses a unit act with
several candidate machines and no machine named: a quadlet uploaded to three
machines is three units, and picking one on the caller's behalf would start
something other than what was asked for.

Both are generated one task plays, launched through `ansible-runner` over the
SSH path a convergence uses, under the same lock and in the same history. The
bounds are [D30](#d30)'s and the precedent is [D29](#d29)'s amendment: nothing
runs `crm` or `systemctl` inside this container.

`crm resource stop` writes a target role into the CIB, which is desired state
the inventory does not hold. That is the same trade `cluster_vm disable`
already makes for a guest, and it is the reason the confirmation says the
resource stays down until it is started again.

### Where a declaration is written, and why it is asked

**Ansible replaces a variable rather than merging it.** A site writing
`upload_extra_files_upload_files` once on `all` and getting one entry written
on `node1` would keep, on that machine, the new container alone: the site's
other uploads would silently stop happening there. That failure produces a
clean commit, a green run and a machine missing two files.

So the scope is part of the declaration. The form offers the groups the file
declares and the machines it holds, each with the machines it reaches, and the
entry is appended **where the affected machines already read that list from**.
Any other scope is refused with the place named, and the same refusal is
carried in the scope list so the form shows it as unavailable before it is
picked rather than after.

The primitive follows the same rule plus one: `configure_ha` loads
`extra_crm_cmd_to_run` with `run_once`, so the value that counts is the one the
member Ansible happens to play first. The line is appended where the cluster
already reads that variable, and on `cluster_machines` when nothing holds it.

Teaching the editor to write a group's `vars` is what this cost. It was the one
piece of machinery genuinely missing: the form that edits a machine writes on
the host on purpose, and a container is the other case, where one entry
deliberately covers a group.

### Adding one commits, and does not run

The VMs page adds a guest and launches `deploy_vms_*`, which deploys guests and
does nothing else. The playbook that uploads a quadlet is the prerequisites
playbook of the machine's distribution, which also configures the distribution,
the packages, syslog and the kernel modules on every machine of the inventory.

Hiding that behind "Add a container" would be exactly the disruption
`AGENTS.md` requires an operator to confirm in front of. So the declaration
answers with the runs that make it real, and the operator launches them from
the page that spells out what they disturb.

### What the page says that no reading of the inventory alone could

Two findings come out of the join and both are worth the page on their own:

- A quadlet the inventory names and the repository does not hold. With
  `any_errors_fatal`, that is a convergence dying on every host at once at the
  task that copies it.
- A quadlet carrying an `[Install]` section **and** a Pacemaker resource.
  systemd starts the container at boot and the cluster starts it too, so the
  resource an operator could not keep stopped is the one that comes back at
  every reboot. The file is in the repository, so this service can read it and
  say so.

### What was refused

**A `containers:` group of our own, with an image, ports and volumes.** It
would be a second way of describing a quadlet, this service would own the
rendering of the `.container` file, and D14's rule would apply: earning the
right to write a file means reproducing what the upstream owner writes. The
quadlet is a file the site writes and this service versions.

**Listing the containers a machine actually runs.** It needs the host's
systemd or the podman socket, both of which `AGENTS.md` forbids in the quadlet,
and the exporter publishes units rather than containers. A container running on
a machine and declared nowhere is invisible here, the same way a VM created
outside the inventory is invisible to the deployment roles.

**Removing a container from the page.** Deleting the entry is an inventory
edit, and the file it names stays in git either way; what removes the unit from
a machine is a convergence that no longer uploads it plus a `daemon-reload`,
which is a sequence with no button behind it. The Inventory page edits the
variable, which is where a deletion belongs until the roles offer something
better. A workload of `cluster_containers` has that role since D68, and
[D72](#d72) puts its removal on the row.

**A `clone` for a container that should run everywhere.** A quadlet uploaded to
every member and started by systemd on each of them already does that, and it
is what a site does with an exporter. A clone is the answer where the container
has to be one instance per node under the cluster's supervision, and nobody has
asked for it yet.

### The file the row is about, and what is in it

The Quadlet column carried `src`, the path the inventory keeps the file under.
That answers a question about the control machine, and the question an operator
opens this page with is about the machines: the file is
`nginxquadlet.container` under `/etc/containers/systemd`, which is the name
podman's generator reads and the name `systemctl status` will print. So the
column names the destination, and the source is on hover for the case where the
two differ, which is a `.j2` rendered per machine.

Clicking it shows the file. A quadlet is a dozen lines and they answer most of
what the rest of the row raises: which image, which ports, and whether an
`[Install]` section is about to start the container behind Pacemaker's back,
which the row already flags. `GET /containers/{name}/files` reads it through
the same reference the column carries, so a file a run would not find is a
sentence here rather than an empty window.

A container is rarely one file, so the window shows all of them, one tab each,
the one the unit comes from first. A workload lists its own in `quadlets`, and
the settings its RBD image carries in `rbd.files`. An `upload_extra_files`
entry has no such list, so the files are joined by what they name: `Pod=`,
`Network=`, `Volume=`, `Image=` and a `Mount=` source that end in a quadlet
extension and are uploaded to the same machine, followed to the end, and from a
`.pod` to the containers naming it. Each file carries its own refusal, so the
one a site has not uploaded yet does not hide the others.

Two bounds on that reading, and they are the reason it is a route of its own
rather than a link to the inventory folder. A path resolving outside the
folders a run overlays is refused: an `upload_extra_files` entry may name any
absolute path on the control machine, and serving one would turn a page that
answers for the inventory into a reader of this machine's filesystem, for every
viewer of it. And a file larger than a quadlet is refused with its size, under
the same 64 KiB cap the `[Install]` check already reads with.

Editing stays on the Inventory page, where a write to that file is a commit
with a diff, a validation and an author.

### Placement, which is D34's act on a container

A container the cluster holds is a Pacemaker resource, so the pair
[D34](#d34) settled applies to it unchanged: Move writes the `cli-prefer`
constraint, Return removes it, and both call `/cluster/resources/{id}`. A route
of this page's own would be a second name for one act writing one object.

The colour of the node name says what decides where the container runs, and it
has three states where a guest has four. A guest is read against its
`preferred_host`; a container has no such field, since `upload_extra_files`
says which machines receive the quadlet and never which of them runs it. So the
whole reading is the constraint and the node the resource is on: the cluster
places it, a constraint places it and the container is there, or a constraint
places it and the container is elsewhere, which means the machine the
constraint names could not take it.

What a move costs differs from what it costs a guest, and the confirmation says
so. A guest whose image allows live migration moves without stopping; podman
has no live migration, so Pacemaker's systemd agent stops the unit on one
member and starts it on the other, and whatever the container was serving stops
in between.

A return writes nothing back, for the same reason there is no fourth colour.
The inventory declares no placement for a container, so there is nothing to
restore and `crm resource clear` alone is the whole act.

### Amended: a workload declares a preferred_host, and the colour has the guest's states

The three states were written before `cluster_containers`. A workload of that
variable carries `preferred_host` like a guest, and `deploy_containers_cluster`
writes it as `location prefer-<name> <name> 100: <node>`. Read with the rule
above, a workload running on its declared member through that rule was blue,
"the cluster places it", and a `preferred_host` just added to the inventory and
not yet deployed was blue as well: the page said nothing about the one thing
the entry had asked for.

The container is now read the way a guest is, with the same colours and the
same key. The rule in force is the move's `cli-prefer` where there is one,
since its infinite score overrides the deployment's 100, and otherwise the
`prefer-` rule. That rule naming another member than the one the container
runs on is `displaced`; the rule and the entry agreeing on the member is
`kept`; the two disagreeing, including an entry naming a member no rule
carries yet, is `adrift`; neither naming one is `free`; a `pin-` rule is
`pinned`. A container of `upload_extra_files` declares no placement and keeps
reading as before, with an empty `preferred_host`.

A return still writes nothing. `crm resource clear` removes the `cli-prefer`
and leaves the `prefer-` rule, so the cluster leans back to the declared member
by itself, and the confirmation says which rule stays.

<a id="d34"></a>
## D34 - Settled: a placement can be told to the cluster, and a return puts back what the inventory declares

Moving a guest on purpose is the one act nobody would design a declarative
service to offer. In production it does not happen: Pacemaker decides where a
resource runs, and a failure is what makes it decide again. For a demonstration
and for a test it happens constantly, and there was no way to do it from here
short of an SSH session.

**A move is offered, as a runtime action in [D30](#d30)'s shape, together with
the node scoped act that has always been the honest form of the same question:
putting a machine in standby.**

### The finding that made this a small decision

`preferred_host` is already `crm resource move`.

`vm_manager` turns the guest's RBD metadata into Pacemaker rules in
`enable_vm`, and the three placement fields become three different objects:

- `pinned_host` calls `Pacemaker.pin_location`, which writes
  `location pin-<resource>-on<node> ... resource-discovery=exclusive inf:`;
- an observer calls `disable_location`, which is `crm resource ban` and leaves
  a `cli-ban-<resource>-on-<node>`;
- `preferred_host` calls `default_location`, whose body is
  `crm resource move <resource> <node>`, and which therefore leaves the
  `cli-prefer-<resource>` constraint crmsh writes for a manual move.

So a deliberate move introduces no kind of rule the cluster did not already
carry, and it is written by the same command upstream uses. The question stops
being "may this service write to the CIB", which [D30](#d30) already answered
for `crm resource start`, `stop` and `refresh`, and becomes the two questions
below.

### Which resources may be placed, and which may not

**A pinned resource is refused.** `pinned_host` is a declaration that the guest
runs on one machine or nowhere, and its constraint carries
`resource-discovery=exclusive` and an infinite score. A `cli-prefer` on another
node leaves two mandatory rules pulling against each other, and the return
below would not remove the pin: `crm resource clear` removes the constraints
crmsh writes and nothing else. Changing where a pinned guest lives is its
inventory entry and a redeployment, which is the answer this service gives to
every desired state question.

**A guest that declares `preferred_host` is not refused.** The first design
gated the move on a guest having no declared placement at all, on the reasoning
that the ones with a declaration were already spoken for. That gets it exactly
backwards: the guests worth demonstrating are the ones with a home, and the
constraint being overwritten is the same object the move writes. Refusing there
would have left the feature useful only on guests nobody had configured.

**A clone instance is refused.** A clone runs one instance per member and
Pacemaker places them; there is no single node to send one to.

**The node the resource is already running on is refused,** and this one was
found on a real cluster rather than reasoned out. The first version offered it,
on the idea that writing the constraint without moving anything is a way of
holding a guest where it is. Pacemaker refuses to move a resource to the node
it is already active on and exits non-zero, so the run failed on the machine
with nothing said in the browser.

The refusal is the right answer rather than a workaround, because the request
underneath is a different one. Asking to keep a guest where it already is is a
statement about where it *belongs*, and where a guest belongs is
`preferred_host` on its inventory entry. Writing the CIB again would leave the
inventory still not describing the cluster, which is exactly what the VMs page
marks the row for. So the refusal names the variable to set, and setting it
disturbs no machine at all.

### The return, which is the half that keeps the inventory true

A bare `crm resource clear` is the wrong command, and this is the trap worth
recording. It removes `cli-prefer-<resource>`, which is the very constraint
`preferred_host` had put there. A guest whose declared placement was overwritten
by a move and then cleared would silently lose that placement, with nothing on
any page saying so, until somebody rebuilt its Pacemaker resource with
`disable` then `enable`. So the return is two tasks: the clear, and a
`crm resource move` writing back what the inventory declares.

**What it writes back is the inventory's `preferred_host`, and not the image's
`_preferred_host`.** The image holds what Pacemaker was actually given, so it
has a claim, and it was rejected for two reasons. Returning a placement is a
desired state question and the inventory is this service's answer to those.
And a return that depended on Ceph answering would fail exactly when an
operator is trying to put a cluster back the way it was. Where the two differ,
the difference belongs to the metadata window ([D31](#d31)) and the
confirmation names the node it is about to write either way.

A declared placement the cluster does not report is not written back at all.
An inventory naming a machine this cluster has never heard of is a finding the
Inventory page owns, and putting it into the CIB would end the run on a `crm`
error three minutes later instead.

### Standby, which is the better gesture and was the cheaper one

`crm node standby` empties a machine and `crm node online` fills it again.
For showing that a cluster places its own guests it is more faithful than
moving one by hand: it exercises the path a real failure takes, it leaves no
per resource constraint behind, and it is a genuine production act, which is
what an operator does before rebooting a hypervisor. Quorum is untouched, since
a node in standby is still a Corosync member and still votes.

The confirmation names what it costs, the way every act that reaches these
machines does: which resources are started on the node, and, when no other
member is online and out of standby, that every one of them stops.

### Why this does not reopen D1

The rule AGENTS.md states is that this service never configures a machine.
Placement is not configuration of a machine. It is the CIB, which is the
cluster's own record of what it is doing right now, and it is [SPEC.md](../SPEC.md)
§5.2's runtime plane, where `migrate` has been listed since the first version.
Nothing here writes a file on a host, restarts a service, or touches the
inventory. The acceptance criterion still holds: export the inventory, run the
same playbooks from a conventional Ansible control machine, and observe no
change. A `cli-prefer` constraint left behind by a move does not survive the
next `disable`/`enable` of the resource, because deleting a resource deletes
the constraints naming it, so a redeployment puts the declared placement back
whatever an operator did in the meantime.

**Where the override is made visible.** The Cluster page's constraint table
already showed these rules and now says what each prefix means. The VMs page
holds the constraint on each guest against the `preferred_host` its entry
declares, and says the result in the colour of the node name, with the whole
sentence on hover. That comparison is the only way to see an override at all:
the CIB cannot say who asked for a `cli-prefer-<resource>`, so the reading that
means something is the constraint held against the entry.

The first form of it was a badge spelling that sentence out beside every node
name, and it cost the table its widest column for a reading that is a handful
of states. A colour carries them, and the column is the node name again.

**Three records are compared and not two.** The first version of the colour
held the constraint against the entry and stopped there, which left a guest
green while it was running on a machine neither of them named. That is the
state an operator opens this page during an incident to find, and it was the
one state the page did not say. The third record is where the guest is running
at this moment, and it is the node name the colour is painted on.

So four states, in the order the colour resolves them:

- blue, nothing holds the guest and its entry declares nothing: the cluster
  places it, and there is nothing to reconcile;
- red, the constraint names a machine the guest is not running on. `crm
  resource move` writes an infinite score, so this happens only when the named
  machine cannot take the guest: offline, in standby, or the guest failed
  there. It outranks the two readings below, which are about records
  disagreeing, because this one is about a machine being down;
- amber, the constraint and the entry disagree, either way round, an entry
  declaring a placement the cluster does not hold included;
- green, the entry declares this machine, the constraint holds it there, and
  the guest is running on it.

**Return is offered where there is something to return.** The button appeared
on every guest carrying a `cli-prefer`, green ones included, and on a green
guest it clears the constraint and writes the identical one back: no
migration, no change in the CIB, one run and one line of the audit trail for
nothing. It was also the question the page got asked most, since a button on a
row reads as a claim that the row has something to put right. It is offered
now where the constraint names a machine the entry does not, which is the
definition of a move waiting to be undone.

**A return takes the bans with it.** `crm resource clear` removes the
`cli-ban-<resource>-on-<node>` constraints along with the preference, and a ban
is what `vm_manager` writes to keep a guest off an observer. Nobody asks for
that when they ask for a placement back, and the VMs page does not even list
the bans, so both confirmations name them and say that the next deployment run
is what writes them again. Removing the side effect is not on the table: a
targeted `crm configure delete cli-prefer-<resource>` would leave this service
composing CIB surgery of its own, where the whole point of D34 is that it runs
the commands upstream already runs.

### Amended: `preferred_host` is a rule of its own

`vm_manager` wrote `preferred_host` with `crm resource move`, so the declared
placement and an operator's move were the same `cli-prefer` object, and a
clear removed both. Since seapath/vm_manager#102 it writes
`seapath-preferred-<guest>` instead, with the same infinite score, and a clear
leaves it.

The pages read the rule in force as the move's `cli-prefer` where there is
one, since it overrides the other, and the deployment's rule otherwise, the
way the Containers page reads a workload's `prefer-`. Beside
`seapath-preferred-` a `cli-prefer` is always a move, so Return is offered on
it whatever node it names, and the return is the clear alone: writing the node
back with a move would add the manual constraint the return is there to
remove.

A guest deployed by an older `vm_manager` keeps its `cli-prefer` until it is
deployed again, and everything above still describes it: the colour holds the
constraint against the entry, Return is offered where the two disagree, and
the run writes `preferred_host` back after the clear.

### Amended: a move bans the node the deployment's rule names

The amendment above read the `cli-prefer` as overriding
`seapath-preferred-`. Pacemaker adds location scores per node, and two
infinite ones on two nodes leave both at INFINITY, a tie the scheduler settles
by keeping the resource where it runs. `crm_simulate` on Pacemaker 3.0.0 with
crmsh 5.0.0, the versions a SEAPATH node carries, keeps a resource on its
declared node after `crm resource move` to another one, with or without
stickiness and whatever else the nodes run: the run succeeds and nothing
moves. The demo cluster once settled the same tie the other way, which is no
better, since which way it falls is nowhere written.

So where the deployment's rule is infinite and names another node than the
one chosen, the move also runs `crm resource ban <resource> <that node>`.
INFINITY plus -INFINITY is -INFINITY, the tie is gone, and the ban is a
`cli-ban`, which the same `crm resource clear` removes, so Return is
unchanged and the rule itself is never touched. A move back to the declared
node needs no ban, and `crm resource move` removes the one on the node it
names by itself. The order of the two commands is chosen so the resource is
placed once: the ban comes second when the resource runs on the banned node,
where the tie keeps it until the ban sends it on, and first otherwise, where
it moves nothing.

The ban has a cost, and the confirmation names it: until Return, the
resource cannot run on its declared node even when every other one is gone.
That is the meaning of a move while it holds. The pages keep that node a
destination and leave its ban out of the ones a Return warns about, since it
is the move's own.

The `prefer-` of score 100 an older `deploy_containers_cluster` wrote loses to
a `cli-prefer` without help, and gets no ban.

### What was refused

**A constraint editor.** Add, change and remove a location constraint from a
form is a second configuration surface with state of its own and no inventory
behind it. What is offered is one verb and its inverse, which is what the
runtime plane is: imperative, ephemeral, and the truth lives in Pacemaker.

**`--lifetime`, by default.** `crm resource move` takes a duration after which
the constraint expires, which is attractive for a demonstration. It fires on
`cluster-recheck-interval`, so the resource moves a second time at a moment
nobody is watching, which on a test bench is a surprise and on these machines
is an unannounced outage. The return button is the expiry, and it is asked for.

**A move for a guest on a standalone machine.** There is no Pacemaker to hear a
constraint. `virsh migrate` between two machines the inventory does not join
into a cluster is not a thing this service knows how to make safe.

<a id="d35"></a>
## D35 - Settled: the browser is told what this page may do, and never told to trust the certificate

An authenticated session here is root on every machine of the cluster: the
console button opens a shell on an account that becomes root with `sudo sh`, and an apply
runs playbooks against the mesh. A string that reaches a page and runs there
therefore costs more than it does almost anywhere else, which is what makes a
content policy worth its weight on a service of this size.

**Every response carries a `Content-Security-Policy` allowing this origin and
nothing else, with a per response nonce for the three inline scripts that have
to be inline. `Strict-Transport-Security` is deliberately absent.**

### The policy

`default-src 'self'` with `object-src`, `base-uri` and `frame-ancestors` closed
outright, `form-action 'self'`, and `img-src 'self'`. Nothing this UI displays
comes from anywhere but the node serving it, xterm included, which is vendored
under `app/ui/static/vendor/`.

Three directives are the interesting ones.

`script-src 'self' 'nonce-...'`. Three scripts in `base.html` cannot be moved
into a file: the palette and the position of the two switches beside it have to
be settled before the first paint, the controls have to be marked from that in
the paint that draws the bar, and the listener that reports a script which never
loaded has to be registered ahead of the scripts it watches. A hash would break
on every edit to any of them, so the middleware generates a nonce per response,
the template stamps it on all three, and `tests/test_headers.py` asserts the
header and the document agree on every page. Anything else that ends up in the
document has nowhere to run.

`style-src 'self' 'unsafe-inline'`. The stylesheets are the node's own files,
which `'self'` covers; they are linked and stamped with the version that serves
them, which `styles()` in `app/ui/routes.py` explains. `'unsafe-inline'` is
there for xterm, which builds a style element of its own at run time: it cannot
be given a nonce, and a nonce in that directive would turn `'unsafe-inline'`
off. Styles are not the path to a console.

`connect-src 'self' wss://<this host>`. The terminal opens a WebSocket on the
page's own origin. `'self'` covers that from CSP level 3, and the origin is
named as well so the terminal works on a browser that reads level 2.

Swagger UI, at `/api/v1/docs`, gets a policy of its own naming
`cdn.jsdelivr.net`, because it fetches its script from there and boots from an
inline one. It is the only path served that way, it is a development tool, and
a node in a substation has no route to that CDN anyway. The API it documents
answers under the strict policy like everything else.

### Why HSTS stays off

The certificate a node generates at first boot is self signed, because a node
has to be reachable over TLS before anything has been configured on it. A
browser that has seen HSTS from a host refuses that certificate with no way to
accept it: the warning stops being a click and becomes a wall, on the machine
the operator is standing in front of.

Worse, the pin outlives the visit that set it. An operator who reached one node
and then reinstalled it, or who reaches a second node through the same ssh
tunnel and therefore the same `localhost`, meets the wall on a machine that
never sent the header.

So the header is not sent, and a test asserts it. A site that has installed its
own material has somewhere better to put the promise: the reverse proxy in
front of the service, where it is true. Revisit this the day the ISO ships
material a browser already trusts.

### What this does not claim

The policy stops an injected string from running. It says nothing about how one
would get into a page, which is the CSRF check, the session handling and the
escaping in the templates. It is the second lock, and the reason to have it is
that the first one is written by hand.

<a id="d36"></a>
## D36 - Settled: the local node is judged on its exporter too, and its own files are the fallback

[D27](#d27) gave the local node a reading of its own. It reads `/proc` and
`/sys` directly while every other node is read through its exporter, and the
argument was that it needs no collector, is never stale, and answers on a
machine where nothing has been deployed yet. The first and the third hold. The
second was bought at a price that only became visible on a real cluster.

Two readers answering the same question diverge, and this pair did. The ACPI
check read `/sys/firmware/acpi`. Podman masks `/sys/firmware` with an empty
read only tmpfs, on top of the `Volume=/sys:/sys:ro` the quadlet grants, so the
local column reported `absent` while that same machine's exporter published
`seapath_rt_acpi_present 1`. The symptom an operator met was a machine
answering two different things about itself depending on which node's page it
was looked at from, because the node serving the page is the one read locally.

**Every node in the pool is judged on what its exporter published, the local
one included. The local machine's own files stay as the fallback, for the case
D27 was defending: no exporter reachable, or a collector too old to publish the
block.**

### What changes

`_judge` in `app/services/realtime.py` stops short circuiting on
`node.host == this_host`. The exporter reading for that node was already
fetched by `PoolReader` and then discarded, so this costs no scrape that was
not already paid for, and it removes the only place where two implementations
answered the same ten checks.

The fallback keeps the whole of D27's case. A machine with no inventory entry
never reaches the pool reader and is answered by `_local_node()`, from its own
files, as before. A machine that is in the inventory and whose exporter is
silent, or answers without the `seapath_rt_*` block, is read from its own files
too, and it is the one node where that is possible at all.

`GET /api/v1/realtime` is unchanged and still answers from the local files
alone. It is the endpoint for a machine that has nothing else, and the page
does not call it: the Real time views read `/pool`.

### What it costs

The local column becomes as old as the last scrape, up to the fifteen second
tick of `seapath-alloc`, and it now carries its age like every other column.
That is the honest rendering of a reading taken from a collector. The display
it replaces looked timeless and disagreed with the exporter of the machine it
described.

It also makes the local column depend on the local exporter. The fallback is
what makes that acceptable: the reading degrades to the D27 one rather than
disappearing.

### What this does not change

What a machine **is** stays local, and that is [D13](#d13). No exporter
publishes the `by-path` name of a disk, the interfaces of a machine or the
presence of `/etc/corosync/authkey`, which is what discovery prefills the seed
inventory from. `app/hosts/local.py` therefore keeps reading files, and the
trap that produced this decision is still reachable through it: a path the
container masks reads as absent rather than as an error, which is the worst
shape a wrong answer can take.

So the reader is held to the container it runs in. `tests/test_local_reader.py`
walks every path `LocalHostReader` opens and refuses any that falls under
podman's default masked list. The ACPI check moved to `/sys/bus/acpi/devices`,
which is visible through the same `/sys` mount, and the recorded tree no longer
carries a `/sys/firmware` a real container never sees.

A masked path is one shape of this. A path the quadlet simply does not mount is
the other, and the same reading carried one: the tuned check decided whether
the selected profile exists by looking in `/etc/tuned/profiles`, reached through
`/run/host/etc`, and in `/usr/lib/tuned`, reached through a `/usr` that belongs
to the image. The container has no tuned, so a machine running a profile its
distribution ships was reported as selecting one that tunes nothing. The
quadlet now mounts `/usr/lib/tuned` read only, and the walker was widened at
the same time: it had been dropping every call whose leading path segment was a
variable, which hid six reads, and it never looked at the helper that joins
onto the `/etc` mount at all. Every read now goes through one of two helpers
per root, and a method that reaches a root itself fails a test of its own.

<a id="d37"></a>
## D37 - Settled: a panel that ages is read again where it is, by a control of its own

The pages that report a live plane, VMs, Containers, the CPU pool and the three
cluster views, draw an answer that starts ageing the moment it is on screen. A
guest is started from another node, a resource fails over, an OSD goes down, an
exporter comes back. Until now the only way to a fresh answer was reloading the
page.

That is the wrong instrument for the job, at three separate costs. It refetches
every panel of the page to see one of them: on the Cluster page a reload is
`/cluster` and `/storage`, each fanning out to every machine of the inventory,
when the operator wanted one table again. It takes the page back through its
own loading states, so the view bar returns to four unknown dots and the open
panel to its spinner, and the answer already on screen is destroyed before the
new one exists. And it loses the position: the scroll of a long OSD table, the
view the operator was on, the row they were reading.

**Each of those panels carries a small control that asks the endpoint that
panel is drawn from and hands the answer to the render the first load used.**
Nothing on screen moves until the whole reading is in hand, so the swap is one
pass and the panel shows the previous answer until the next one replaces it.

### What it is

`static/reread.js`, and a Jinja macro in `templates/_controls.html` so the
control is written once. `Reread.attach(button, read, onFailure)` disables its
button for as long as the request is in flight, which is what keeps a run of
clicks from leaving two answers racing to draw one table, and turns the glyph
while it waits, which is the only place that can say something is happening
when the panel underneath deliberately does not move.

A reading that fails reports itself in the page's banner and changes nothing
else. The panel keeps the last answer that worked, which is the honest thing to
show: the alternative is emptying a table because the network blinked.

It is called **Read again** rather than Refresh. The Cluster page already has a
Refresh, and that one is `crm resource refresh` on a live cluster ([D34](#d34)).
Two controls with one name, one of which reaches a machine, is a mistake an
operator makes once.

### Where it is, and where it is not

On the Cluster page the membership and the resources come from one exposition,
so either control asks `/cluster` once and both panels are redrawn from what
came back. On the Real time page only the CPU pool carries one: the same
reading carries each machine's tuning, so the conformance matrix is redrawn
with it. The measurement panels list past runs of `cyclictest` and
`hwlatdetect`, which change when a measurement is launched from that same page,
and the page already redraws them then.

The Inventory, Deployment and Runs pages get nothing. What they show changes
when this operator changes it, and the run view already follows its event
stream.

### The same reading, on a timer

The manual control came first because a panel that refetches by itself spends a
substation hypervisor's cycles on nobody's behalf: a browser left open on the
Cluster page overnight would fan out to every machine of the inventory every few
seconds, forever, whether or not anybody is looking. Three pieces make it
defensible, and the timer waited for all three.

**A visible interval and a stop.** A switch in the top bar, beside the palette,
because both are a preference of this browser and neither reaches a machine. It
says what it does, `Automatic reading, every 10 seconds`, and it is off until an
operator asks for it. Turning it on takes a reading straight away rather than in
ten seconds, because a switch whose whole effect is invisible for a period is
one an operator flips twice. The position is kept in `localStorage`, so an
operator watching a failover move between the Cluster and the VMs pages sets it
once rather than on every page they land on. It appears with the first panel
that registers a control, so the pages that have none never show a switch that
would act on nothing.

**A page that stops asking.** Three conditions hold the timer, and each of them
is a fan out that would have gone to every machine for nothing. A hidden tab
asks nothing at all, and coming back to the tab takes a reading straight away,
because the one on screen is as old as the time spent away from it. A panel in a
view that is not open is not read: one of the Cluster page's three cards is on
screen at a time, and the other two would redraw tables nobody is looking at. An
open dialog holds all of them, because every one of these pages names the
machine it is about to disturb in a modal and the row that dialog was opened on
is in the table underneath: that table must not move while the sentence is being
read.

**The reading itself, unchanged.** The timer calls what the button calls. An
automatic reading is the manual one, drawn into the same panel by the same
render, disabled and turning on the same glyph while it waits, and reported in
the same banner when it fails. A second path to the same table would be a second
set of bugs, and the one that runs unattended is the one nobody would see fail.

The next reading is scheduled from the end of the last one and not from the
start of it, so a cluster that takes longer than ten seconds to answer cannot
stack requests behind itself.

It is called an automatic **reading**, and the word Refresh stays out of it for
the reason the manual control avoids it.

### What it made visible

Each of these renders had only ever run once per page load, and three of them
carried the assumption. A panel whose second reading found less than its first
would have shown both answers at once: the sentence saying no node published a
pool, over the pool grid from a minute earlier, and the same for the resource
and Ceph tables. Every one of those branches now takes down what the reading
before it drew, and the branch that succeeds takes down the sentence that said
the reading was impossible. A control that reads a panel twice is what turned
those into paths that actually run.

<a id="d38"></a>
## D38 - Settled: the completion offers every variable the installed collection declares, behind the curated table

`app/inventory/vocabulary.py` is 81 variables a human read off four
authorities and wrote prose for, and the completion in the inventory editor
offered exactly those. `seapath_alloc_strategy` is the case that ended that
arrangement: written by a real site in a real inventory, defaulted by
`deploy_seapath_alloc`, documented in that role's README, and absent from the
four reference inventories the table was built from. So it was never typed into
the table, the completion never offered it, and the only fix available was a
commit here.

That is the shape of the problem rather than one missing entry. The service and
the collection are released separately, a site runs the collection it
installed, and a table that has to be edited in step with a repository it does
not ship is a table that is wrong on every node that updated one and left the
other. Two places to edit for one fact is the defect; the missing variable is
the symptom.

**The vocabulary keeps its curated half and grows a derived tail read off the
installed collection at the moment it is asked for.** `GET
/inventory/vocabulary` answers the reviewed entries first, then every variable
the collection declares that they do not account for, marked `reviewed: false`.

### Where the information already is

Two places in the collection, and both were written by whoever wrote the role.

`roles/*/defaults/main.yml` and `roles/*/vars/*.yml` give the role that
declares a name and the value it falls back to. That half was already scanned
for `lexicon.declared`, and it is the half that carries the plumbing:
`cephadm_install_registryurl`, `configure_ha_crm_command_path`.

The variable table of `roles/*/README.md` gives the prose, and it is the only
machine readable place a variable a role *requires* appears at all: a role that
requires a variable does not default it, so `cephadm_network`, `isolcpus`,
`cpumachines` and `ceph_osd_disks` are in no `defaults` file. The tables are
regular across the collection, 46 of them, and the rule for taking one is its
first column header: `Variable`. Nothing else is read. The same READMEs
document metrics, allocation strategies, paths, thresholds and the members of a
list entry in tables of the same shape, and taking those would offer `gauge`,
`spreading` and `Purpose` as things to write in an inventory. On the installed
collection the two sources yield 202 declarations, some ninety of them carrying
a sentence.

### What a derived entry is allowed to say

Everything it carries comes from the collection. The name, the role, the
default, the type and the sentence are copied; a variable no README documents
gets `Declared by configure_ha.` and stops there. Inventing a summary would
make a derived entry indistinguishable from a reviewed one, and the reviewed
ones are worth reading precisely because none of them was guessed.

The scope is the one claim this makes on its own, and `any` is the honest one:
Ansible resolves a role default wherever the machine is described. That leaves
the tail out of guest entries, where what may be written is `guest.xml.j2` and
the deployment roles, reviewed above.

A name the curated table already carries is dropped from the tail rather than
merged into it. `isolcpus` carries a caution about a machine that reboots into
a state where the housekeeping CPUs have nothing left, which no README says,
and a README sentence overwriting it would be a regression dressed as
freshness.

### What it costs, and what pays for it

A completion list is judged on its worst entry, and 202 derived names include a
hundred of role plumbing. Three things keep that from spending the curation.
The reviewed entries are ranked ahead of the derived ones at equal prefix
match, so the eight rows an operator sees fill with the curated table first. A
derived row says `not reviewed`, in the words the deployment page already uses
for a playbook read off the collection. And the tail is absent from a node with
no collection installed, where the service answers with the curated half alone
rather than guessing.

The freshness is bounded by the same fingerprint the run history uses: the
lexicon is cached against `catalogue.identity()`, the version in `MANIFEST.json`
plus a hash of `FILES.json`, so installing a collection is picked up without a
restart, and editing a role in place inside an installed collection waits for
one. That is the right boundary for a service that records which code converged
a machine.

### What it stayed clear of

A schema. Nothing here refuses a commit because a variable is absent from the
collection, and `validate()` is untouched. The tail feeds a completion and a
suggestion, both of which an operator can ignore, and a site's own variable
read only by its own templates stays as legitimate as it was.

<a id="d39"></a>
## D39 - Settled: the guests are subtracted from a convergence, and a run can be narrowed

Eight catalogue entries name `VMs` in their `hosts:` line, `seapath_setup_main`
among them. A convergence therefore reached into every guest the inventory
declares, over SSH, as the `ansible` account. That works for a guest built from
a SEAPATH image. A site's guests are appliances, Windows machines and vendor
images, and with `any_errors_fatal = True` the first one that refuses a
connection ends the whole convergence of the machines the operator came for.

So the default scope subtracts the group: a run whose playbook names the guests
is launched with `--limit all:!VMs`.

A limit decides which hosts a play runs on and leaves `groups['VMs']` alone, so
the roles that loop over the guest list to create, define and start the guests
keep seeing every one of them. What the subtraction removes is the plays that
reach *into* a guest over SSH: `detect_seapath_distro`, the five prerequisites,
the hardening, and the `wait_for_connection` of `deploy_vms_standalone`.

**The subtraction is a limit rather than a catalogue rewritten.** `targets`
stays copied from the playbook's own `hosts:` lines, because it answers "what
does this playbook play" and that answer is upstream's. What this service sends
a run to is a separate question, answered on the command line the run records,
where an operator can read it. The card and the confirmation name the guests
being left out, so the two statements sit side by side rather than one quietly
replacing the other.

**A run can now be narrowed, to any set of groups and machines.** [D8](#d8) refuses a
tag selector and that stands: tags were never a public interface, and a
combination nobody has ever run is not a smaller version of a playbook. A host
pattern is the interface Ansible documents and the first thing an operator
reaches for on a control machine. The difference that makes it acceptable here
is that the name is chosen from the inventory's own groups and hosts and checked
against them before it reaches a command line, so it is a list rather than the
free form field this service refuses to have.

Three consequences were accepted deliberately.

- **A narrowed run is the same playbook against fewer machines.**
  `cluster_setup_ha` limited to one member of three still forms no cluster, and
  reports success doing it. The confirmation says so wherever a narrowing is
  chosen, and the judgement is the operator's, exactly as it is when they run
  the same playbook from a control machine. The one thing refused is a scope
  with no machine in common with the playbook's targets: Ansible accepts that
  and ends green having converged nothing, which is the worst of the three
  possible answers.
- **`peer_reachable` follows the scope.** It names the machines the run will
  play rather than every machine in the file, so a node whose neighbour is down
  converges itself by narrowing to itself. That is half of what narrowing is
  worth on a live site.
- **`distribution_matches` does not follow it.** The check is about the
  distribution *this* node runs, and this node is where a wrong prerequisites
  playbook does its damage. A narrowed run that excludes this node is refused
  along with the others, which refuses more than strictly necessary. Reading
  another machine's `/etc/os-release` is not something this service does, and
  guessing would be worse than refusing.

**The choice is made before Apply.** The first version put the selector inside
the confirmation, which contradicted the screen: the card listed the groups, the
operator pressed Apply expecting that list to be what runs, and was asked a
question they had no reason to expect. So the card carries `Choose machines`
beside Apply, the scope line on the card follows what was chosen, and the
confirmation restates it. The window is checkboxes rather than one choice,
because `--limit` takes a union and an operator converging two hypervisors
should not have to launch twice. Nothing checked is the default, which is how
the way back to the playbook's own scope stays a checkbox rather than a fourth
control.

The pattern matching behind the machine names is Ansible's, restricted to the
operators the catalogue uses: union, intersection, exclusion and the subscript.
It feeds the sentence an operator reads before confirming, never the run itself,
which carries the playbook's own patterns and the limit. A pattern it cannot
read, a wildcard in a derived entry, is reported as unread rather than answered
with a guess.

<a id="d40"></a>
## D40 - Settled: the clock is read from the exposition, and the PTP level is published by ptpstatus

A sampled value carries the time of the machine that produced it, so whether
a hypervisor's clock is synchronised belongs to the real time question beside
the isolated cores. The Real time page answers it with two rows of the
conformance matrix, for every machine, and adds no scrape to do it.

**The kernel clock comes from `node_exporter`.** Its default `timex`
collector publishes the flag chrony maintains, and chrony is what `timemaster`
runs whatever feeds it, an NTP server or the PTP hardware clock. So one flag
answers "is this clock synchronised" for both protocols, with chrony's own
error bounds beside it. The `systemd` collector adds the state of
`timemaster.service`, which is read first: the kernel keeps its synchronised
flag for hours after the last correction, and a clock nobody disciplines any
more would otherwise read as fine.

**The PTP level is published by `ptpstatus`, upstream.** `ptp_status_vsock`
already runs `ptpstatus.sh`, which asks `pmc` every second and derives the IEC
61850-9-2 `SmpSynch` the guests are told over vsock: 2 for a grandmaster
traceable to a global reference, 1 for one that is not, 0 for none. It wrote
that to `/var/run/ptpstatus`, which no exporter reads. It now also writes
`seapath_ptp_*` to the textfile directory `seapath-alloc` writes to, every ten
seconds and at once on a change, which is D27's move again: the host computes,
the exporter publishes, this service reads one current value. Asking `pmc`
from here would have meant an SSH command per page refresh, or a second
implementation of a derivation the guests already depend on.

What was accepted: a node running a collection older than that change reports
`not published` on the PTP row where its inventory declares a PTP interface,
and names `ptp_status_vsock` as what adds it. The NTP side stops at chrony's
own flag and bounds: which source chrony selected is `chronyc tracking`, which
nothing publishes yet.

<a id="d41"></a>
## D41 - Settled: a guest is measured from inside, over the trust the operator installed

`cyclictest` on a hypervisor measures the scheduler a guest waits behind
([D24](#d24)). The application inside the guest waits for that plus the
virtualisation: the scheduling of its vCPU threads, the VM exits, the
virtualised timer. Neither figure can be derived from the other, and the pair is
the interesting object, since the difference between two measurements taken
under the same inventory commit is what virtualisation costs on that machine.

**The first design was a probe VM, and it was dropped.** The service would build
a preconfigured guest, deploy it, measure inside it and dispose of it. What that
costs is a guest image carrying `rt-tests` and cloud-init, `cloud-localds` in
this container to build the seed, an RBD image and a Pacemaker resource on a
cluster, placement that does not move mid measurement, two inventory commits and
three runs per measurement. What it buys is the latency of a guest nobody runs.
Meanwhile the guest whose number actually matters is already on the machine: the
one carrying the application, configured by the site, pinned by
`seapath-alloc`. So the feature is a verification of the operator's own guest,
which is what this service is for.

**It is one guest at a time.** The upstream playbook plays `VMs`, and left alone
that loads every guest of the inventory at real time priority at once, so each
guest would report the contention between the measurements rather than its own
latency. The entry carries `scope_required`, the only one that does, and a
launch naming no guest is refused with that sentence. `app.runs.scope` also had
to stop subtracting the guests for a playbook whose `hosts:` line names nothing
else, since [D39](#d39)'s subtraction would leave this one nothing to play and
the run would end green having measured nothing.

**The trust into the guest is the operator's to install.** This service writes
the `authorized_keys` of the `ansible` account on the machines, and that bound is
load bearing: appending to a file inside a VM would be the service configuring a
machine outside Ansible. So the Real time page shows this node's public key with
its fingerprint and copies it on request, and says the three things a guest needs
to be measurable: an `ansible_host` on its entry, that key in the account Ansible
connects as with sudo, and `rt-tests` installed. Where the guest is created with
cloud-init, the same line belongs in the `ssh_authorized_keys` of its
`cloud_init` mapping, and the deployment installs it. A password prompt that
pushed the key with `ssh-copy-id` was considered and refused for the same
reason, and it would have meant holding a credential for a machine this service
otherwise never authenticates to.

**What it costs the guest is said before it runs.** The measuring threads share
the vCPUs with the application, in the same scheduler, for the whole duration:
this is more intrusive than the machine measurement, where the guests at least
keep their own priorities. The confirmation names the guest and says so, and the
`guest_addressable` precondition names the missing variable while no guest
carries an address.

**The numbers are in the guest's terms.** The priority is compared with the
priorities of the guest's own real time threads, and the CPU list is the guest's
own numbering. The isolated set is not offered by name as it is for a machine: a
guest publishes no exporter, so what is isolated inside it is not read from
here.

Two things were left out deliberately. `hwlatdetect` inside a guest is not
offered: the tracer holds interrupts off to catch the firmware taking the CPU,
and inside a guest it cannot tell that from the hypervisor preempting the vCPU,
which is the one distinction it exists to make. And the placement the guest had
at the moment of the measurement is not recorded on the run: the CPU pool view
reads it live from each node's exporter, and the run already carries the
inventory commit, so what is missing is only the history of a placement
`seapath-alloc` chooses at every start.

<a id="d42"></a>
## D42 - Settled: the interrupt row asks where the process bus interrupts are, not how many reach an isolated CPU

The row read `57 of 227 reach an isolated CPU`, in amber, on every machine,
forever. It counted the entries of `/proc/irq` whose `smp_affinity_list`
intersects the isolated set, which answers a question nobody acts on and
answers it backwards for SEAPATH.

Backwards, because the interrupts of the process bus card belong on an isolated
core. A sampled value arrives as a NIC interrupt, and an interrupt handled on a
housekeeping CPU waits behind whatever else that CPU is doing, which is the
latency the whole isolation exists to remove. `nics_affinity` is where a site
writes that placement, `configure_nic_irq_affinity` is what applies it, on every
link up rather than once at boot, because the driver resets the mask in
`ndo_open()`. So the deliberate ones were being counted among the offenders.

Permanently amber, because the non managed interrupts keep the boot mask, which
covers every CPU. `isolcpus=managed_irq` moves what the kernel manages and
nothing else, so a correctly tuned machine has dozens of masks still reaching
the isolated set and no act of an operator changes that. A row that is amber on
every machine of every cluster is a row an operator learns to skip, and it sits
next to rows that are not.

So the check is the comparison every other conformance check here makes.
`nics_affinity` on one side, read out of `extra` where the parser leaves the
variables this service does not model. `seapath_alloc_irq_info` on the other,
which the allocator already publishes: one series per interface and CPU group,
read from `/sys/class/net/*/device/msi_irqs`, so the storage and USB vectors the
kernel placed itself stay out of it. Four outcomes, and each one is an act: the
declaration holds, the interface carries no interrupt where it was declared, it
carries them somewhere else, or nothing is declared at all. A list of CPUs
holds when every queue fires on one of them: the role writes the whole list on
each queue, and the kernel delivers each to a single CPU of it.

**The case that justifies it is the CPU that is not isolated.** The reading
describes only what reached an isolated core, on both paths, so an interface
pinned to a housekeeping CPU is an absence rather than a value. The check
derives it from the declaration and the isolated set, which it already has, and
names the CPU. Everything else reports that placement as a success: the role
applies it, the daemon logs `pinned eno1 IRQs to cpu 2`, and the mask is exactly
what was asked for. `validation.py` warns about the same thing at the moment the
inventory is written, where it costs a convergence less to find out.

**The old count survives as a sentence, with the NIC interrupts taken out of
it.** It still says something true, that a mask is a permission rather than a
measurement, and it belongs behind the click with the rest of the reasoning
rather than in the column an operator scans.

**The local node reads it from `/sys` and `/proc`, the same way.** The quadlet
mounts `/sys` read only and shares the host's network namespace, so
`/sys/class/net` is the machine's own interface list. It describes only
interrupts on isolated CPUs, like the exporter, because a local column answering
more than the others is [D36](#d36) undone.

**What it does not do is write a mask.** The fix for every finding here is an
inventory edit and a run, which is the whole design.

<a id="d43"></a>
## D43 - Settled: the run an action launches is watched over the page that launched it

Almost everything this service does to a machine is a playbook. Standing a
guest up, moving a resource, putting a node in standby, measuring a latency,
converging a whole inventory: each of them is a `POST /runs` and a run id. Each
of them also replaced the page the operator was working on with the Runs page.

That navigation costs the operator the place they were standing in. Coming back
means the page, then the view inside it, sometimes the card and the row, and on
every one of these pages a reading that fans out to the machines of the
inventory before the answer is on screen again. An operator who starts a guest
and wants to see it running pays all of that to read one cell of a table they
were looking at when they clicked.

**The run is shown in a window over the page it was launched from.** Same
title, same progress line, same log, and a link to the Runs page for the whole
record. `static/runwatch.js`, and the markup is in `base.html` so it is on every
signed in page rather than copied into seven of them.

### Closing it is the point

The window is ignorable. Closing it stops this browser watching and does
nothing else: the run belongs to the service, it keeps going, its record is in
the history, and the Runs page has all of it. An operator who wanted the outcome
of an act and not its log closes the window and is already where they were.

That is what the navigation could not offer. A page that takes you somewhere
lets you leave by going back; a window lets you stay.

### The same log, from the same code

`static/runstream.js` holds the render of an event and the connection it
arrives on, and both views call it: the Runs page for its stream, the window for
its own. Two renders of one event stream would be two sets of bugs, and the one
an operator only sees for the length of a convergence is the one nobody would
notice going wrong.

### The reading at the end

A run that ends under an open window reads the page's panels again, through the
controls [D37](#d37) already attached. That is the other half of what the
navigation used to do: the operator who stayed to the end stayed to see what the
run did, and the table underneath was drawn before it ran.

Only while the window is open. One that was closed said the operator is not
watching, and a fan out to every machine of the inventory on nobody's behalf is
exactly what D37 is careful about. The window holds the timer while it is open,
like every other dialog here, so the reading at the end is the only one that
happens during a run.

### What it does not change

Nothing about the run itself: the confirmations that name the machines and the
disruption are where they were, the endpoint is the same, and the Runs page is
still the whole record, the history, the relaunch and the log to download. The
window is a view onto a run in flight and holds nothing the service does not
have.

### A window is also closed by clicking beside it

Taken at the same time, for every window in this UI. Escape already dismissed
the one on top by pressing the control it names in `data-dismiss`, so the page's
own teardown runs; a click on the scrim now presses the same control. Both ends
of that click have to land on the scrim, because a selection that starts on a
value inside the window and ends past its edge is released outside it, and an
operator who loses a form that way stops selecting text in these windows
altogether.

<a id="d44"></a>
## D44 - Settled: a navigation inside a release fetches the document and nothing else

Moving between the tabs of this UI was slow for reasons that had nothing to do
with the machines it reads. A click on Cluster cost, in order: the document,
with the whole stylesheet inside it, sixty seven kilobytes no browser was
allowed to keep; a conditional request for each of the seven scripts a signed in
page loads, every one of them answering 304; two API requests ahead of the
page's own, for the three strings of the top bar; and then the readings the page
is actually there for. On a laptop reaching a node through an ssh tunnel, half a
second went by before the first exporter was asked anything.

The bar was the visible part. The palette was already settled before the first
paint, and the two switches beside it were not: the document drew them in their
off position and the scripts at the end of it corrected them, so the automatic
reading looked like it was turning itself on at every hop. The node's name and
the identity blinked through their placeholders on the way back to the values
they had a second ago, and a `sessionStorage` key had been added to paper over
that.

**Four changes. None of them puts anything on screen that is older than the
document which carried it.**

### The stamp is also what makes an asset cacheable

Every asset URL this service emits carries the version that served the page, so
that a browser can never pair a script from one version with a page from
another. The same stamp answers a second question: a URL naming one release can
only ever answer with one release's bytes, so `_StampedStatics` hands it over as
`public, max-age=31536000, immutable` and is never asked about it again. A
navigation inside a release therefore fetches the document alone.

Everything else keeps `no-cache`, which is what an unstamped URL, and a stamp
from another version, need from a service that may have been upgraded under the
browser holding them. That is the case the revalidation was there for, and it
still costs one conditional request and answers 304.

### The stylesheet is linked again

It was carried inside every document precisely because the assets answered
`no-cache`: a linked stylesheet then stood a conditional request between the
navigation and the first paint, and every hop rendered unstyled while it was in
flight. The stamp removes that reason. The first page of a release fetches the
stylesheet once, every page after it is drawn from the browser's own copy, and
sixty seven kilobytes leave every document. The vendored xterm stylesheet on the
Node page is linked the same way.

### The top bar is rendered by the service that serves the page

Who is signed in, this node's name and its mode are the same three strings on
every page between two runs, and the service holds all three: the session for
the first, and for the other two the same local reading `/node` answers with.
They are in the document now. `chrome.js` reads the user and the role back for
the pages that gate an action on the role, the `sessionStorage` key is gone with
the gap it covered, and two requests leave the front of every screen. The
reading is guarded, because no screen of this service may fail to render because
a file under /proc could not be read.

The Node page hands its own reading of `/node` to the bar, which is where an
operator watches a rename or a cluster join land.

A session that ended under an open page was noticed by that same reading. It is
`api.js`'s job now: a 401 on any page that has a bar sends the operator to the
sign in page, where they used to be left reading a refusal they could do nothing
about.

### The switches are drawn once

The head of every page resolves the palette and the position of the automatic
reading from this browser's storage and stamps both on the root element, and the
script under the bar marks the two controls from it, in the paint that draws the
bar. `theme.js` and `reread.js` take the controls over as they load and set the
same two values, so nothing moves when they arrive, and both keep the root
attributes true afterwards.

### What it does not change

No reading of a machine is cached anywhere by this. Every panel on screen was
read while the page was being drawn, a confirmation that names a machine is
still built from a fresh reading, and [D37](#d37)'s control and its timer are
still the only things that replace an answer on screen. What went away is the
cost of asking for the same furniture again.

### What was left, and where it went

Two costs on the same path were named here and left alone: the inventory read,
parsed and validated once per endpoint, and the exporter fan out repeated once
per endpoint. [D45](#d45) takes both.

The third, a cache in the browser that paints the last answer while the fresh
one is in flight, is not taken and is the one to be careful with: it can only be
done by a panel that says on screen how old what it is showing is. A Pacemaker
view that looks live and is three minutes old is an operator moving a guest off
a node that has already failed over.

<a id="d45"></a>
## D45 - Settled: the same question is asked once per page, and an operator's reading asks the machines

[D44](#d44) took the cost of navigating out of the browser: a click now fetches
the document and nothing else. What was left was the cost of answering it. Every
panel of a page is its own endpoint, and every one of them asks the same three
questions again.

Measured on a laptop against the fakes, with one machine in the inventory,
per API call:

| | before | after |
|---|---|---|
| `/inventory` | 19 ms | 6 ms |
| `/cluster` | 19 ms | 4 ms |
| `/storage` | 18 ms | 4 ms |
| `/vms` | 35 ms | 5 ms |
| `/containers` | 69 ms | 6 ms |
| `/playbooks` | 77 ms | 7 ms |
| `/realtime/pool` | 19 ms | 4 ms |

The Cluster page is two of those calls and the Real time page is three, so a
click that used to spend 40 to 75 ms of a substation hypervisor's housekeeping
CPUs before anything could be drawn now spends under 15 ms. On a real cluster the
fan out also stops being one HTTP round trip per panel per machine.

Four changes. Three of them cannot be seen from outside at all, because they give
the same answer to the same question; the fourth is a window of a few seconds with
a parameter that closes it.

### The commit hash is read, not forked

Every panel carries the commit it was drawn at, which is what lets an operator
tell a reading of the desired state from a reading of an older one. It came from
`git rev-parse HEAD`, a fork and an exec, twelve milliseconds on the machine this
was measured on, eight times per page. `InventoryRepository.head` now reads
`.git/HEAD` and the ref it names, loose or in `packed-refs`, which is a file read
and three hundredths of a millisecond. Anything the reader does not recognise
falls through to git itself, so a repository it cannot read still answers, one
fork slower. This is on the write path too, where a browser saving against a
commit another has moved past is refused, and that refusal is now as cheap as the
reading.

### The inventory is parsed once per text

`parser.parse` and `resolve.load` are functions of the document, so the answer is
kept per text and handed out as a copy of its own. The copy costs a hundredth of
the parse. Drawing the Containers page parsed the same YAML twenty three times,
because `groups` is asked once for the table, once for the undeclared units and
once per container to say which group scopes it; on top of that every endpoint
read and parsed the inventory into the typed model between two and eight times.

A copy is handed out because a caller is free to change what it received: that is
how a form builds the candidate it is about to commit. Two texts are kept, the
file as it stands and the candidate being checked against it.

What is not kept is the scan for the files the inventory names, which is the one
part of a reading that changes without the text changing: uploading a quadlet
clears the warning that it is missing, and it clears it on the next reading.

### One scrape of an exporter answers the page

The Cluster page reads Pacemaker and then Ceph, the Real time page reads the pool
and the conformance, the Containers page reads the exposition the pool already
fetched. Each of those is a fan out to every machine, and the scrape is work for
the machine being scraped rather than for this service: `node_exporter` answers by
reading `/proc`, `/sys` and every filesystem it can see, on a hypervisor whose
CPUs belong to its guests.

`ScrapeCache` keeps each exporter's answer for `scrape_window_seconds`, three by
default, and `CachingMetricsClient` is what the services are handed. A failure is
kept like an answer, because that is the expensive case: a machine that is down
costs the whole timeout, and a page used to pay it once per panel.

The window sits in a decorator around the client that opens a socket, which keeps
the list of things this service may reach over the network the short readable one
AGENTS.md asks for. It wraps the injected client as well, so the suite runs
through the window: a window nothing exercises is a window nobody knows the shape
of.

### The bound: `fresh=1`

The window must never stand between an operator and a machine. The reread control
of [D37](#d37) and the timer behind it both send `fresh=1`, which empties the
window before the reading starts, and the endpoints that fan out declare that
parameter in OpenAPI so an automation client asking what the cluster is doing
right now can send it too.

That is the whole freshness story, and it is why the other three changes matter
more than this one: they are identity transformations, and this one is a few
seconds bounded by the gesture that means now.

### What it does not change

Nothing about what is on screen. Every panel of a page was still read while that
page was being drawn, a confirmation that names a machine is still built from a
reading taken then, and the run record still carries the commit the run
converged. No answer is kept across a page load: the window is shorter than the
time it takes an operator to move between two tabs and come back with a question.

`scrape_window_seconds: 0` turns the window off and restores the behaviour this
service had, at one scrape per panel. There is no setting for the other three,
because there is nothing to turn off: the same input gives the same answer.

<a id="d46"></a>
## D46 - Settled: a panel is drawn from what this browser last read, and says so

[D44](#d44) took the assets out of a navigation and [D45](#d45) took the cost of
answering it. The wait was still there, because neither of them touches what a
navigation actually is over an ssh tunnel to a substation: one round trip for the
document, and a second for the answers the panels are drawn from. On a page that
asked for those answers in stages it was three or four.

Measured in a headless browser with 80 ms of added latency per request, which is
what a tunnel to a substation costs, coming back to a page already visited:

| | before | after |
|---|---|---|
| Node | 305 ms | 107 ms |
| Cluster | 188 ms | 105 ms |
| VMs | 186 ms | 104 ms |
| Containers | 181 ms | 106 ms |
| Real time | 460 ms | 106 ms |
| Deployment | 378 ms | 177 ms |
| Inventory | 353 ms | 108 ms |

The service answers those in four to seven milliseconds, so what is left is the
network: 105 ms is the one round trip that fetches the document, and it is the
floor until a navigation stops fetching one. A first load still pays the rest of
it: the numbers above are the second visit, and the first is 270 to 540 ms
because nothing has been read yet. That is the price of arriving somewhere, and
it is worth paying once.

### The three changes

**A page asks for everything it needs at once.** The Real time page waited for
the inventory, then for the guests, then for the rest; the Deployment page waited
for the inventory, then for five answers, then for the catalogue; the Inventory
page waited for the folder, then the history, then the replicas. None of those
answers depends on another. What does depend on order is the rendering, and that
order is unchanged: the inventory names the machines a run plays and which of
them is this one, and the measurement panels filter to that name, so a panel
drawn while it was in flight showed every machine on a page about one.
`API.started` is a request sent now and awaited later, and it is the whole of the
mechanism.

**One answer is deliberately left out of the wait.** The Inventory page's
replicas panel asks every other machine whether it holds this commit, which is an
ssh to each of them: on a three node cluster with one node down it is the slowest
thing this service does, and it stood in front of the folder, the editor and the
history. It fills in when the peers answer.

**A panel is drawn from what this browser last read, before anything is asked.**
`static/kept.js`, and the pages that carry a reading of the machines use it. The
reading that follows redraws the panel, which is the same render from the same
code, so what a kept answer can show is exactly what a fresh one showed a moment
earlier.

### What makes it honest

Three rules, and they are the design rather than a caveat on it.

**A panel showing a kept answer says so, with its age**, in the line the spinner
was in: "What this browser last read, 20 seconds ago. Reading again." The reading
hides it. A reading that fails leaves it, with the time the answer was read, for
as long as the panel is on screen. Nothing on screen is presented as current when
it is not.

**Nothing can be acted on from a kept answer.** The controls of the panel are
held until the reading lands, the panel's own: on a page read in two answers,
the first one to land gives nothing back to the other. Every act of this service
names a machine and most of them restart something under a running VM, and the
row an operator aimed at may have moved since: migrating a guest off a node that
has already failed over is exactly the accident this would otherwise introduce.
The reread control is left alive, because asking for the reading is the one
thing an operator may do to a panel in that state. A reading that fails gives
the controls back, because a panel nobody can act on is worse than an old one,
and the banner says what failed.

**It is this browser's memory of what it drew, and never a cache in front of the
service.** Every reading still reaches the API, `fresh=1` still reaches the
machines, and nothing in the browser answers a question on the service's behalf.
It is kept in `sessionStorage`, which is this tab: a page opened in a new tab is a
first load, closing the tab forgets it, and signing out clears it so the next
person to sign in is not shown what the last one was reading. It is keyed per
node, because two nodes reached through two ssh tunnels are one origin to the
browser, and per release, because a payload kept by one version and drawn by
another is a render dying on a field that moved.

Two things are left out. The editor on the Inventory page holds text an operator
is about to commit, and drawing a kept copy of it is how somebody saves over a
change they never saw: the file is fetched, as it always was, and the request for
it now leaves with the folder's rather than a round trip behind it. The replicas
panel of that page is left out too, because a kept answer there would claim the
other machines hold a commit nobody has asked them about.

The Node page holds nothing, because it carries no act aimed at what it reads:
its one control opens a shell on this machine. It says the age of what is on
screen like every other page, and its own timer replaces it within five seconds.

### What the browser found that the tests could not

Two defects in this, both found by driving a headless Chrome over the DevTools
protocol with 80 and 400 ms of added latency, and both invisible to a test that
reads the scripts as text.

The asset stamp is the first, below. The second: `Kept.hold` took the id of a
panel and disabled the controls inside it, which is right for a card full of
rows and wrong for a page whose acts are single buttons. On the Inventory page it
found nothing inside `add-file`, `new-file` and `commit`, and left every write
live under a kept answer. It now holds the element itself when the element is a
control, and the test names that.

### The stamp now carries the build

D44 made a stamped asset immutable for a year, keyed on the release alone. That
is a trap the moment two builds of one version exist, or a file is edited under a
running service: one URL, different bytes, held for a year, and a page from one
build running a script from another. It was found here the ordinary way, by a
change that did not take effect. The stamp carries the release and the file's own
timestamp, so any edit is a new URL, and the test says so.

### What is not done

A navigation still fetches a document and rebuilds a page. Keeping the shell and
replacing only the content, with the History API, would make a tab change local
and take the last round trip out too. It would also mean every page script
becoming mountable and unmountable, which is a different shape for this UI than
the one file per screen it has now. The numbers above say what it would buy: the
hundred milliseconds that are left.

<a id="d47"></a>
## D47 - Settled: a list of runs answers what a list needs, and a page reads each thing once

The Runs page took four seconds on every click, on a node reached through an ssh
tunnel, long after [D44](#d44), [D45](#d45) and [D46](#d46) had made the other
pages arrive in a tenth of that. The waterfall said why, and none of it was
caching.

Opening the page read the history, opened the newest run, read the history again
to move one highlight, and then the run's own event stream ended, which read the
record and the history a third time. Five readings in series for one page, each
of them the whole history. On a commissioned node the history is six hundred
kilobytes, because a run record carries a duration per task and a list carried
fifty records: one and eight tenths of a megabyte to draw fifty rows of five
fields.

Measured in a headless browser with 80 ms of added latency, against fifty runs of
a commissioning playbook:

| | before | after |
|---|---|---|
| API calls | 6 | 3 |
| `GET /runs?limit=50` | 3 times | once |
| `GET /runs/{id}` | twice | once |
| transferred, coming back | 1776 KB | 43 KB |
| history readable | 1.9 s | 110 ms |

### A list answers what a list needs

`GET /runs` answers a `RunSummary`: the id, the playbook, the state, whether it
was a preview, when it started and finished, who launched it, the inventory
commit and collection version it ran with, the return code, the guest a generated
play acted on, and the message. What a run *did* stays on `GET /runs/{id}`: the
tasks and their durations, the hosts it reached, the command, the variables it
was launched with, the files it was given.

That is a change to the surface an automation client reads, and it is the right
way round: a client watching a run polls that run, and one listing the history
was being handed every task of every run to draw a table of five columns. The
service itself keeps reading full records internally, which is what the
measurement list on the Real time page is filtered from.

### A page reads each thing once

Opening a run marks its row in the list already on screen rather than reading the
history again. The list is read again when a run *ends under the page*, because
the badge of its row has just changed, and only then: a run that was already
finished replays its events and ends the moment it is opened, which is what made
the third reading. The run the page opens on arrival is asked for beside the
list rather than after it, and the list itself is painted from what this browser
last read, under D46's rules.

### The same defect, looked for everywhere else

The question this raised is the one worth asking after any finding: where else.
Driving a browser over every page of the UI and counting what each one asks the
node for turned up three more, all of the same family, and nothing else.

**The history was read whole to answer for a few.** `RunStore.list` opened and
parsed every run directory on the node, sorted them, and returned the first
`limit`. The ids are timestamps and the directory names are the ids, so the
newest are known before anything is opened: `limit` now bounds the work. On four
hundred runs, `list(limit=50)` goes from 36 ms to 6 ms, and the Real time page
asks for two hundred records three times over to find its measurements.

**The Real time page downloaded the whole catalogue for three entries.** It
draws one launch panel per measurement, and forty entries with their variables is
thirty three kilobytes, plus a scoping plan computed per entry for the ones it
ignores. `GET /playbooks?id=...` narrows it, and that page asks for the three it
draws: 33 KB becomes 4.5 KB and 13 ms becomes 5 ms. The Deployment page still
asks for all of it, because it lists all of it.

**The Node page polled itself every five seconds.** Four requests to the node,
forever, whether anybody was looking or not, over a link an operator reaches it
through. [D37](#d37) settled that an automatic reading is the switch in the top
bar and a control on the panel, and the reasoning applies here exactly: a page
that refetches by itself spends a substation hypervisor's cycles on nobody's
behalf. That page predates the decision; it now carries the control and obeys the
switch like every other.

### The tab carries a mark

A browser asks for `/favicon.ico` on every page of an origin that has none. An
operator keeps one tab per node open through several ssh tunnels, so that was a
round trip and a 404 per visit, for a blank square; on the deployment this was
measured on, something in front of the service answered it with eighty
kilobytes of HTML. The icon is `static/favicon.svg`, drawn for both palettes
because it sits in the tab strip, stamped like every other asset and therefore
fetched once per build.

<a id="d48"></a>
## D48 - Settled: a guest's cloud-init seed is built by the role, in this container, and the image carries the tool

A guest whose inventory entry carries a `cloud_init` mapping is created with a
NoCloud seed disk beside its system disk. `cloud_init_seed` renders `meta-data`,
`user-data` and, where the mapping asks for it, a netplan `network-config`,
builds the three into a small image with `cloud-localds`, uploads it to the
hypervisor and attaches it. Inside the guest, cloud-init finds the disk by its
`CIDATA` label on first boot and applies it.

What that buys is the address. A SEAPATH VM image built with the
`SEAPATH_CLOUD_INIT` class carries cloud-init and nothing site specific, so the
hostname, the IP address and the keys authorised in the guest move out of the
qcow2 and into the entry that declares it: one image, one entry per guest,
versioned with the rest of the inventory.

### Where the seed is built decided the rest

The role delegates the build to `localhost`, which means the control machine,
which for a run launched here is this container. So building a seed is something
this service's container does, and the rule of [AGENTS.md](../AGENTS.md) has to
be held against it.

It holds. What the rule forbids is this service reaching a machine outside
Ansible. The seed is built by the upstream role, from the inventory, exactly as
it is built on a checkout of `seapath-ansible` driven from a laptop, and
attaching it is the deployment role's own task. The service writes the mapping
into the inventory and stops there, which is the same act as writing `vm_disk`.
The rule would break if this service built the seed itself and put it beside the
guest's disk. That is a different act, and nothing here performs it.

The consequence is a package. `cloud-localds` is in `cloud-image-utils`, which
is now the sixth tool in the image, and it pulls `genisoimage` for the
filesystem and `qemu-utils` for the qcow2 format the role asks for. The same
package is a dependency of a conventional control machine, which is what keeps
the acceptance criterion of AGENTS.md true: an inventory exported from here
converges the same way from a checkout, provided that checkout can build the
seed too. The role's README says so, and so does the sentence the precondition
below prints.

[D41](#d41) counted `cloud-localds` in this container among the costs of a probe
VM and dropped that feature. The package arrives here for a different guest: the
operator's own, the one carrying the application, where the seed is what takes
the address out of the image. The probe VM stays dropped.

### Two ways it fails, and one precondition that says which

`deploy_vms_cluster` and `deploy_vms_standalone` carry `seed_buildable`, unmet
only while a guest of the inventory actually asks for a seed.

- **The tool is missing.** The run dies on the task that calls it, a minute
  after the operator confirmed a deployment of every guest the inventory
  declares. The refusal names the guests and the package.
- **The role is missing**, which is a collection older than the cloud-init
  support upstream. Nothing reads the mapping, so the run ends green, the guest
  is created with no seed disk, and it comes up with whatever its image was
  built with. On a substation network that is a duplicate address rather than a
  missing one, which is why the silent case is refused as hard as the loud one.

Checked as a precondition rather than as validation of the inventory: the
mapping is correct, and what is missing is on this node. The role is looked for
as `roles/cloud_init_seed/tasks/main.yml` in the installed collection, beside
the reading that answers whether a playbook is there at all, since the catalogue
and the collection move separately by design.

### What was accepted

The seed is built and attached when the guest is created. Both deployment roles
skip their whole creation block for a guest the hypervisor already has, so
editing a `cloud_init` mapping afterwards changes nothing until the guest is
recreated with `force`, which destroys it and whatever it had written. The
precondition stays silent about that. The place for it is the form that writes
the mapping, and it has to say it where an operator reads it.

The precondition is also asked of the inventory rather than of the hypervisor.
Both roles skip the creation of a guest the machine already has, the seed
included, so a run whose seeded guests all exist would have gone through and is
refused anyway. Knowing which guests exist means the exporter fan out of the
VMs page, on a listing drawn at every visit to the Runs page, and the remedy is
the same either way: the package, or the collection that reads the mapping.

### One form section, three variables

A guest declared through the form arrives with no network at all, and that is
worth stating plainly because it was a surprise on the first real deployment:
`guest.xml.j2` renders an interface only where the entry declares one, so a
guest whose entry names its files and nothing else is a domain with no NIC.
Meanwhile the image the form uploads carries no address, which is the point of
building it with cloud-init. So one section of the form writes three variables,
each with its own reader:

| Written | Read by | What it is |
|---|---|---|
| `bridges` | `guest.xml.j2` | The interface the domain gets, and the MAC on it |
| `cloud_init` | `cloud_init_seed` | The seed the guest applies on its first boot |
| `ansible_host` | Ansible itself | Where a later run reaches inside the guest |

**The address is typed once and written twice.** The seed is what gives the
guest its address; `ansible_host` is what says where to find it afterwards.
Those are two statements, both true of the same address, and a form that asked
twice would eventually be told two different things. Writing the second from
the first is also what makes a guest declared here measurable, since
`ansible_host` is what [D41](#d41)'s `guest_addressable` looks for. On DHCP
neither is written: nothing here knows what a lease will give, and a guessed
`ansible_host` is a run that dies on `unreachable`.

**The seed matches the interface by its MAC.** What a guest calls its first
interface is the guest's business, `enp1s0` under systemd naming and `eth0`
where that is disabled, and none of it is readable from this service. The MAC is
in the entry because the entry is what puts it in the domain, so it is the one
handle true on both sides. Where a bridge is named and the MAC field is left
empty, this service generates one in the QEMU range the reference inventory
uses, and the answer reports it: on that bridge the MAC is the guest's identity,
and a DHCP reservation or a switch's port security is written against it. Where
no bridge is named the interface is the operator's own XML's, and an address
with no MAC beside it is refused rather than matched against a guessed name.

**The refusals are about what the operator cannot see.** An address without its
prefix, a gateway outside the network the address puts the guest on, a
multicast MAC, DHCP beside an address a lease decides. And the two that matter
most on a substation network, checked against the whole inventory rather than
against the field: an address another host already holds, and a MAC another
guest already carries. A duplicate address is a guest that half works, a
duplicate MAC on one bridge is a guest receiving somebody else's frames, and
both take a packet capture to explain afterwards.

The inventory rule that goes with it is `addresses_are_unique`, which now walks
the guests as well as the machines. Two hosts of one file on one address is
wrong whichever of them is a VM.

### The MAC is quoted, because Ansible reads YAML 1.1

Writing the first MAC through the form produced a domain carrying the MAC
41135080953. This file is written by ruamel, which resolves YAML 1.2, and read
by Ansible, whose loader is PyYAML and resolves YAML 1.1. In 1.1 a string of
colon separated digits is a sexagesimal integer, so `52:54:00:11:22:33` written
bare comes back as a number, reaches `guest.xml.j2` as a number, and renders a
MAC nobody typed. The reference inventories quote their MACs, and this is the
reason.

So the editor asks PyYAML how Ansible will read each string it is about to
write, and quotes the ones that would come back as something else. Asked of the
parser Ansible uses rather than answered from a list of patterns: the same trap
catches `yes`, `no`, `on` and `off` as booleans, and a list of patterns is a
list somebody has to keep. A string that comes back as itself is written bare,
so `52:54:00:e4:ff:02`, which has hexadecimal digits in it and is a string in
both versions, stays unquoted and the file still reads like one somebody wrote.

### A brought XML already says which MAC the guest carries

The first guest declared on a real machine with an address came with a plain
`.xml`, and was refused for want of a MAC: name a bridge, or give the MAC of the
interface the XML declares. The XML was in the folder, committed one step
earlier, and it said the MAC. The refusal asked the operator to copy a value
this service could read.

It also hid a worse case. A bridge named beside that XML would have gone
through: `bridges` written, a MAC generated, a seed matching it. Nothing renders
a brought XML, since the cluster role reads it with `lookup('file')` and the
standalone one renders a template with no `{{ }}` in it, so `bridges` would have
been read by nothing, and the seed would have configured a MAC the domain does
not carry. A guest with no network, from a form that accepted it.

So the file decides. A declaration naming an XML that is not a `.j2` template
reads the committed file and takes the MAC of its one interface, or checks the
one given against its interfaces when there are several. A bridge beside it is
refused. A `.j2` keeps the rules above, since a template renders `bridges` and
its MAC is this entry's to give.

**The seed does not need a MAC, and the first version of this said it did.** A
netplan `ethernets` entry selects its device by name, by name pattern, by driver
or by MAC. The MAC is the handle this service prefers wherever there is one: it
is written in the entry or in the XML, it survives a change of PCI slot or of
interface naming inside the image, and among several interfaces it is the one
thing that says which gets the address. An XML whose one interface carries no
`<mac>` was refused on the grounds that libvirt draws a MAC at every definition.
That grounds a refusal of a MAC match and nothing more. So such an interface is
selected by name, `match: {name: "e*"}`, which covers `enp1s0`, `ens3` and
`eth0`, and cannot pick the wrong device where there is one. Several interfaces
still need the MAC, and it has to be in the file: a pattern would give every
one of them the address.

**A MAC written in a plain XML is a MAC every guest from that XML shares.** An
operator pointed it out at once: the MAC has to be unique, so a plain XML with
one in it is an XML edited for every guest. What else such a file fixes depends
on the role. `vm_manager` rewrites `<name>` and generates `<uuid>` when there is
none, so in a cluster a plain XML with no `<uuid>` and no `<mac>` does serve
several guests, now that its interface is matched by name. `community.libvirt`
takes the XML as it is, so on a standalone machine the second guest defined from
it redefines the first one's domain. That case is refused at declaration, naming
the guest that already uses the file.

The answer for a site is a template, and SEAPATH has one:
`templates/vm/guest.xml.j2`, the file the reference VM inventory names. It takes
the name, the disk, the bridges and the MAC from each guest's entry, so the form
generates a unique MAC per guest and one file serves them all. The installed
collection did not carry it, because `galaxy.yml` lists `templates` in
`build_ignore`, which also means every inventory written after the upstream
example failed here at the task that renders the domain. The image restores
`templates/vm` into the collection, the way it restores the Cockpit archives,
and the page offers the template first among the XML files, chosen by default
when the folder holds none.

And the collision check was blind to this path. It read the MACs of `bridges`,
and a guest built from a brought XML has none: its MAC is in the inventory only
as the seed's `match`. It now reads both.

The same machine showed the older gap under it. `deploy_vms_standalone` renders
`vm_template` and reads nothing else, while the page had named every plain XML
`xml_path` since [D30](#d30): on a standalone machine that is a guest failing at
the first task that looks the template up. The page now writes every XML as
`vm_template` there, and `xml_path` joined the variables refused on a guest the
standalone role creates.

### One image for a site, and where the address is read

The form used to upload a disk image and an XML for every guest, stored as
`files/<guest>.qcow2`. With a seed carrying what makes each guest different,
that is twenty gigabytes transferred per guest to store the same bytes under
another name. So each of the two files is either uploaded or picked from what
this node already holds, the artefacts for the image and the versioned folder
for the XML, and the declaration names the held path. No endpoint was added:
`GET /inventory/folder` already lists both stores, and a declaration already
takes any path.

The choice stays selected when the form reopens, because the next guest of a
site is made from the same two files. The identity fields are emptied as
before, the address, the MAC and the hostname with the name, since those are
the values no two guests may share.

The guest table gains an address column, read off the entry. It says whether the
entry carries a seed, because the same address means two things: with a seed it
is what the guest will be given at creation, without one it is what somebody
built the image with. What the guest answers on right now is out of this page's
reach, since a guest publishes no exporter, and the column makes no claim about
it.

### The trust into the guest, through the same seed

[D41](#d41) left the trust into a guest to the operator: the Real time page
shows this node's key, and pasting it into the guest is theirs to do. The
reason was the rule, since appending to a file inside a VM is this service
configuring a machine outside Ansible. The seed changes the means and leaves the
rule standing. The key line goes into the guest's entry, `cloud_init.users`, as
an inventory variable; `cloud_init_seed` builds it into the seed; cloud-init
installs it on the guest's first boot. Nothing here reaches the guest, and a
control machine running the same playbook from an exported inventory installs
the same key. So the form offers it, checked by default wherever the network
section is filled in, since a guest this node gives an address to is a guest it
will want to reach.

Two variables are written, and the second one was the surprise. `users` carries
the key, and `ansible_user` on the entry names the account. Without it a run
into the guest connects as whoever runs Ansible, which in this container is an
account no guest has: the renderer writes `ansible_user` on every machine, and
nothing ever wrote it on a guest. The reference VM inventory sets it on its
`VMs` group for exactly this reason.

**The site key goes in too, where one is uploaded.** The first version
installed this node's key alone, and a real cluster showed why that is half the
answer: the measurement reached the guest with the site key, which a run offers
beside this node's own. A key that works only from the node that declared the
guest is a guest measurable from that node only, and a measurement launched from
another node a week later, or the exported inventory run from the site's control
machine, holds the site key and nothing else. So the seed carries both: this
node's key, which works whether or not a site key was ever uploaded, and the
site key's public half, commented `seapath-site-key`, which works from anywhere
the site already trusts.

Nothing about the image is assumed, and that is the point of the seed. A FAI
build can bake a site key into the `ansible` account, and an image meant for
several sites cannot, since it would carry one site's key to all of them. The
generic image is what cloud-init exists for: what makes a guest belong to this
site, its address, its name and the keys that reach it, comes from the entry at
first boot. So the site key is installed by the seed whether the qcow2 carries it
or not, and a guest from an image built with it simply holds the line twice.

This extends to guests a trust the site already grants its machines, and says so
rather than hiding it: the site key is root on every machine that holds its
public half through the `ansible` account's sudo rule, and a guest from a SEAPATH
image carries the same rule. The key itself does not move: the public half is
read from the `.pub` this service stored when the site key was uploaded, and the
private half stays where [site_key.py](../app/trust/site_key.py) put it.

The `users` entry is kept as narrow as the job. It leaves out `default`, so
cloud-init creates no distribution default user, which on Debian is a `debian`
account with passwordless sudo. It leaves out `sudo`, because a SEAPATH VM image
creates `ansible` with the rights its FAI class grants, `/bin/sh` and `rsync`,
and writing `ALL=(ALL) NOPASSWD:ALL` here would widen them behind the image's
back. A guest built from another image, whose account has no sudo, fails at
`become` with a message that names it, and the form's help says the account and
its rights are the image's.

The key is public, so committing it is fine: the inventory already holds
nothing more sensitive than addresses. What it authorises is the private half,
which never leaves `/etc/seapath/webui`. It carries the comment
`seapath-webui@<node>`, the one `/trust/public-key` hands over, and deliberately
never the `seapath-webui:` prefix revocation matches on: revocation removes
lines from the one file this service writes, and a line inside a guest is out of
its reach. Removing it is recreating the guest without it, or an edit inside the
guest.

What stays manual is the guest's host key. A guest recreated from its image
generates a new one, and accepting it is the same act as for a machine, under
Reaching the other machines. Pre-seeding host keys through cloud-init would
remove that step, and would put a private host key into a git repository, which
is the trade this service does not make.

### What the guest's entry may hold that this service does not write

`cloud_init` carries whatever cloud-config keys a site puts in it, and the form
writes two of them. The rest, `users`, `packages`, `runcmd`, `write_files`, a
`user_data_file` naming a complete document in the inventory folder, are
written on the Inventory page like any other variable, and this service reads
them back and writes them out untouched.

Two shapes are the exception. A `cloud_init` that is not a mapping, or a
`bridges` that is not a list of mappings, is kept in the model's `extra` rather
than read, the way `nics_affinity` is on a machine, and
`malformed_guest_network` says so as a warning on the Inventory page. A warning
rather than an error, because an error refuses the commit and the commit it
would refuse includes the edit that fixes the guest. The run that would fail on
it is refused where the consequence is, which is the `seed_buildable`
precondition of the two deployment entries.

<a id="d49"></a>
## D49 - Superseded in part by [D50](#d50): a guest that exists can forget how it was created, and a container cannot

What a guest forgets, what is refused and why a container never forgets still
hold. The button does not: [D50](#d50) moves the act to the end of the
deployment run and puts the deletion of the files on the row.

Both deployment roles read a guest's recipe inside one block, and that block
runs for a guest the hypervisor does not have, or for one whose entry carries
`force`. `deploy_vms_cluster` asks `cluster_vm status` first,
`deploy_vms_standalone` asks `list_vms`, and every task that reads `vm_disk`,
`vm_template`, `xml_path`, `additional_disk`, `disk_extract` or `cloud_init`
sits behind that answer. The deployment happens once, so for the life of the
guest those lines describe how it was made and are read by nobody. What a
running guest is made of afterwards is elsewhere: in a cluster the libvirt
domain is RBD metadata under `xml` and `_base_xml`, which Enable and Reconfigure
read ([D31](#d31)), and on a standalone machine it is the domain libvirt holds.

So the VMs page offers **Forget** on a guest that exists and whose own entry
carries any of the six. It is one commit, `vms: forget how <name> was created`,
through the same splice and fidelity check as every other write, and no run.

### Why it keeps the acceptance criterion

An inventory exported after the commit, run from a conventional control
machine, meets a guest the hypervisor already has and skips it, which is the
adopted guest of [D30](#d30) exactly. Nothing on a machine changes, before or
after, from here or from a checkout.

### What is refused, and why each refusal is the safe reading

- **A guest nothing reports.** The next run creates it and reads these lines to
  do so. Nothing reporting includes an exporter that did not answer, and the
  refusal is then a guest that keeps its recipe one more page load, which costs
  nothing.
- **A guest carrying `force`.** Every run destroys it and creates it again from
  these files. Taking `force` out is an edit of its own, made first.
- **A variable the `VMs` group carries.** It serves the other guests too, and
  only what the entry holds itself is removed.

### What stays

- **The files.** One seeded image and one `.j2` template serve every guest of a
  site ([D48](#d48)), so the image a forgotten guest was created from is very
  likely the image the next one is created from. Deleting an artefact is the
  Inventory page's act, one file at a time.
- **The recipe itself**, in the commit that declared the guest. Recreating a lost
  guest is reverting the forget commit, or declaring it again with the form.
- **`ansible_host`, `ansible_user`, `ansible_ssh_common_args` and `bridges`.**
  The first three are how every later run reaches inside the guest. `bridges` is
  read only at creation too, and stays because it carries the guest's MAC, which
  the next declaration is checked against. A forgotten `cloud_init` takes the
  MAC its `match` repeated with it, which matters only for a guest built from a
  plain XML and no `bridges`.

### Why a button and not a commit after the run

The commit could follow a successful deployment run on its own. Two things
argue against it. A commit nobody asked for, written after a run, is a line in
the audit trail no operator can account for. And the run is the whole `VMs`
group, so a run that fails halfway leaves some guests created and others not,
and the per guest answer is the one this page already reads.

### A container is the opposite case

`upload_extra_files` copies a quadlet on every convergence. It is what puts the
unit on a machine reinstalled, or on a node that joins the cluster, and
Pacemaker's systemd agent needs it on every node the resource may run on. The
entry is read for the whole life of the container, so the Containers page
offers nothing of the kind. See [D33](#d33).

<a id="d50"></a>
## D50 - Settled: the deployment run forgets how it created a guest, and the row deletes the files it came from

[D49](#d49) offered **Forget** as a button and said why the commit should not
follow the run on its own. In use the button was one more act for every guest
added, always taken, in the same order, right after the run, and the operator
who wanted the image gone after it still had to find it on the Inventory page.
Both of D49's objections have an answer that needs no button.

**The audit trail.** The commit is authored by the operator who launched the
deployment run, and its body names the run. The line in the history is
accounted for by an act that operator took, and the run record says what the
act was.

**A run that fails halfway.** The forgetting is judged guest by guest on the
reading the page already makes, whatever state the run ended in: a guest
Pacemaker, libvirt or Ceph reports has been created, and one nothing reports
keeps its recipe for the next run. The exporters answer from their last scrape,
so the reading is taken again over about a minute until every candidate is
reported, and a guest still missing after that keeps its lines, which is the
failure that costs nothing.

### What happens when a deployment run ends

`RunService` calls its listeners once a run has ended, after the final state is
saved and the lock released. For a `deploy_vms_cluster` or
`deploy_vms_standalone` run that was not a preview, `VmService.forget_created`
takes the variables of D49 out of the entry of every guest that playbook
creates, carries none of `force`, and is now reported. One commit for all of
them, `vms: forget how <names> was created` (or `were`), with a
`Source-File: <guest> <artefacts|inventory> <path>` trailer for each file the
lines named that this node holds. A file SEAPATH's collection ships is never
one.

A guest declared before this and never forgotten is forgotten by the next
deployment run of its playbook, the same way.

The record of the run carries `followups`, saved true with its final state and
set false once the listeners are done. The window that watched the run reads
the page again when the run ends, as [D43](#d43) has it, and once more when
`followups` goes false, so the row shows the offer to delete the files without
the operator reading it again by hand. A service restarted in between clears the
flag at start, and the window stops waiting after two minutes.

### Deleting the files

The row of a forgotten guest offers to delete the files when one its
forgetting commit names is still held here and no entry of the inventory names
it. The newest forgetting commit of a guest is the one read, so a guest
declared again under the same name answers for its latest creation. The image
is deleted from the artefacts and an XML from the versioned folder as its own
commit. What is offered is read again when the button is pressed, since a guest
declared from the same image in between makes the image a file somebody names.

The offer is a struck out sheet of paper beside the guest's name, naming the
paths on hover, rather than a button in the Creation column. The recipe that
column holds is gone by the time the offer stands, so the two never share a
row, and a column held open for one button on one row costs width on every
other row of a table that already fills its card on a laptop.

The history is the only record of which files a guest came from, and that is
deliberate: this service keeps no database ([D1](#d1)), and a commit body is
already where a reader of the inventory looks.

### Why it still keeps the acceptance criterion

Nothing about a machine changes. The commit removes lines a conventional
control machine would skip for the same reason, and a deleted image is one no
entry names, so an export of the inventory runs identically from a checkout.

<a id="d51"></a>
## D51 - Settled: the console opens on every machine and guest a run reaches

[D19](#d19) served a shell on this node and argued it opened no access the
service did not already have. The same argument holds, unchanged, for every
other place a run connects to: an administrator who can launch
`seapath_setup_main.yaml` already executes arbitrary tasks as `ansible`, with
its `sudo`, on each machine of the inventory and in each guest a playbook
reaches. Sending that administrator to a terminal and an `ssh` of their own, to
type a command on the machine beside the one on screen, bought nothing and
cost the minutes D19 was written to save.

What was checked first, on the demo cluster, with the exact command line the
console builds: a terminal is allocated on a peer reached with the site key,
and in a guest reached with this node's key through its seed. The site key the
ISO installs carries no option, so `restrict` never removes `pty` there, and the
line a seed installs carries none either. The "PTY allocation request failed"
that D19 met on the self relation does not come back.

### The rules that keep it the connection a run makes

- **A name, never an address.** The browser sends `?host=<name>` and the node
  resolves it to the entry's `ansible_host`. Accepting an address would turn
  the console into an ssh relay, carrying the site key, to anything the
  administration network routes. A name reaches exactly what the inventory
  declares.
- **Only an entry with an `ansible_host`.** A run would ask the resolver for an
  entry without one, and a console doing the same would land wherever DNS
  points today, checked against a key recorded for an address. A templated
  address is skipped for the same reason: Ansible resolves it, and nothing
  here does.
- **The keys a run offers, in its order.** This node's key, then the site key
  when one is installed. This machine keeps its self relation alone, the one
  that carries `pty` and names the loopback.
- **Strict host keys, learnt nowhere.** The console reads the `known_hosts` the
  runs use and never adds to it. A target with no recorded key is listed with
  the reason and refused before any ssh starts, and the refusal points at the
  Host keys panel of the Deployment page. A guest declared to accept its key
  on first use gets one at the first run that reaches it; the startup rewrites
  that file from the accepted keys, so a key only ssh learnt is gone after a
  restart until a run learns it again.
- **The same role, the same cap.** `console_min_role` governs every target,
  and the session limit counts consoles across all of them, since what it
  protects is this node as much as the sshd at the other end.

### What the page offers

The node page lists the targets beside **Open a console**, this machine first,
with the ones whose host key nobody accepted shown and disabled. The VMs page
puts a **Console** button in the address cell of each guest the node could open
one on. The journal line names the target by its inventory name and its
address, which is still the whole audit trail a shell has.

### Why it keeps the acceptance criterion

The service writes nothing new: no key, no `known_hosts` line, no inventory
change. What an operator types on a peer or in a guest is theirs, invisible to
the inventory and undone by the next run that touches it, which is what the
panel already says on every open.

<a id="d52"></a>
## D52 - Settled: a guest's serial console is `vm-mgr console`, at the end of the console's connection

A guest that crashed, hangs at boot or lost its network does not answer on its
address, and [D51](#d51) cannot reach it. [D5](#d5---open-vm-console) held the
serial console back until it could be done without a proxy into libvirt. It can:
`vm_manager` already has `vm-mgr console <guest>`, which asks Pacemaker where a
cluster guest runs and attaches with
`virsh -c qemu+ssh://libvirtadmin@<node>/system console`, or attaches to the
local libvirt on a standalone machine.

### The chain, and why it adds nothing

```
browser -> ssh ansible@<machine> -> sudo -n /bin/sh -c 'exec vm-mgr console <guest>'
        -> qemu+ssh libvirtadmin@<hypervisor> -> the guest's serial port
```

- The first hop is the connection D19 and D51 already make, with the same keys
  and the same strict host keys.
- `sudo /bin/sh -c` is the rule the ISO grants and the one every run's become
  uses. The `ansible` account is outside the `libvirt` group, and polkit asks
  for root's password, so this is the shortest honest path.
- The hop to the hypervisor is `vm_manager`'s own, as root, with the key
  `add_libvirtadmin_user` generated and copied into `libvirtadmin`'s
  `authorized_keys` on every hypervisor of the cluster. This service holds no
  key for `libvirtadmin`, and giving it one would mean writing trust on the
  hosts, which [D1](#d1---settled-the-ui-edits-the-inventory-it-does-not-configure-machines)
  rules out.

Which hypervisor runs the guest is Pacemaker's answer, read by `vm_manager`, the
tool that owns the question.

### The rules

- **The browser names a guest, and the node writes the command.** The name must
  be a guest of the inventory, and it is quoted for both shells it crosses.
  `exec` leaves no shell on the machine once `virsh` exits.
- **Where it runs.** A cluster guest is served from a hypervisor of the cluster
  (`hypervisors` and `cluster_machines`), this machine first, otherwise the first
  one whose host key is accepted. A standalone guest is served from the machine
  whose libvirt exporter reports its domain. When nothing reports it, the only
  standalone hypervisor, or this machine when there are several: a machine
  picked at random could hold a different guest of the same name.
- **`admin`, like a shell.** The chain passes through root on the machine it
  runs on, so the rule of D19 applies unchanged. D5 recommended `operator`.
  This keeps `admin`, because a fixed command only makes the shell on the
  machine hard to reach, a weaker property than a role that already commands
  root. `console_min_role` still moves the bar.
- **Leaving it.** `Ctrl+]` detaches `virsh`, and the panel has a Detach button
  sending that byte, since the chord is awkward on a French keyboard. Closing
  the panel ends the ssh, which ends `virsh` with it.

### Limits

Libvirt allows one console session per domain, and `vm-mgr console` does not
expose `--force`, so a second operator is refused with libvirt's message in the
terminal. A guest Pacemaker stopped has no console to attach to, and `vm-mgr`
says it runs nowhere. A guest whose XML declares no serial console, or whose
kernel does not write to it, shows an empty terminal. The idle timeout counts
keystrokes, so watching a boot scroll by without typing is closed after it.

And a console is a login prompt, so it needs an account with a password. A
SEAPATH VM image leaves root locked and is reached by key over the network,
which is the right default and is also exactly nothing when the network is what
failed. So the add form asks, as a box under the network section: a root
password, hashed into the `$6$` string `/etc/shadow` holds and put in the
guest's seed as a `users` member with `lock_passwd: false`.

**The hash reaches no entry of the inventory.** This is the one thing the form
collects that does not become a variable, and the exception is worth stating.
Everything else it asks for is desired state, and belongs in a file that is
committed, replicated to every machine it declares, and kept in the history for
good. A password hash gains nothing from any of those three and loses by all of
them: an attacker who has it gets to try offline and without a rate limit, and
taking it out afterwards changes nothing, because git keeps what it was given.

So it travels with the run instead, as `root_passwords` of `POST /runs`, and
the run splices it into the copy of the inventory it already stages for itself
(`app.runs.seed`). The play reads the seed, and the copy is wiped when the run
ends, whatever the run's state. The repository is never written: no commit, and
nothing left in the working tree either.

The work factor is 656000 rounds rather than the format's 5000, and the password
itself is held nowhere at any point. Which password root gets is the operator's
call, on their own guest, so there is no length rule: the refusals are a box
checked over an empty field, and a character the file could not carry. It opens
no SSH login, since the seed leaves `ssh_pwauth` as the image set it. Unchecked,
which is the default, nothing is written and the guest's root account stays as
its image built it.

Verified on the demo cluster on 2026-09-15 before the page offered it: the
command above, run through node2, answered "Connected to domain 'debian13c1'",
a guest running on node3.


<a id="d53"></a>
## D53 - Settled: the backup tool is ported as its four scripts, and its menu is left on the machine

`seapath-ansible` ships a `backup_restore` role, installed on every machine the
Debian and Oracle Linux prerequisites playbooks configure. It lays down four
programs in `/usr/local/bin` and a whiptail menu over them:

- `backup_full.sh` exports every guest's RBD images as qcow2 and rsyncs the
  result to a backup server, after purging the snapshots each image carries and
  taking the base snapshot the increments will be made against;
- `backup_inc.sh` exports RBD diffs against the latest snapshot, into the same
  directory;
- `restore_vm.sh` brings one guest back from a chosen date, through
  `vm-mgr create --force`;
- `backup_du.py` estimates what a full backup would weigh, from `rbd du`;
- `backup-restore.sh` is the menu, and it reads and writes
  `/etc/backup-restore.conf`.

### What was ported, and what was not

**Only the four programs.** The menu's whole job is to hold the seven values
and to ask for a confirmation, and this service can do neither of those the way
the menu does. The conf file is a file on a host, and writing on a host is the
thing [D1](#d1) forbids: the answer is a variable in the inventory and a
playbook, and nothing about a backup earns an exception.

The port stands on the fact that made it cheap: **the four programs take every
value as an argument.** `backup_full.sh` is given the staging directory, the
remote shell, `<server>:<directory>` and the two filters, and reads no
configuration of its own. So the interface is already there, and the run
carries the whole of what was asked for on one command line, which is what a
run record is for.

The seven values therefore live in the inventory, on `cluster_machines`, under
the conf file's own keys behind the role's own name: `backup_restore_local_dir`,
`backup_restore_remote_serv`, `backup_restore_remote_dir`, `backup_restore_local_tmp_dir`,
`backup_restore_remote_shell`, `backup_restore_include_vm`, `backup_restore_exclude_vm`.

### The conf file is read here and written by the role

The first cut of this left `/etc/backup-restore.conf` alone in both directions,
and that was wrong in a way worth recording, because the rule that produced it
is a good rule. A site that has been taking backups has those seven values in
that file and nowhere else, decided years ago at a terminal. A page that
ignored it asked an operator to retype all seven, which is how a `local_dir`
loses its trailing slash, and it left two descriptions of one site's backups
disagreeing with nothing saying so. One source of truth is the whole point of
this service, and that arrangement had two.

Both halves are now where they belong, and neither of them is this service
writing to a host.

**Reading it is a reading of what the machine is**, which is the read only
adapter's job and costs no new mount: `/etc` is already there read only, as
`/run/host/etc`, and the parser takes the seven keys out of the `key=value`
lines. It is parsed rather than sourced, because sourcing a file from a host is
running whatever is in it. The form starts from those values wherever the
inventory is silent, the way the inventory form starts from the hardware this
machine reports, and a single button fills the whole form from them. Where the
file and the inventory disagree, the page names both values and says which one
does what: the file is what the menu on that machine uses, the inventory is
what a run here passes on the command line.

**Writing it is the role's.** `backup_restore` now renders the file from the
same seven variables, on every machine it plays, at every convergence. That is
the answer D1 always prescribed, and it is strictly better than what this
service could have done by opening the file itself: a value committed here
reaches every member of the cluster, including the machines nobody is looking
at, and the whiptail menu on each of them then reads what the inventory says.

The role keeps its old behaviour where the inventory says nothing about
backups, which is every site that has not adopted these variables: the file is
created empty and filled from the menu, exactly as before. Setting any one of
the seven is what hands the file over to the inventory, and the role's README
says so.

### Three readings, and why each one is where it is

**Where the backups go** comes out of the inventory, resolved the way Ansible
resolves it, per member rather than off the group's own mapping: a value
written on one machine is the value that machine receives, and a page that read
the group would show a backup nobody is going to take. A value written in two
places is reported rather than picked between.

**What a full backup would weigh** is `rbd du`, asked of Ceph here, over the
client [D31](#d31) established for a guest's metadata. `backup_du.py` runs the
same command on a machine and parses its human readable table; this asks for
JSON and sums the same numbers, with the two filters applied to the guest name
exactly as the scripts apply them, and an additional disk counted with the
guest it belongs to. It reaches no machine and costs no run.

It is behind a button, and that correction is worth recording too. `rbd du`
adds up the objects of every image in the pool, so unlike every other call this
service makes to Ceph it is minutes of work rather than a question to a
monitor. Drawn on every visit it took the ten second budget the metadata reads
share and reported a timeout, on the first real cluster it met. The upstream
menu prints "Estimating backup volume, please wait" ahead of the same command,
which was the clue in plain sight. It now has an endpoint of its own, a budget
of its own, and a button that says what it costs.

**What `rbd du` actually answers** is the second correction, and it was a wrong
number rather than a slow one. The command emits a row per snapshot and a row
for the image, and every row is a delta: Ceph walks each snapshot from the one
before it, so the image's row holds what was written since the latest snapshot
and nothing older. The first version read that row and dropped the snapshots,
on the reasoning that a backup exports the image and not its snapshots. The
reasoning is true and the arithmetic does not follow from it: taking a snapshot
moves no data, so the blocks a snapshot holds are the blocks the image still
reads, and `backup_full.sh` exports them. On a pool whose guests had been
snapshotted by the previous night's backup, three guests reading some twenty
four gigabytes were put on the page as three hundred and twenty megabytes, and
every guest untouched since its snapshot as `0 B`.

An image is therefore worth its rows added up, bounded by what it provisions.
The sum is never short of what an export writes, because every block the image
reads is allocated in exactly one row, the row of the snapshot it was last
written before. It can be long, because a block rewritten since a snapshot is
counted in both rows and a block discarded since one is counted in a row the
image no longer reads, which is what the provisioned size bounds. The page
calls it what it is, a ceiling.

The exact figure is a `rbd diff --whole-object` per image, one walk of the head
each, and that was weighed and not taken. It is more work than the bound in
every dimension that matters here: a command per image instead of one for the
pool, a second entry in the list of commands this service may run, a partial
answer to define when one image of thirty fails, and the per snapshot rows lost
just as an incremental estimate would want them. The bound costs nothing on top
of a `du` already being paid for and errs high, which is the side the operator
sizing a destination wants. If a site ever needs the exact size, it goes behind
the same button and refines the images that carry snapshots.

**Where `rbd du` runs, and on what** is the third correction, and it was a slow
number again. It was first asked of Ceph from this container, over the client
[D31](#d31) established for a guest's metadata, for the whole pool. The
SEAPATH Ceph setup turns exclusive-lock off (`rbd_default_features` is
`layering, deep-flatten`), so no image carries the fast-diff map that lets
`rbd du` answer from metadata, and it walks every object instead. That walk is
client side work: on the first cluster measured, thirty CPU seconds spread
over several threads, ten seconds at the member's shell. This container holds
half a CPU by design, and the same command took a minute from here.

So it runs on the member the backups run on, over the SSH connection the
staging reading already makes, and only on the images a backup would export.
`rbd ls` names the images at once; the two filters are applied to the guest
each image belongs to; and `rbd du` is asked of each selected image in turn,
in one command. An image that belongs to no guest, and a guest the filters
leave out, is never walked. The first image Ceph cannot measure fails the
whole reading, because an estimate missing a guest is a ceiling that is not
one. The walk still costs what it costs, on the member's housekeeping CPUs,
which is the same cost as the upstream menu's estimate at that member's
shell.

**What the backup server holds** is read from a cluster member, because the
SSH trust that reaches that server is root's own key there, the one `rsync`
pushes with, and this container has no route to it. Two hops: this node's own
key to the `ansible` account of a member, exactly as a run and a console
connect, and `sudo` there to the server. [D54](#d54) is that reading, and why
it stopped being a run.

### The confirmation, and why the plays answer a prompt

Each of the three acting scripts pauses on a bare `read -r` before it deletes
something: the staging directory a full backup empties, the temporary directory
a restore empties. That is the menu's last question at a terminal.

A task's standard input is `/dev/null`, so the read would return at once and
the script would carry on **having asked nobody**. The prompt would be answered
by accident, which is the worst of the three possibilities: it looks like a
guard and does the work of none. The generated plays answer it with `stdin` on
purpose, and the question moves to the window on the page, where the ceremony
of this service already sits. What that window says is what the script is about
to do: a full backup purges the snapshots of every image it exports, which
retires the increments of the previous backup, and a restore replaces a running
guest with what a directory on another machine holds.

### The refusals that stand in for a check the scripts do not have

`backup_full.sh` empties its staging directory with `rm -rf "${local_dir}"*`,
and it checks nothing about that value. Without the trailing slash the glob
reaches every sibling whose name starts the same way; with a short value it
reaches most of the filesystem. The slash carries meaning beyond style: the
script builds a path by gluing the date onto the value, so a value without it
is wrong twice.

So the two staging directories and the remote directory are refused unless they
are absolute, of at least two segments, made of letters, digits, dots, dashes
and underscores, and ending with a slash. `remote_shell` is refused unless it
is `ssh` and ssh options, because the scripts expand it unquoted and hand it to
`rsync -e`. The two filters are refused unless they compile. Every refusal
carries the sentence that says which rule it is and why it exists, because
these are values a site writes once and reads five years later.

A restore is checked against the listing as well: the guest, the full backup
and the date all have to be in what the server last held. `restore_vm.sh`
recreates the guest from the libvirt XML of the date it is given, so a date
with no XML there produces a guest built from a file that is not on the
machine, minutes after the confirmation destroyed the running one.

### What it costs

**A backup holds the cluster's run lock for as long as it takes**, which for a
dozen guests is an hour of `qemu-img convert` and rsync. The one run at a time
rule covers it unchanged. A backup reads every image of the pool and pushes the
result off the cluster, which is exactly the kind of act that should stay clear
of a convergence, and an operator who needs the cluster back has Cancel on the
run.

**The cluster is required**, because the tool exports RBD images and
`backup_full.sh` opens with `rbd list`. A standalone machine is told so, rather
than offered a button that fails.

**The trust to the backup server is the site's**, provisioned once on each
member, outside this service entirely. Nothing here installs it, and a member
that has not got it fails the run on its first task with ssh's own message.

### Why it keeps the acceptance criterion

Nothing here writes to a machine. The settings are a commit; the four acts are
runs of scripts the role installed, over the SSH path a convergence uses, with
the same lock and the same history. Exporting this inventory and running the
same playbooks from a conventional Ansible control machine produces the same
machines: the seven variables are read by nothing upstream today, so they
change no convergence, and the backups themselves were never part of one.

<a id="d54"></a>
## D54 - Settled: browsing the backups is a read, and a read reaches the thing it reads

The first version asked the backup server through an Ansible run: a generated
play, one task running `ssh` on a cluster member, and a second task bringing
the listing back into the run's results directory. The reasoning was that
anything reaching another machine goes through `ansible-runner`.

That reasoning was wrong, and the first operator to press the button found out
in the worst way. The rule is [D1](#d1)'s: this service never **configures** a
machine. Reads have always gone straight at the thing being read, and they were
each argued for separately: the exporters over HTTP ([D13](#d13), [D26](#d26),
[D27](#d27), [D29](#d29)), Ceph over `rbd` ([D31](#d31)), and a machine's own
shell over `ssh` ([D51](#d51)), which even runs `sudo -n vm-mgr console` on it
([D52](#d52)). Listing a directory is a read. Sending it through a run bought
an audit record of having looked, and paid for it with the cluster's run lock
held while an operator browsed, an answer that could not appear until the run
had ended, and a run record per glance.

### What it cost in practice

Worse than the shape. The `ssh` from the member to the backup server was
written with no options at all, while the console's own invocation, twenty
lines away in this codebase, carries `BatchMode=yes` and `ConnectTimeout` and a
docstring saying exactly why: "without it a refused key ends in a password
prompt". A prompt on a connection with no terminal behind it waits for good. So
the first real use of the feature was a page saying `TASK Ask the backup server
what it holds` and never moving, with the cluster's run lock held by a
directory listing.

### What it is now

`app/hosts/remote.py`: one `ssh`, one command, its output, and nothing else.
The read only half of what `app/console/adapter.py` already does, with the same
option set minus the pseudo terminal, the same key, the same `known_hosts` and
the same `ansible` account, so what it can reach is exactly what a run can
reach and no more. The command is built here and never by a caller, and every
value inside it has been checked before it gets there.

The second hop gets `BatchMode=yes` and `ConnectTimeout=10` added to whatever
`remote_shell` the site wrote, so its port and its options still apply. They
are added for this reading alone: the backups themselves are pushed by the
upstream scripts with the shell the site configured, untouched.

It is behind a button, like the estimate and for the same reason: two hops and
a directory listing is a wait, so `GET /backup` answers off the disk and the
operator asks for the rest. A server that cannot be reached is reported with
what `ssh` said, because a host key that was never accepted, an account that
refuses the key and a directory that is not there are three different repairs,
and none of them is this service's to make: the trust to the backup server is
installed once per member, by the site.

### What it does not change

Nothing about the three acts. A backup and a restore write, they take the lock,
they are runs of the upstream scripts, and they are recorded. The line this
moves is the one between reading and writing, which is where this service has
always drawn it.

<a id="d55"></a>
## D55 - Settled: the backups run on one named member, and every reading asks that one

[D53](#d53) sent the backup plays to `{{ groups['cluster_machines'][0] }}`, the
way `cluster_vm` is called on one member and answers for the cluster, and
[D54](#d54) read the backup server from this node first. Those were two
machines as soon as the page was served by any member but the first, and the
difference mattered: a listing that worked said nothing about the key a backup
would push with, from a different machine.

It matters more now that the page reads the machine itself. The staging
directory has to exist and have room on the machine that runs `backup_full.sh`,
and the key to the backup server has to work from there. A page that checked
this node while the run landed elsewhere would be reassuring about the wrong
machine.

So the member is chosen here, by name, and the play names it: the first
hypervisor of the cluster in name order, and the first member when the cluster
has no hypervisor. A hypervisor, because an observer is a small machine whose
job is a vote and has no disk to stage a dozen guests on. Name order, because
every node serves this page and each of them must give the same answer.
`groups['cluster_machines'][0]` is Ansible's own order, which depends on how
the file nests its groups, and this service cannot reproduce it faithfully.

The page says which machine it is. The trust and the room a backup needs are
that machine's, and an operator preparing them has to know where to look.

<a id="d56"></a>
## D56 - Settled: a local volume is declared in the inventory and partitioned by a role

Where the volume is declared is superseded by [D58](#d58): it is given to the
run that creates it, and the inventory keeps nothing. The role, what it
refuses and the reading of the disks below still hold.

A full backup writes a qcow2 of every selected guest into its staging directory
before it sends anything, and the SEAPATH ISO lays out a 50 GiB system
partition whatever the size of the disk: a root file system of a few tens of
gigabytes, with most of a 1 TB disk left unallocated beside it. Every site that
took backups therefore partitioned, formatted and mounted something by hand,
on each machine, and nothing in the inventory said so.

Partitioning a disk is configuring a machine, so [D1](#d1) decides the shape
before anything else does: a variable in the inventory and a playbook. The
variable is `configure_local_storage_volumes`, one list per machine, and the
role is `configure_local_storage`, written upstream as a role of its own
rather than as more variables of `backup_restore`. Where a machine's room comes
from is not a question about backups: a standalone machine wants the same thing
for its VM images, and the backup role only needs to know the directory.

### What the role does, and what it refuses

It adds a GPT partition after the last partition of the disk it is given,
either formatted directly or made a PV of a volume group (a new one, or an
existing one such as the ISO's `vg1`, which keeps its other PVs), and mounts
the result by UUID. The partition is recognised on later runs by its GPT name,
so a second run changes nothing.

It only ever adds. Nothing that exists is moved, resized or reformatted, and
the refusals come before the first write: a disk listed in `ceph_osd_disks`,
anything but a whole disk, a partition table other than GPT (`parted`
relabelling a disk is how it erases one), a gap between two partitions, a size
the free space cannot hold, a mount point that is not empty or holds another
file system. Those are checked on the machine, against the disk as it is when
the run starts, which is the only place they can be checked for certain.

### What this service does around it

**Reading the disks is a read**, over the one SSH connection [D54](#d54) gave
the backup listing, as root because `parted` and `vgs` need it: `lsblk` for the
tree that says which disk holds the running system, `parted -m print free` for
the free space after the last partition, `vgs` for the groups a partition can
join, and the by-path links for the stable names the inventory uses. The page
offers only the disks the role would accept and says why for the others, so a
refusal is a sentence on the page rather than a failed run.

**Declaring a volume is a commit** on the machine and never on a group. A disk
path means one machine: written on a group, it would partition whatever
answers to that name on every member.

**Creating it is a run** of `seapath_setup_local_storage`, narrowed to that
machine, through the ordinary path, with the lock, the record and a
confirmation that names the disk and says when it is the one the system runs
from.

The Backup page chains the three: its staging card offers a volume of their own
to directories sitting on the root file system, and once one is mounted it
offers to move the staging directories under it, which is the ordinary
settings commit followed by a run of `seapath_setup_backup_restore`. A volume
that is declared but not mounted is not offered, because the directories would
be created on the file system below it and the role would then refuse to mount
over a directory that is not empty.

<a id="d57"></a>
## D57 - Settled: the members' backup keys reach the backup server with a password typed once

Supersedes the last paragraph of [D53](#d53)'s "What it costs", which said the
trust to the backup server is the site's, provisioned once on each member,
outside this service entirely.

That paragraph was a correct reading of [D1](#d1) and a poor experience. The
backups are pushed by root on a cluster member, over SSH, with no password, so
each member needs a key the server accepts and the server's host key in root's
`known_hosts`. Leaving it to the site meant an operator at three terminals
running `ssh-keygen`, `ssh-copy-id` and a first `ssh` to accept a host key,
and a member that had missed one step failing its first backup on a prompt
nobody answered. The page could say what was wrong and could not help.

### Two halves, on the two sides of the line

**The members' half is the role's.** `backup_restore` gained two variables:
`backup_restore_ssh_key`, a path where it generates an ed25519 key dedicated to
the backups, once and never replaced, and `backup_restore_remote_host_keys`,
the server's host keys it adds to root's `known_hosts`. Committing them is a
settings commit like any other, with a `remote_shell` that gains `-i` and that
key, keeping every option the site gave it; applying them is a run of
`seapath_setup_backup_restore`. Nothing here writes to a cluster member.

A dedicated key rather than root's own default one, because the server trusts
exactly what it was given, and a key that only pushes backups is a key that can
be revoked on the server without touching anything else root can reach.

**The server's half is this service's, and it is the exception.** The server is
not a SEAPATH machine and not in the inventory, so no playbook reaches it, and
the only way a key gets into its `authorized_keys` without somebody at a
terminal is a connection that already has a password. So the page asks for the
password of the account the backups are pushed to, once, and does what
`ssh-copy-id` does, for the keys of every member at once:

- the public keys are read from the members over the connection [D54](#d54)
  gave the listing, and only ed25519 keys carrying the role's own comment are
  sent, so nothing a browser typed becomes a line on the server;
- the connection trusts the host keys the inventory holds and nothing else, so
  a server answering with another key is refused before the password is sent;
- password authentication only, attempted once, the password handed to `ssh`
  through `SSH_ASKPASS` in that one process's environment, never logged, never
  written to disk, never in an error;
- the keys are appended, after a newline when the file did not end with one,
  and a key already present is left alone. Nothing is removed and nothing else
  on that server is touched.

Every member is then asked to connect the way a backup connects, with
`BatchMode`, and the page shows which can.

### The host key, which is where the trust actually starts

`ssh-keyscan` from this container reads the server's host keys, and the page
shows their fingerprints with the command that prints them on the server. What
the operator confirms is what is committed, and it is the only thing both the
members and the installing connection will accept. A key read over the network
comes from whoever answered, and this is the step that turns it into trust,
exactly as the host keys of the cluster's own machines are accepted in Reaching
the other machines.

### Why it keeps the acceptance criterion

The two variables are read by the role and by nothing else, so exporting this
inventory and running the same playbooks from a conventional control machine
generates the same key and trusts the same host key. The server's
`authorized_keys` was never part of a convergence: a site that installed the
keys by hand ends in the same state, and the page reads it the same way.

<a id="d58"></a>
## D58 - Settled: a local volume is given to the run that creates it, and the inventory keeps nothing

[D56](#d56) declared each volume in the machine's
`configure_local_storage_volumes`, as desired state, then ran the playbook that
applies it. A partition is made once. Its entry was never applied again to any
effect, and what it did was describe the disk: true on the day it was written,
and free to drift from the machine afterwards. The first cluster it met showed
both ways it drifts. A `/data` mounted by hand from an unnamed partition made
the role refuse the page's own `/data` entry, the refusal failed the machine,
and every volume declared after it was left undone while the inventory
collected `/data2` and `/data3` beside it. On another machine, a `/data` built
by hand was already all the backups needed, and the inventory had no way to
say so short of a process reading the disks back into it, which would be a
second writer of the desired state.

So creating a volume is an act, the way a backup is ([D53](#d53)): a run of the
upstream `configure_local_storage` role, unchanged, on that machine alone,
with the one volume as a play variable. The play names the machine in `hosts`,
so a by-path disk name reaches no other machine. A play variable outranks what
the inventory says for the host, so an entry a site declared there, refused
or not, plays no part in that run. The run goes through the ordinary path: the
lock, the preconditions, and the record, which keeps the play, the volume in it
and the user who asked. That record is the trace of the act.

What still holds from D56 is the role and its refusals, the reading of the
disks, and the rule that nothing here writes a partition table.

The acceptance criterion of D1 is unaffected, and is simpler to meet: the
exported inventory declares no volume, so the same playbooks from a
conventional control machine change nothing on any disk. A site that wants
its volumes as desired state can still declare them, and the Deployment
page's run of `seapath_setup_local_storage` applies them as before.

**The entries already declared** are read against the disk, each with its
state: mounted, its partition created but not mounted, not created yet, or
refused by the role, which is when another file system is mounted where it
would mount or its disk does not exist. Each can be removed from the
inventory, as a commit; the role never removes a partition, a file system or a
mount, so the machine is left as it is.

**The staging directories** are offered every ext4, xfs or btrfs file system
mounted from a local disk of the member the backups run on, outside the
system's own trees, with its room, when it has more than the staging has
where it is. The device is checked: an RBD image a quadlet mapped under
`/mnt/rbd` lives in Ceph, on the pool the backups export, and is no room on
the machine. A `/data` made by hand is a place a staging directory can go without
anything being partitioned, and the page offers it first when no volume was
created for the purpose.

**The room a disk has** is still counted after its last partition only, which
is where the role adds one. A free stretch between two partitions is reported
with its size and not offered: using it is a judgement about the disk that
belongs to whoever laid it out, and the role declines to make it.

<a id="d59"></a>
## D59 - Superseded in part by [D60](#d60): a software update is the upstream playbook, sent from another machine, and checking is a simulation

An operator wants two answers about the software of the machines: what an
upgrade would bring, and the upgrade. Neither is desired state. An upgrade is
an act made once, like a backup ([D53](#d53)) or a new volume ([D58](#d58)),
and the inventory keeps nothing of it: the run record is its trace.

**The upgrade is `seapath_update_debian.yaml`, unchanged here.** It snapshots
the root volume, arms the GRUB boot counter, runs `apt-get dist-upgrade`,
reboots, and removes the snapshot once the machine is back; a machine that
fails to boot its new system is rolled back to the snapshot by the
initramfs. What was missing from it, and from the collection around it, was
fixed upstream rather than worked around here, because a conventional control
machine running the same playbook needs it as much:

- The play updated and rebooted every machine at once, and moved no guest
  first. It now takes one machine at a time (`serial: 1`), puts a cluster
  member in standby and waits for its guests to leave, sets Ceph's `noout`
  while it reboots, and puts it back online afterwards. A rolled back machine
  fails the run, so the next machine is not touched.
- The snapshot asked for 21 GiB, more than root itself, and the first run on
  a real cluster failed there: a local volume had taken the room in the
  volume group. It came after the standby and `noout`, so the failure left
  the member in standby with `noout` set. The snapshot is now taken first,
  sized to root when the volume group has the room and to what is free
  otherwise, since a snapshot never needs more than its origin. Less than
  2 GiB free, or a `root-snap` left by an earlier update, stops the run before
  anything changes, and every step before the reboot sits in a `block` whose
  `rescue` puts the machine back. The check reads the same volume group, so
  the page says before the run which machine the update would refuse.
- A new kernel was never booted until `update-grub` was run by hand, and the
  root was never unmounted cleanly: every boot started by recovering the ext4
  journal, and GRUB, which reads the file system without replaying it, once
  read the `grub.cfg` from before an upgrade. Both had one cause, found with
  a hook in `/usr/lib/systemd/system-shutdown` recording the end of a plain
  reboot. systemd took the hypervisor for a podman container: the
  `ha_cluster_exporter` quadlet of `deploy_prometheus_exporters` mounted the
  host's `/var/run` on its own, podman created the mount point of the
  container's `/run/.containerenv` in the host's `/run`, and
  `systemd-detect-virt -c` answered `podman` on the machine itself. In a
  container, the kernel's `zz-update-grub` hook exits without writing the
  menu, and `systemd-shutdown` skips every unmount. The role no longer mounts
  it, since the image's Pacemaker tools `nsenter` into PID 1 and never used
  it, and removes the empty file left behind.

An `update-grub` after the upgrade, and a freeze of the file system to write
the journal out, were added to the playbook while the cause was unknown, and
taken out once it was found: with the hook working and the root unmounted,
they only hid the next regression of the same kind. The page's "installed,
not booted" is what showed this one, and it keeps doing that job.

A collection from before that change is still what some images ship. The page
reads the installed playbook, and where no play carries `serial: 1` it sends
one machine per run.

**The machine driving the run is never in it.** Superseded by [D60](#d60),
which lets it update itself, alone. The playbook finishes its work
after the reboot, and the controller is this service: sent to its own machine
it would go down with the reboot and leave the member in standby, `noout` set,
the GRUB password lifted and a snapshot filling up under the root. The catalogue
entry carries `spares_controller`, and the run service refuses such a run from
any page, naming the other machines. Every machine runs this service, so this
one is updated from another member's page. A standalone machine has no other
member: it is updated from a control machine, and the page says so.

**Checking is a generated play, and it installs nothing.** No playbook upstream
answers the question, so it is the shape [D30](#d30) allows: ordinary modules
and commands given as `argv`, on the ordinary run path. It refreshes the
package lists, which is a cache, runs `apt-get --simulate dist-upgrade`, which
is what the upgrade runs and simulated, and reads the kernel booted beside the
kernels in `/boot`, since a kernel installed and not booted is a machine behind
with nothing pending. The controller writes what each machine answered into
the run's results directory, so nothing is left on the machine and the answer
is kept with the run that produced it. Reading `apt` over the SSH path of
[D54](#d54) instead was weighed and set aside: without the refresh the answer
is as old as the machine's last `apt-get update`, and the refresh is a write
that belongs in a run.

The page draws the last check and says when it was taken. A machine updated
after that check is marked as such rather than listed with the packages it has
already installed.

<a id="d60"></a>
## D60 - Superseded in part by [D77](#d77): a machine updates itself alone, and finishes its update at boot

[D59](#d59) kept the machine driving the run out of it, because the playbook
finished its work after the reboot and the controller was that machine. A
cluster member was then updated from another member's page, and a standalone
machine could not be updated from its own page at all.

**What followed the reboot moved onto the machine, upstream.** The snapshot
removed, the GRUB password put back, the member online, `noout` cleared: all of
it is done by `system_check`, the unit of `debian_grub_bootcount` that already
decides at every boot whether the system came up. The update leaves it one
empty file per thing to undo in `/boot/efi/seapath_update`, on the ESP rather
than the root, since a rollback puts the root back as it was before the
update. The snapshot and the password are handled on the first boot of the new
system; the standby and `noout` once boot counting is over, whether the new
system held or was rolled back. The tasks that followed the reboot in the
playbook became checks that the machine did it, for a machine updated from
another one.

Two shortcuts were weighed and set aside. A standby given the lifetime
`reboot`, which Pacemaker drops when the node leaves, needs nobody to undo
it, but it drops it as the node goes down: the member would take its guests
back as soon as it joined, on a system that boot counting may still reboot
and roll back. And dropping `noout`, since a reboot takes about seventy
seconds and Ceph marks an OSD out after ten minutes, holds only as long as
the new system boots on the first try.

**The machine driving the run is accepted alone.** The run ends with its
reboot, as the run of `seapath_setup_deploy_seapath_webui` ends with the
container it replaces, and the record says so rather than inviting a relaunch,
which would update and reboot the machine a second time. One at a time, in the
inventory's order, a machine after this one would never be reached, so a scope
holding it beside others is refused, naming the others to update first. The
page reads the installed playbook, and one that does not name
`/boot/efi/seapath_update` still finishes on the controller: with it, the
machine is refused as before.

**What the machine did is read by the check.** The check reads the boot
counter and what is left in `/boot/efi/seapath_update` beside the snapshot it
already read, and the page says what an earlier update left undone. After
updating this machine, the operator checks once the page is back.

<a id="d61"></a>
## D61 - Settled: an update reboots a machine only for a kernel, and checks the machines in the same run

Every package but the kernel takes effect when its service restarts, which the
upgrade does. `seapath_update_debian` rebooted every machine it updated all the
same, and a node whose upgrade brought no kernel went down and back for
nothing.

**The playbook decides before touching the machine, upstream.** It refreshes
the package lists and runs the same `apt-get --simulate dist-upgrade` as the
check, and reboots when the simulation installs a `linux-image-*` package, or
when a kernel newer than the one running is already installed and was never
booted. The decision is taken before anything changes, because it also decides
what is prepared: without a reboot the GRUB boot counter is not armed, the GRUB
password is not lifted and `noout` is not set. The upgrade then runs from the
lists the simulation read. Only a member that reboots goes to standby. One
that does not keeps its guests: a guest that cannot migrate live would be
stopped and started on another member, a far longer outage than the upgrade
causes by restarting services under it, Open vSwitch among them. Without a
reboot the playbook removes the snapshot itself, once the upgrade succeeded.

Pacemaker and Corosync are the exception. Debian stops `pacemaker` in the
`prerm` of a new one and restarts `corosync` in its `postinst`, which stops
`pacemaker` too, since it requires it. A member whose pacemaker stops hands its
guests to the others, and a guest that cannot migrate live is stopped: the
outage the standby was dropped to avoid, and in the middle of `dpkg`. When the
simulation installs either package, the playbook puts the cluster in
`maintenance-mode` for the upgrade, Pacemaker's own "detach and reattach"
upgrade. The option is cluster wide: the node attribute `maintenance` would
hold only this machine, but Pacemaker documents that it must not be restarted
under it. The maintenance ends once the machine is back in a quorate partition
and its guests were probed again, since ended earlier the others would take
them for stopped and start them a second time. For the same reason a failure
leaves it in place rather than end it with this machine out of the cluster.
An empty `maintenance` file on the ESP, beside `standby` and `noout`, lets
`system_check` end it at the next boot of a run that died, and the Updates page
says it first, since it holds every guest of the cluster. A maintenance an
operator set before the update is left as found.

The standby is written with `crm_attribute --type nodes --name standby`, which
asks the cluster how it names the machine. `crm node standby` with no node
takes the hostname, and on a machine Pacemaker names otherwise it changed
nothing, so the guests never left.

**An update from the Updates page is followed by the check, in the same run.**
A check launched by hand after each update left the table saying "updated since
this check" until someone did. The run is a generated play: the upstream
playbook imported unchanged, then the check's play. The check then covers the
machines the run was sent to, so the page draws each machine from the newest
run that read it, check or update. The catalogue entry is still what the
Deployment page launches, without the check.

**The machine driving the run is checked before its reboot, which the run
schedules.** Under [D60](#d60) its run ended with its reboot, without a final
status, and the page had to explain an interrupted run as the expected
outcome. A check launched once the run ended would be cut by the reboot. With
`defer_reboot`, the playbook stops short of the reboot and leaves
`update_debian_reboot`, its decision, as a fact; the check reads the machine,
and a last play schedules `systemctl reboot` fifteen seconds out with
`systemd-run` when that fact says so. The decision stays the playbook's. The run
ends with its status, and the machine finishes its update at boot as before.

That reading is taken before the reboot, with the update's snapshot, standby
and armed counter still in place, and it says so: the page shows the kernel the
machine reboots into, and keeps the snapshot, the standby and the counter out
of the row. Once the machine is back, the page compares the kernel it now runs,
read off its own `/proc`, with the one the reading saw, and draws it on its new
kernel.

The page reads the installed playbook for `defer_reboot`, as it reads it for
`/boot/efi/seapath_update`. With an older playbook every machine reboots and the
run of this machine still ends with its reboot, before the check, and the page
says so.

<a id="d62"></a>
## D62 - Settled: a guest's graphic console is its VNC display, relayed at the end of the console's connection

A Windows guest writes nothing useful to a serial port, and [D52](#d52) leaves
it with an empty terminal. When its network fails, RDP fails with it, and what
is left is its screen. `guest.xml.j2` already gives a guest one: the
`graphic-console` entry of `vm_features` renders a VNC server listening on the
hypervisor's loopback, a virtio video card, and a USB tablet. The console
shows that screen in the browser, with noVNC.

### Where a screen is read

The element that matters is a `<graphics type="vnc">` in the domain XML: it
starts the VNC server. A `<video>` card alone has nothing to show outside the
guest, and a SPICE `<graphics>` is a protocol noVNC does not speak, so a guest
that has one gets a VNC `<graphics>` beside it, which libvirt allows. For a
guest rendered by SEAPATH's template, `graphic-console` in `vm_features` is
what writes one.

The inventory cannot say which guests have one. Once a guest exists its entry
forgets the XML it was created from ([D50](#d50)), and most guests were never
created from here at all: they were defined by hand, from an XML of their own.
The definition that holds is the one `vm_manager` keeps in the `xml` metadata
of the guest's system image, which Pacemaker's agent gives libvirt at every
start. So the VMs page asks Ceph for it, one `rbd image-meta list` per cluster
guest on a request of its own, `GET /vms/displays`. A standalone guest's
definition is in its machine's libvirt, and the same request reads it there
with `virsh dumpxml`, over the path [D66](#d66) reads a domain with: one ssh
per machine the libvirt exporter reports guests on, asking for all of them at
once, and the running definition rather than the inactive one, since that is
what the console would open. The button is offered on a guest whose definition
has a VNC display, and on no other. A definition Ceph or the machine did not
hand over offers nothing either: the button used to be shown on the benefit of
the doubt, and the refusal it then led to was a worse answer than its absence.

What is running decides whether the console opens. A domain only takes a new
definition when it restarts, and the libvirt exporter does not say what it
runs with. The console therefore asks the hypervisor, `virsh domdisplay --type
vnc`, when it opens, and a domain with no display is refused with that reason.
The display belongs on the guest from its creation: the day it is needed is the
day its guest cannot be restarted to take it.

### The chain

```
browser (noVNC) -> websocket -> ssh ansible@<hypervisor running the guest>
    -> sudo -n /bin/sh -c 'exec python3 -I -c <relay> <guest>'
    -> virsh domdisplay -> the VNC server on the hypervisor's loopback
```

- **The hypervisor running the guest.** The VNC server listens on that machine's
  loopback alone, so the connection goes there: where Pacemaker reports the
  resource started, or where the libvirt exporter reports the domain. A
  standalone guest nothing reports is tried where [D52](#d52) tries its serial
  console. A cluster guest nothing reports is refused, since any other member
  would only answer that it has no such domain.
- **A relay on the hypervisor, since forwarding is off.** The hardening role
  sets `AllowTcpForwarding no` and `PermitOpen none`, which rules out `ssh -W`
  and `-L`. So the ssh runs one fixed command without a terminal, and the bytes
  of the VNC protocol cross it on stdin and stdout. The command is a short
  Python program, kept in `app/console/service.py` beside `serial_command`: it
  asks `virsh` for the display, connects to it, and copies bytes both ways.
  Python is on every machine a run reaches, since Ansible needs it, and `socat`
  is not.
- **As root, through the rule the ISO grants.** `ansible` is outside the
  `libvirt` group, so `virsh` needs root, and `sudo -n /bin/sh -c` is the whole
  of what the account may run. This service holds no new key and writes no
  trust.
- **The browser names a guest.** The node picks the machine and writes the
  command, and the guest's name is quoted for both shells it crosses, as for
  the serial console.

### The rules it shares with the console

`admin` by default, through `console_min_role`, since the chain passes through
root on the hypervisor. The same session limit, counted with the terminals. The
same `Origin` check on the websocket, and the same journal line naming the
account, the guest and the machine. The idle timeout counts what the operator
does, keys and pointer: noVNC keeps asking for screen updates on its own, so a
message made only of update requests is not counted.

QEMU's VNC server takes several viewers at once, and noVNC connects shared, so
a second operator sees the same screen. VNC carries no authentication here: the
server listens on the loopback of a hypervisor, as upstream renders it, and
anyone with a shell on that machine can already reach it.

The page's content security policy allows `data:` images for this panel:
noVNC draws the guest's cursor, and the JPEG rectangles of the tight encoding,
from `data:` URLs it builds itself.

### What the page does with it

- **The keyboard is the operator's physical keys.** QEMU's extended key events
  carry scan codes, so the guest applies its own layout, and an AZERTY guest
  typed from an AZERTY keyboard works with nothing configured. A string sent as
  keysyms would go through QEMU's US layout instead, which is why the page has
  no button that types text.
- **Ctrl+Alt+Del has a button**, since the operator's own system keeps the
  chord for itself.
- **The mouse is absolute**, through the USB tablet the template adds, so the
  pointer is never captured and never drifts from the operator's.
- **The screen fits the panel, or shows at its size and scrolls**, a toggle,
  and it can take the whole screen.
- **No clipboard.** QEMU needs its vdagent and the guest its agent for one, and
  neither is part of the template.

### RDP

A client for a Windows guest's own RDP server was weighed in the same pass and
left out. It serves a guest whose network works, which is the case a
workstation's RDP client already covers, and in a browser it needs `guacd`: a
second container and a C protocol stack to follow, plus an answer about the
guest's self signed certificate, which has no `known_hosts` to be checked
against. The graphic console covers the case the question came from, a guest
whose network is down.

<a id="d63"></a>
## D63 - Settled: the cluster's journal is read over the SSH path a run takes, bounded, and nothing is stored

[SPEC.md](../SPEC.md) put the journal with Cockpit and with monitoring, and
[deployment.md](deployment.md) records in section 2.1 what taking it out was
worth: eight bind mounts and about seven hundred lines, with
`test_the_container_is_given_no_route_to_the_live_state` holding the mounts
out. This takes back one part of that, for one reading, and leaves every mount
where it is.

The argument that removed it was that the exporter already collects this. It
holds for unit states, the clock offset and the tuned profile, which is why
[D26](#d26), [D27](#d27) and [D29](#d29) read those from an exposition and why
they stay there. It does not reach a log line. `node_exporter` answers what a
machine is doing now, and "what did node2 print while the migration was
failing" has no metric, no series and no exposition. An operator who spawns a
cluster, watches a guest refuse to migrate and has to open three terminals to
find out why is being sent away from the tool that told them it failed.

So the line moves for the journal alone, and it moves with a store that stays
empty: this decision adds no daemon, no listening port, no mount and no byte on
disk.

### Three ways to reach a journal that is not on this machine

- **A. This service's own API, called on the peer.** Each node exposes its
  journal, and the node the operator is on fans out over HTTP to the others.
  It needs a credential a node holds on its peers, and the only node to node
  authentication planned here is the mTLS channel of the trust exchange, which
  is not built.
  It also reads a peer through that peer's container, which is unavailable in
  the case the reading is for.
- **B. `systemd-journal-upload` to `systemd-journal-remote`.** Shipped to every
  member, the journal survives the machine that wrote it, and one `journalctl
  --directory` answers for the cluster. It stores every journal N times, needs
  a role, certificates and a disk budget on a hypervisor, and it duplicates
  what the site's collector already does. `syslog_ng_client` is the supported
  way to feed that collector and stays it.
- **C. The SSH path a run takes.** One `ssh` per machine, `journalctl` at the
  far end, merged here. It reuses the trust [D2](#d2) established, holds no
  new credential, and reaches a machine whose container is dead.

**C is chosen**, and B is the answer for a site that needs the journal of a
node that burned, which no reading at request time can give.

### The chain

```
browser -> GET /api/v1/logs -> ssh ansible@<administration address of each node>
    -> sudo -n /bin/sh -c 'journalctl <matches> --since <t> --lines <n> -o json'
    -> merge on __REALTIME_TIMESTAMP
```

- **As root, through the rule the ISO grants.** The `ansible` account is in
  neither `adm` nor `systemd-journal`, so it sees nothing of the system
  journal, and `sudo -n /bin/sh -c` is the whole of what it may run
  ([D62](#d62)). Adding the account to `systemd-journal` upstream would look
  like a smaller grant and would be decoration: that account holds arbitrary
  root already, because Ansible needs it, which [D2](#d2) settled and declined
  to pretend otherwise.
- **The administration address, never the cluster one.** The relations carry
  `from=` bound to the peer's addresses, and a read that goes out over
  192.168.55.x is refused by `authorized_keys` before sshd looks at the key.
  This is where that gets noticed, since every other reading already uses the
  administration network.
- **The local node included, over the same ssh.** The container has no route to
  the host's journal and must not grow one, so this node is one entry in the
  fan-out like any other. The configuration plane already reaches its own
  machine this way.
- **The command is built here.** What a browser sends reaches a value inside
  the command after it has been checked, and never the command, which is the
  rule `app/hosts/remote.py` and `app/console/adapter.py` already hold.

### What it costs, measured

On a three node cluster running guests, Debian 13, a 517 MB journal, over the
administration network:

| | |
|---|---|
| `journalctl` on the machine, unit matched, 15 min | 6 ms |
| the same, 24 h, capped at 500 lines | 7 ms |
| the same with no unit match, 1 h | 226 ms, **4.6 MB of JSON** |
| `-g` over the whole journal | **2 883 ms** |
| `-g` after a unit match | **9 ms** |
| ssh handshake to a peer | 130 ms |
| ssh, `sudo`, and a bounded query | 150 ms |
| **the three machines in parallel** | **165 ms** |
| the same over a warm private `ControlPath` | 39 ms |
| one machine, unbounded, 1 h | 388 ms and 4.3 MB |
| a machine that does not answer | its `ConnectTimeout` |

A match on a field is served from the journal's index and a `-g` scans, which
is the whole of the difference between 9 ms and 2.9 seconds. The transport is
not what a slow answer here would be made of: 165 ms for a cluster is faster
than the page that asks for it, and `ssh -C` buys nothing, since the time is
spent producing JSON rather than moving it.

### The rules that keep it cheap

1. **Every query carries at least one match on a field.** A request with none
   is refused with `409` naming the missing condition, the way every other
   precondition is. A regex applies to what the matches already narrowed, or
   here, to what came back.
2. **A time window and a line cap, bounded by this service** rather than
   proposed by the page. An hour of one node with no match is 4.6 MB, and a
   cluster wide version of that is 13 MB per click.
3. **`--output-fields`** on the fields the page shows. `-o json` carries every
   field otherwise, and `__CURSOR` and `__REALTIME_TIMESTAMP` come regardless.
4. **The machines in parallel, and a machine that does not answer is a
   result.** `app/cluster/exporters.py` already does this for the exporters,
   for the same reason: the page waits on the slowest, and a cluster half built
   or half up is an ordinary state.
5. **`ssh -n`.** Without it the client consumes the caller's standard input,
   which is a bug that costs a confusing afternoon.
6. **`ControlMaster=no` stays.** `app/hosts/remote.py` refuses to ride the
   connection a run holds open or to leave one behind, and 165 ms needs no
   help. A private `ControlPath` under `/var/lib/seapath-webui` is what to
   reach for if a follow mode is ever built, and it is a decision of its own.

### What the page offers

Views bounded by construction, placed where the question is asked, rather than
a search box over the cluster:

- **From `/runs`,** the cluster's journal over the window of a run, on the
  machines that run touched.
- **From `/vms`,** `libvirtd`, `pacemaker` and `corosync` on every member over
  the last minutes, matched on a guest's name. This is the case the feature
  was asked for, a guest that will not migrate.
- **From `/cluster`,** the same three units when quorum or a resource moved.

A free text field sits on the same engine, below, with the matches above as
what it narrows.

The merge is on `__REALTIME_TIMESTAMP`, and it means something because SEAPATH
holds the clocks with PTP. The page says which machine each line came from, and
names the machines that did not answer beside the ones that did.

`viewer` reads it, moved with `SEAPATH_WEBUI_LOGS_MIN_ROLE`. A journal carries
command lines and service output, so a site that treats it as more than a
reading raises the role, the way [D19](#d19) lets one lower the console's.

### The scopes, and the units an operator names

The four scopes this shipped with answered the questions it was asked for and
nothing else, so a machine whose trouble was in Ceph, in the kernel or in
`timemaster` was still read from a terminal. The list covers the subsystems a
SEAPATH machine runs:

| Scope | Matched on |
|---|---|
| Guests, libvirt and their placement | `libvirtd`, `pacemaker`, `corosync` |
| Membership and quorum | `corosync`, `pacemaker` |
| Everything at error and above | `PRIORITY` at `err` |
| Ceph and the storage it serves | `ceph*` |
| Clocks and time synchronisation | `timemaster`, `ptpstatus` |
| The kernel and the hardware | `SYSLOG_IDENTIFIER=kernel` |
| Logins, sudo and SSH | `sshd`, `sshd-session`, `sudo`, `su`, `systemd-logind` |
| This management service | `seapath-webui` |
| Everything these machines logged | `PRIORITY` at `debug` |

Three things follow from it:

- **A scope names units or identifiers, never both.** `journalctl` puts the
  values of one field in a disjunction and the fields themselves in a
  conjunction, so `-u timemaster.service -t ptp4l` asks for the lines that are
  both, which is usually none of them. A scope after a daemon and its children
  names the unit, since the children run in its cgroup and carry its
  `_SYSTEMD_UNIT`; a scope after a program that runs under no unit of its own,
  like the kernel or `sudo`, names the identifiers. The model refuses a scope
  that names the two, so the trap is sprung once, here.
- **A unit may be a glob.** A Ceph daemon carries the cluster's fsid in its
  unit name, as in `ceph-46613678-...@mon.ccv1.service`, and nothing in the
  inventory holds that identifier. `journalctl` resolves a pattern against the
  unit names its own journal holds, which walks the index rather than the
  entries, so `ceph*` keeps the property the whole design rests on.
- **"Everything these machines logged" is a match on `PRIORITY` at `debug`,**
  which satisfies the rule and selects nothing. What makes it affordable is the
  line cap: `journalctl` walks back from the end of the journal and stops once
  it has the entries it was asked for, so the reading costs what it returns, at
  most two thousand entries per machine, rather than what the window spans. The
  4.6 MB measured above is an unbounded hour, which no query this service
  builds asks for.

The free text field is the **Units** control beside the scope, taking one or
several unit names or globs, separated by a comma or by spaces. What it names
replaces the scope rather than being added to it, for the reason in the first
point, and the select goes grey while the field holds anything. The pattern
still applies to what those matches selected, which is the order the API
enforces.

### Where the code goes

`app/logs/journal.py` builds the argv from a query model and parses `-o json`,
one line at a time. `app/services/logs.py` fans out over the inventory through
the `RemoteRunner` that already exists, and merges. `app/api/v1/logs.py` is the
router, and the refusals above live there. The fake runner answers from
recorded journal lines, so the suite reaches no machine, as every other adapter
does.

<a id="d64"></a>
## D64 - Superseded in part by [D65](#d65): a machine serving its exporters behind a collector is read over TLS, on a certificate read over SSH

`deploy_otel_collector` puts one OpenTelemetry collector on each SEAPATH node,
scraping that node's exporters on the loopback and serving all of them on a
single TLS port. A site that deploys it does so to stop exposing six
unauthenticated HTTP endpoints on the administration network, and one of those
endpoints, port 9100, carries the `seapath_rt_*` block: the tuning of a
real-time machine, readable by anyone who reaches that network.

This service reads four of those six. The moment the role is applied, every
panel that fans out over the inventory would say "unreachable" for the machine
the browser is pointed at as much as for its peers, because the fan out
addresses every machine by the address the inventory holds, including its own.
So the fan out follows, and the question is what it is allowed to trust.

The certificate is the node's own. The role signs it there unless a site hands
it one, which means there is no authority here to verify it against, and
accepting whatever answers on that address would hand the whole reading to
whoever answers first. The answer is the authority this service already has:
it reaches every machine of the inventory over SSH, with the key the trust
provisioned and the `known_hosts` the startup wrote, which is what a run
reaches and what [D54](#d54) and [D63](#d63) already bounded. The certificate
is read over that connection once, kept under `state_dir`, and every scrape
afterwards is verified against the copy. It is the model the SSH host keys
themselves use, applied to the other protocol this service speaks.

A certificate that stops verifying is read again over SSH and re-pinned, once,
because the role replaces one a month before it expires and a site can install
its own at any time. A stale copy would otherwise take a page down with a
message about an expiry nobody caused. A site that issues certificates sets
`collector_ca_file` and none of that runs.

Three properties came out of putting the rewrite in front of the scrape window
rather than inside each reader. The four URLs a page asks one machine for
become one request to its collector, which on a hypervisor whose CPUs belong
to its guests is the expensive part of drawing the page. A cluster migrated
one machine at a time is read correctly throughout, since the question is
asked per address. And no reader, no service and no endpoint changed: what a
panel asks for is still the exporter it has always asked for.

The flag is read from the inventory, out of `extra` where the parser leaves
every variable this service does not model, the way `nics_affinity` already is.
It is the same variable the playbook reads, in the same file, so the page and
the machine cannot disagree about which of the two shapes a node is in.

`app/cluster/trust.py` holds the trust, `app/cluster/exporters.py` the rewrite
and the TLS half of the client, and the suite exercises both against a real
HTTPS server holding a real certificate: a fake socket would only assert that
the tests believe Python verifies it.

<a id="d65"></a>
## D65 - Settled: the collector gives way to a proxy, and each exporter keeps its own path

`deploy_otel_collector` became `deploy_metrics_proxy`: one nginx per node that
serves each exporter on its own path of the same TLS port, `/metrics/<job>`,
and forwards the bytes. The collector converted every exposition to its own
data model and back, and that round trip had behaviour of its own. Its
accumulator kept serving a series the exporter had dropped until the series
expired, which showed a guest on the node it had left and on the node it had
reached at once. The goal was one port and one TLS policy, and the proxy
reaches it with nothing in between.

What D64 settled about trust stands: the certificate is read over SSH, pinned
under `state_dir`, re-read once when it stops verifying, and replaced by a site
CA when there is one. Only the names changed (`metrics_proxy_port`,
`metrics_proxy_ca_file`, `deploy_metrics_proxy_enabled`), along with the path
the certificate is read from, `/etc/seapath-metrics-proxy/cert.d`. A copy
pinned from a collector stops verifying against the proxy and is re-pinned on
the first scrape, which is the renewal path D64 already has.

What changes is the rewrite. A URL names its exporter by port, so the port now
picks the path on the proxy, and the four URLs a page asks one machine for stay
four requests. D64 counted their merging as a gain. It was a consequence of
reading an aggregate, and the scrape window still merges the requests a page
repeats. A port the proxy has no path for is answered here as a sentence
rather than sent to an address where nothing listens any more.

<a id="d66"></a>
## D66 - Settled: a standalone guest's domain and pinning profile are each one run, ending with a restart when asked

A standalone guest had nothing in place of the Metadata window. Its domain is
what `deploy_vms_standalone` defined once from `vm_template`, and its pinning
profile is `seapath_alloc` in its entry. Both had to change on a guest
that exists, without losing its disk.

### One gesture, one run

Both windows work the same way. The operator edits and saves. When something
changed, the window asks one question: apply it at the guest's next start, or
restart the guest now. Both the definition and the profile are read when the
guest starts from shut off, and a reboot from inside it is not that. Then one
run does all of it, the restart at its end when it was asked for, and the
window closes onto that run. It goes on whether or not anybody keeps watching:
nothing is left for the operator to come back and launch.

The first version of this did the opposite, and it was wrong on every count
an operator noticed at once. The definition was a run and the restart a
button offered afterwards, which was lost the moment the run window was
closed. The profile was two buttons for two runs, the second to be pressed
only once the first had ended. And the two windows, doing the same thing,
did it two different ways.

The restart is three calls of `community.libvirt.virt`, the module the
standalone role starts guests with: `shutdown`, `status` polled until libvirt
reports the guest shut off, for up to two minutes, `destroyed` when it is
still running after them, then `running`. `shutdown` only asks the guest
through ACPI, so a start right behind it would find it running and do
nothing. The first version failed the run on a guest that ignored ACPI and
left it running on its old definition; the forced stop is the one a stop
makes, and Pacemaker makes for a cluster guest at the end of its stop
timeout.

### The pinning profile is an entry, and a play of two tasks writes it

The window commits `seapath_alloc` on the guest's entry, so the
inventory stays where the profile is written. The run that follows puts it on
the machine: the two tasks `deploy_vms_standalone` writes
`/etc/seapath/alloc.d/<guest>.yaml` with, on that one guest, with the value
read from the inventory the run stages, `hostvars` of the committed entry.
What lands on the machine is what the role writes from the same file, so a
convergence afterwards changes nothing, and the acceptance criterion holds.

Those two tasks are a role's, repeated here, which AGENTS.md otherwise
forbids. It is done knowingly, because each upstream way to run them is
wrong for this act. The VM deployment also creates any declared guest the
machine lacks and starts every guest whose entry does not say `enable:
false`, a guest stopped by hand included. Moving the tasks into
`deploy_seapath_alloc` upstream was tried and dropped: its playbook redeploys
seapath-alloc itself, which is not what changing one file asked for either.
The bound is the file: one path, one guest, the value the inventory
holds, and nothing else on the machine.

A cluster guest is refused: `deploy_vms_cluster` hands the profile to
`vm_manager` at creation only, and the one it runs with is `_seapath_alloc`
in the metadata of its image, which D31 covers.

### The domain has no path through the inventory

The role skips every guest libvirt already has unless its entry carries
`force`, and `force` destroys the guest, copies its image again and loses
what it wrote. The same gap D31 found for a cluster guest's metadata.
Editing the template instead would change every guest a site builds from it,
and would edit a template rather than the domain libvirt holds, with its UUID
and the addresses libvirt assigned.

So the window is `virsh edit` in its two halves. `virsh edit` is `virsh
dumpxml --inactive`, an editor, and `virsh define` of the result. The reading
is the first, over the SSH path a run takes, through `hosts/remote.py` like
the journal (D63) and the local volumes (D58): one command, built here, the
guest's name quoted into it. The writing is the last, as a run of
`community.libvirt.virt` with `command: define`, the module and command the
standalone role creates the domain with, on the machine holding it. The XML
is written into the run's own tree, so the definition sent is part of the
record. It is an act made once, in the sense AGENTS.md gives it: the value is
given to the run and recorded with it, and the inventory does not claim it.

The bounds:

- a standalone guest the inventory declares, on a standalone machine of the
  file, and nothing else;
- the domain is read again before the run and the XML is checked against it:
  the same `<name>`, since another one would define a second guest beside
  this one, and the `<uuid>` libvirt holds, which libvirt would refuse anyway,
  later and less clearly; an XML identical to it launches nothing;
- `--inactive` and no `--security-info`, so a display password stays on the
  machine;
- administrators only, for the read as well, since it opens an SSH session.

Running the same playbooks from elsewhere leaves the edit alone, because the
role skips a guest that exists. A guest created again from its entry gets the
domain its template renders, and the window says so.

### The serial console

A standalone guest's serial console runs `virsh console` rather than `vm-mgr
console`. `vm_manager` picks its libvirt mode only when the Ceph and
Pacemaker bindings fail to import, and the Debian ISO installs them on every
machine: on ccvadmin, `vm-mgr console` asked `crm_mon` for a cluster the
machine is not in. `virsh console` is the call its libvirt mode makes.

<a id="d67"></a>
## D67 - Settled: the Usage page draws rates from five minutes this service keeps while somebody uses it

An operator looking at a hypervisor asks what it is consuming and which guest
or container is consuming it. None of the pages answered: the VMs page says
what a guest was given, the Real time page which cores it holds, and nothing
said how busy any of it is. SPEC.md listed monitoring among the non goals, and
[D29](#d29) refused throughput and its histories in one sentence: "a rate
needs two scrapes and a memory of the first, and a service that keeps that
memory is a monitoring system." This decision revises that refusal, and keeps
the reasoning under it.

### Five minutes, in memory, while somebody is here

A recorder in this service takes a reading of every machine every five
seconds, and keeps the last five minutes of what each pair of readings says:
the CPUs busy on each side, the memory, the disk and port bytes per second,
and each workload's share. `GET /usage` answers what it kept, and a page that
already holds the window asks with `since` for the points it lacks.

It reads only while somebody signed in has asked this service anything in the
last fifteen minutes. Every request carrying a live session marks it, and a
session alone does not: it lasts eight hours from the sign in, whether or not
a browser is still open on it, and a recorder kept going by it would scrape
every machine every five seconds through the night after an operator went
home. The first page after a quiet spell takes a reading itself, so it draws
one point at once and the rates from the next.

That holds the property D29 was protecting. What makes a monitoring system is
the state it keeps: a history that outlives the person looking at it, and
thresholds evaluated against it when nobody is. What is kept here is five
minutes, in memory, gone at a restart and gone a quarter of an hour after the
last operator left, and nothing is evaluated against it. `/node/cpu` has
divided two polls of `/proc/stat` in this service since [D13](#d13), on the
same argument at the scale of one machine.

History past five minutes, capacity trends and alerting stay in Prometheus and
the Grafana dashboards, as [D13](#d13) settled. The footnote of the page says
so.

### Three exporters, all already there

`deploy_prometheus_exporters` puts three exporters on every machine of the
`hypervisors` group, and the page reads each for what it alone knows:

| Exporter | Port | What it answers |
|---|---|---|
| `node_exporter` | 9100 | the machine: CPU time by mode, memory, filesystems, disks, interfaces, load |
| `libvirt-exporter` | 9177 | each guest: CPU time of its QEMU process, resident memory, disk and interface bytes |
| `prometheus-podman-exporter` | 9882 | each container: CPU time, memory, block and network bytes |

The first two were read already, for the pool ([D26](#d26)) and for the guests
([D29](#d29)). The third was deployed on every hypervisor and read by nothing.
It needs no new port, mount or privilege, and `deploy_metrics_proxy` already
serves it as `podman_exporter`, so a machine behind its proxy is read on that
path like the others ([D65](#d65)).

### Every reading reaches the machines

A rate divides by the time between two readings, so the recorder never goes
through the scrape window of [D45](#d45). An answer the window kept, divided
by the time since it was first read, is a machine that did nothing. It does
not empty the window either, so the pages that share one scrape keep sharing
it.

The cost is a scrape of three exporters per machine every five seconds while
somebody uses the service, whatever the number of browsers on the page, which
is a third of the interval Prometheus scrapes at by default. Five seconds was
chosen over the ten of the reread timer ([D37](#d37)) because a figure per
second over ten seconds hides the burst an operator opened the page to see.
`usage_period_seconds`, `usage_window_seconds` and `usage_idle_seconds` set
the three durations.

Each exporter is timed on its own. The machine is timed by `node_time_seconds`,
its clock at the scrape, since the answer reaches this service later by however
long `node_exporter` took to walk `/proc` and `/sys`. libvirt and podman publish
no clock, and their answers are timed when they arrive.

### What is attributed to whom

- **The CPU** is in CPUs busy, from `node_cpu_seconds_total`, with `iowait`
  counted as idle. The isolated CPUs and the housekeeping ones are summed
  apart, because on a SEAPATH hypervisor the isolated ones belong to real time
  guests, which may keep them at full load by design, while the housekeeping
  ones carry everything else the machine runs. A guest is the CPU time
  of every thread of its QEMU process, which is what libvirt reports, and a
  container is its cgroup's.
- **The memory** of a guest is the resident set of its QEMU process, or its
  current allocation where libvirt reports no resident set. A guest backed by
  hugepages holds them outside its resident set, so the hugepage pool is drawn
  as its own band: the kernel takes it out of `MemAvailable` whole, and a
  chart without it would show the pool as the machine's own use.
- **What no workload accounts for** is drawn as the machine's own share: the
  kernel, the services, the exporters that are not containers, and this one.
  It is the machine's total less every workload, and never below zero.
- **The disks** are the block devices under the logical volumes. A `dm-` device
  is the same I/O counted again on the disk beneath it, and a mapped RBD image
  is counted on the disks of the OSDs that store it.
- **The network** of the machine is its physical ports. A team, a bridge and a
  VLAN carry their ports' traffic again, and a guest's or container's end of a
  link carries that workload's. A port is an interface whose address the
  hardware came with, `node_network_address_assign_type` 0, since the names
  prove nothing: on the standalone demo machine every guest's tap device is
  named after the guest. Those are recognised because libvirt names them in
  the guest's own series.
- **The containers** are every container podman runs: the quadlets, and the
  Ceph daemons cephadm runs as containers, which on a cluster member are most
  of what the machine does besides its guests.

A libvirt exporter that meets another scrape publishes every block series of a
domain as 0, which the VMs page met as a guest with no disks. As a counter it
would read as the whole life of the guest's I/O in one interval, so a running
domain whose reads and writes are both 0 has no disk reading for that answer.

### What was refused

**Querying Prometheus.** It holds the history this page does not, and D26
settled why it is not asked: this repository does not deploy it and cannot
know its address.

**A memory in the browser.** The first version kept the five minutes in the
page and read the machines from it. Every tab switched away left a hole in the
charts for as long as it was hidden, a page opened started empty, and two
operators on the page cost the machines two readings per period.

**Reading while a session is open.** A session lasts eight hours from the sign
in and outlives the browser, so it says nothing about whether anybody is
there.

**Stacking disk and network by workload.** A guest's traffic between two guests
on one machine never reaches a port, and a container on the host's network has
no traffic of its own, so the bands would not add up to the machine's total.
Each workload's I/O is in the table under the charts instead.

<a id="d68"></a>
## D68 - Settled: a container Pacemaker runs is a workload of `cluster_containers`, and both ways are read

D33 found no role for containers and read the three variables that stood in
for one: `upload_extra_files` copying the quadlet to every machine,
`daemon-reload` among the commands after it, and a primitive in
`extra_crm_cmd_to_run`. On a cluster that left real gaps, which D33 could
only report: the image had to be pulled or loaded on every node by hand, the
RBD image a container keeps its data on was filled by hand, a network quadlet
with an `[Install]` section ran on every node whichever one held the
container, and the primitive was loaded by `cluster_setup_ha`, a playbook that
reconfigures the whole cluster.

`seapath-ansible` now has the role: `deploy_containers_cluster` deploys the
workloads of `cluster_containers`, each with its quadlets, its images (pulled,
or loaded from an archive on a site with no registry), its RBD image filled
once when it is created, and its Pacemaker resource with its constraints. It is
to containers what `deploy_vms_cluster` is to guests, and this service takes it
the way it takes that one.

### What changes here

- **Reading.** `quadlets.workloads` reads `cluster_containers` on the machines
  the playbook plays, `cluster_machines:&hypervisors`, and gives each workload
  the shape a declared quadlet has, so the rest of the page joins it to its
  unit and its resource unchanged. A container says which variable declares it
  and which run deploys it. A workload marked `state: absent` is no longer a
  container; [D72](#d72) lists it apart until a run has removed it.
- **Acting.** A workload is started and stopped through its resource whatever
  the kind of the quadlet its unit comes from, a pod included: the resource is
  the workload.
- **Declaring.** The form's Pacemaker option writes a workload of
  `cluster_containers` where the cluster members read it, with the quadlet and
  nothing else, and names `deploy_containers_cluster` as the run. It no longer
  appends a primitive to `extra_crm_cmd_to_run`. Images, RBD image and
  placement are written in the file, as a guest's disk and placement are.
- **Files.** The quadlets, image archives and RBD seed files of a workload are
  references like any other, so a missing one is named before a run.
- **Catalogue.** `deploy_containers_cluster` is a reviewed entry. Its preview
  is `none`: the role reads the return code of commands check mode skips.

### What stays

The first way stays read and written. It is the way on a standalone machine,
where there is no resource, and a cluster inventory that still declares its
containers with it keeps working: nothing here migrates a declaration, which
is a change of running containers and a run of its own.


<a id="d69"></a>
## D69 - Settled: a supplier's delivery is installed from its archive, and its site values stay editable

The first supplier to hand over a container workload sent an OCI index for a
registry, a generator to run on site, and quadlets that started at boot on
every node. seapath-ansible answered with a contract,
`roles/deploy_containers_cluster/DELIVERY.md`: one loadable archive per image,
quadlet templates, the first content of the RBD image, `values.yaml` naming
each site value with its format, and an example `cluster_containers` entry.
A delivery in that shape is a whole workload, and installing one by hand is a
dozen files moved to the right places and an entry written to match them.
This service does it.

### Two steps, because the second needs the operator

The archive is uploaded, unpacked in a staging area and checked against the
contract: its structure, `SHA256SUMS`, the name each image archive gives its
image against the name the quadlets use, `[Install]`, and the keys the
templates read against the keys `values.yaml` describes. Every finding comes
back at once, and nothing is written. The answer carries the form: one field
per site value, with its format, example and default.

The installation takes the values, checks each against its format, renders
the templates with them the way the role will, and writes the workload as one
commit: the quadlets, the seed files, `values.yaml` and the README under
`inventories/<name>/`, and the entry in `cluster_containers`, written where the
cluster members read it. The image archives go to the artefacts, `files/`,
where `../files/` resolves for a run and git never carries them. Nothing
reaches a machine: the answer names `deploy_containers_cluster`.

### An update is an installation

A delivery of a workload already installed replaces its entry and its files.
The site values and the placement the site gave it are kept, a value the new
version adds is asked for, and the files and archives the new version no
longer has are removed. The role removes the replaced image versions from the
nodes on its next run.

### Site values stay editable

The installation keeps `values.yaml` in the inventory folder, so the form
comes back on the Containers page for the life of the workload, checked the
same way. Saving is a commit. The value reaches the machines on the next run
and the process when the workload restarts, since an environment variable is
read at start; the page offers Restart, `crm resource restart`, as an
operator's act. Settings an operator tunes in service belong to the
application, on its RBD image, where no redeployment touches them. The
configuration files are the site's, apart from the delivery: see D70.

### Amended: placement is asked, and an installation can start from nothing

Two gaps showed on the first real update. The placement was kept from the old
entry and never asked, while a supplier cannot know the members of a site:
`inventory-example.yaml` no longer carries it, and the form asks where the
workload runs, the cluster choosing, preferably on a member, or only on one,
prefilled from the installed workload. And an update left behind whatever the
old entry named outside `inventories/<name>/`, such as the quadlets of a
workload first declared by hand, and on the nodes the quadlets a new version
renamed.

The entry is now the delivery's, the site values and the placement: another
key the old entry had goes with it, the colocations excepted. The files it
named that nothing names any more are removed from the folder in the same
commit. The role removes a dropped quadlet from the nodes itself, from the
list each node keeps of what it wrote for the workload.

The role also makes placement follow the entry on a resource that exists:
`preferred_host` is written as `seapath-preferred-<name>`, infinite, the rule
`vm_manager` writes for a guest, and `pinned_host` as `pin-<name>`, each
rewritten or deleted when the entry changes. The `prefer-` rule of score 100
the role wrote before is read as the same thing and replaced by its next run.

Starting a workload again from nothing, its RBD image deleted, is a checkbox
beside the placement, offered on an update. It is an act made once, so it is
a value given to one run, `deploy_containers_cluster_recreate`, and never
written in the inventory, where every later run would delete the data again.
Checked, it is confirmed on its own, and the installation commits then
launches that run and follows it, as D66 does for a guest's domain: one
gesture, one run. The Deployment page names the variable and sends the
operator here, since it deletes what the workload wrote.

### Amended: the name is the site's, so one delivery runs twice

The workload name was the key of `inventory-example.yaml`, so a second
open61850-protect replaced the first. The coupling was in the contract: the
quadlets wrote that name in their file names, the pod, the containers, the
networks and `/mnt/rbd/<name>`, while the role named the resource, the RBD
image and its mount after the entry. A second entry over the same files would
have mounted one image where the containers read the other, and written its
quadlets over the first copy's on every node.

`DELIVERY.md` now has the name be the site's. The role gives the templates the
workload name as `container.name`, and refuses two workloads writing the same
quadlet. A delivery names the pod, the containers, the networks and the host
directories with it, and what it makes on the host besides, such as an Open
vSwitch port, is a site value. Inside a container, paths stay the
application's.

The installation asks the name, the proposed one by default. Under another,
the quadlets are renamed after it, the proposed name replaced at the start of
each, and so are the `unit` and the `update_steps`, which name them. Their
content is the delivery's, unchanged: it is rendered with the new name and
refused before anything is written when it still calls a pod, a container, a
network or an RBD image by the proposed name, so a delivery written before
`container.name` installs under its own name only. The copies share their
image archives, as the role already shares them across workloads. A new
version updates the copy named in the form, which offers the workloads
running an image of the delivery.

### What this does not write

Secrets. The contract has the application read them from files on its RBD
image, and nothing here puts them there yet: a password in the versioned
folder would stay in its history. Which of a run writing it once or a vault in
the inventory is the right answer is left open.

<a id="d70"></a>
## D70 - Settled: the configuration of a workload is the site's, apart from the delivery and from its state

On 2026-09-27 an update of open61850-protect, checked to start again from
nothing, cut its trip GOOSE for sixteen minutes. The RBD image was seeded from
`files/` of the delivery, and those files were the supplier's reference CID,
whose GOOSE VLAN the port of the relay dropped. The import had also written
them over the site's copy in `inventories/open61850-protect/files/`. Every
step did what it was meant to; the configuration had three owners mixed in
two places.

### Three layers, one owner each

The code is the supplier's, replaced by each version: images, quadlets,
`values.yaml`, and `examples/`, which replaces `files/` in DELIVERY.md. The
configuration is the site's, in `inventories/<name>/site/`: the role writes
it to every node, `/etc/seapath-containers/<name>/`, which the quadlets mount
read only. The state is the application's, the whole RBD image, mounted on
`/var/lib/<name>`, which no run writes.

### What an import does with `site/`

It never writes a file the site has. For each example the site lacks, the
form offers to copy the example in, checked by default at a first
installation, with a warning that it carries the supplier's values. One the
operator unchecks is still named by the entry, and the role stops the run
before any node changes until the site adds it. A site file ending in `.j2`
takes the place of the example of the same name: renaming the CID is how a
site switches it from its own tool's output to a template of the site values.

An installation made before `site/` kept its files where `rbd.files` named
them. The first import of a new version moves each into `site/`, matched by
the name it has on the nodes, so ccv's own CID, and not the new example,
becomes the site's.

A delivery still made with `files/` is read the same way, its files as the
examples: the entry keeps `rbd.files`, pointing at the site's copies.

### Checks

`checks.yaml` of a delivery lists values a configuration file repeats from the
site values, such as the VLAN-ID of the GOOSE in the CID and `pb_vlans`. The
import checks its shape and copies it into the entry; the role evaluates it
with lxml before each run and warns.

### Reset rather than recreate

The checkbox that deleted the RBD image is now "Reset the operation state":
the role puts the image aside under `<name>.<date>-<version>` and creates an
empty one. The configuration is never touched, and the state can be brought
back.

### Amended: an update applies in one gesture

An update took three steps: the import, a run from the Deployment page, then
Restart. The installation now ends on a choice. "Apply now", the default,
commits, launches `deploy_containers_cluster` with
`deploy_containers_cluster_restart` naming the workload, and follows the run:
the role restarts the workload once every node has the new version and
configuration, and the RBD image was snapshotted before. "Commit only" is
the former behaviour, for a change prepared ahead. "Apply and reset the
operation state" is the former checkbox, confirmed on its own. The site
values form gets "Save and apply" beside "Save only". The role still never
restarts a workload of its own accord: the variable is for one run, given by
this gesture.

Ansible takes an `-e` no task reads without a word, so an image whose
collection predates the variable would commit, run green and restart
nothing. A catalogue variable now names the role that reads it, and a run
is refused unless that role declares it in its defaults; "Apply now" and
"Save and apply" ask the same before they commit.

### Amended: an update can leave the workload in service

"Apply now" restarts the workload, which for a protection relay is several
seconds without protection. `deploy_containers_cluster` now updates a
workload while it runs when its entry has `update_steps`: a stand-in keeps
the service of each container handed over while the others are restarted
alone, or the whole workload when the delivery changes its pod or a
network, and the resource is in Pacemaker's maintenance meanwhile.

The steps are the supplier's: they name quadlets of the delivery and the
site values that hold a bridge and a port, never a value of the site. So
`update_steps` of `inventory-example.yaml` goes to the entry as it stands,
like `checks`, and is checked with the delivery, before anything is
written, as the role would check it once the run has started.

A settle time is the exception that made the rule: written as a number in a
step it is the supplier's, and each new delivery would write it back over
what the site had set. A step may name the site value that holds it, and
`values.yaml` then describes a key no template reads: the keys the steps
name count as read, and the form asks for them like any other.

The installation gets a fourth choice, "Apply without interruption", shown
for a delivery that declares steps and a workload already installed: it
commits, launches the run with `deploy_containers_cluster_update` naming the
workload, and follows it. A workload not installed yet has nothing to keep
in service, and the first installation of a version stays "Apply now". The
choice is not the default: it lasts minutes where a restart lasts seconds,
needs a free isolated core for a pinned container, and Pacemaker does not
fail the workload over while it runs, which the page says. Asked for with
the other two, a reset wins over it and it wins over a restart.

<a id="d71"></a>
## D71 - Settled in part, completed by [D73](#d73): the state of a container workload is backed up by the same scripts, and restored by one of its own

A container workload keeps what it writes on the RBD image named after it
([D70](#d70)): the code is the delivery's and the configuration the site's,
both in the inventory, and the state is in no inventory and was in no backup.
`backup_full.sh` selected the images by `system_` and `data_`, so a site that
backed up every night had nothing of its relays' operation state.

### Upstream, in the scripts the guests already go through

`backup_restore` gained it rather than a role of its own, because a backup is
one act over the pool: one staging directory, one rsync, one run lock, one
directory per full backup on the server, and one pair of filters a site
already wrote. The two filters apply to workload names as to guest names,
since both are Pacemaker resources and share one namespace.

A workload's image is recognised by `seapath.images`, the key
`deploy_containers_cluster` records on it, by a new `get_containers.py`. The
images that role puts aside carry the key too and are left out by the dot in
their name. A workload that declares no `images` has no such key and is not
backed up; the role's README says so.

Two things differ from a guest's disks, and both are about the snapshots
`deploy_containers_cluster` takes before a new version, which are what a
rollback to that version needs. A full backup removes only the snapshots of
previous backups, named after a minute and nothing else, where a guest's
images get `rbd snap purge`. And an incremental backup diffs against the
latest of those, never against a version snapshot, which no backup holds and
onto which a restore could not replay the diff. The image is not sparsified.

The files go under `containers/<name>/` of the full backup, `<date>.qcow2`,
`<from>_<to>.diff` and a `<date>.json` of the image metadata per date. One
level down, because `restore_vm.sh` downloads `*_<guest>_*`, and a workload
file at the top would match a guest whose name ends the same way.

### The restore is a stop, a put aside and a start

`restore_container.sh` stops the resource with `crm --wait`, refuses an image
a node still has mapped, renames the current image to
`<name>.<date>-restore`, which the role's own pruning of put aside images then
covers, recreates the image with the features `seapath-rbd-mount` gives it,
replays the diffs, restores the metadata of the date, and starts the workload
again unless its `target-role` was `Stopped`. Nothing of the quadlets, images
or configuration is touched: the workload runs the version the inventory
gives it on the state the backup holds, and restoring the version too is a
revert of the inventory, which is where versions live. A workload with no
resource yet gets its image, which `deploy_containers_cluster` then keeps,
so a cluster being rebuilt restores before it deploys.

### Here

The listing descends into `containers/`, the estimate asks the member's
`get_containers.py` rather than reading `cluster_containers`, because a
workload removed from the inventory keeps its image unless the run was told
to delete it and the backups go on exporting it, and a restore is a run of
the new script, `admin` like a guest's, checked against the listing. A
collection whose role predates the script is refused before the run rather
than failing on a machine.

<a id="d72"></a>
## D72 - Settled: a workload is removed by its role's `state: absent`, and its entry leaves after the run

D33 refused a removal button: deleting an entry of `upload_extra_files` leaves
the quadlet on every machine, and nothing upstream takes it away. A workload
of `cluster_containers` is the other case. `deploy_containers_cluster` reads
`state: absent` and, on its next run, stops the resource and deletes it with
its constraints, takes the quadlets, the configuration, the image archives and
the images no other workload uses off every node, and with `remove_rbd: true`
deletes the RBD image, its snapshots and the images put aside. Its README ends
on "the entry can then be deleted from the inventory". The Containers page
offered none of it, so a site removing a workload edited the entry by hand,
ran the playbook, and edited it again.

### One gesture, two commits and a run

**Remove** on the row of a workload, `admin`, confirmed in front of what it
stops. It commits the entry with `state: absent`, every other key kept since
the role reads the quadlets and the images to know what to take away, and
launches `deploy_containers_cluster`, which the window follows. A run that
cannot start reverts the commit, the order D30 settled for deleting a guest.

The RBD image is a checkbox, unchecked every time the window opens. It holds
the state the workload wrote, and keeping it is the default that costs
nothing: the image stays in the pool, `get_containers.py` still finds it by
its key, and the backups go on exporting it (D71). Checked, `remove_rbd: true`
is written in the entry, because that is where the role reads it; the entry
leaves with the run that applied it, so no later run reads it again.

Once that run has ended, the listener D50 introduced for guests takes the
entry out, with the files it named that nothing else names, the
`inventories/<name>/` folder of a delivery included, as one commit authored by
the operator who launched the run and naming it. The image archives then leave
the artefacts when no workload declares them. A workload counts as removed
when the inventory the run was given marked it absent and the entry is still
the same, and the run was a run of `deploy_containers_cluster` over the
whole cluster that succeeded. Any other run keeps the entry, and the next one
finishes the removal. Since [D74](#d74) the run a removal launches is limited
to its workload, and forgets that one alone.

### What the page shows meanwhile

A workload marked absent left the table in D68, which was right for a
removal about to happen and wrong for one whose run failed: its resource could
still be running and no page said so. Such a workload is now listed in a card
of its own, with whether its RBD image goes, and a button running
`deploy_containers_cluster` again. Reverting the commit that marked it is how
a removal is called off.

### What is refused

- **A container of `upload_extra_files`.** Still D33's reasoning: no role
  takes its file off the machines. The Inventory page edits the variable.
- **A workload another one names in `colocated_with`, or a guest in
  `colocated_vms`.** Both are Pacemaker resources in one namespace, and the
  colocation would name a resource that no longer exists. The same refusal a
  guest's deletion makes.
- **A workload already marked.** The run is what it waits for.

### After a removal

A removal is final on the Containers page. A **Declare again** gesture,
writing the entry and files back from the history, was built and taken out,
and so was a restore that did the same: the history of the inventory goes
with the machine that holds it, and a backup is what has to survive that. A
workload that is wanted again comes back from its backup, whole, as [D73](#d73)
settles.

### Why it keeps the acceptance criterion

Each commit is the role's own interface. An inventory exported after the first
one and run from a conventional control machine removes the workload the same
way, and after the second it no longer mentions it, which is the state the
role's README describes once a removal is done.

<a id="d73"></a>
## D73 - Settled: a backup holds everything a container workload is made of, as it does for a guest

D71 backed up the state of a workload and nothing else, on the reasoning that
its quadlets, images and configuration are in the inventory. That holds while
the inventory and the artefacts are there. A backup is sent off site so that a
cluster rebuilt from nothing can be put back, and on that cluster the
inventory history and the artefacts are gone with the machine that held them.
A workload removed by D72 showed the same gap on a cluster still standing: its
restore brought back an RBD image with nothing declared to run on it, and its
image archive had left the artefacts and every node.

A guest never had that gap: `vm_manager` keeps its XML and its metadata on its
disk image, the backup exports both, and `vm-mgr create` puts the guest back
anywhere. A workload now works the same way.

### Upstream, in the roles

`deploy_containers_cluster` records the definition of a workload in the
metadata of its RBD image, `seapath.definition`: a JSON object of `format`
(1), `name`, `entry`, the entry as the inventory declares it, and `files`, the
text of each quadlet, `config` and `rbd.files` source in base64, keyed by the
path the entry gives. Sources rather than rendered files, since the entry is
what a run renders them from. `seapath-rbd-meta` writes it from standard
input, because one command-line argument holds 128 KiB and a CID does not
always fit.

`backup_full.sh` already exported every metadata key as `<date>.json`, so the
definition travels with each date and follows a new version between a full
and an incremental backup. It now also saves the container images of
`seapath.images` under `containers/<name>/images/`, one `podman image save`
per image, named after the image with `/`, `:` and `@` written `_`, once per
full backup and again only for an image a new version brought.
`restore_container.sh` writes the metadata back through the Ceph bindings
(`restore_metadata.py`) and leaves the images in the staging directory.

### Here

A restore of a workload `cluster_containers` does not declare reads
`<date>.json` on the backup server, over the connection the listing uses,
before anything is written. It commits the entry and the files as one
commit, and launches one run: the restore play on the member the backups run
on, with `any_errors_fatal`, a pull of each image archive the entry names
and the artefacts lack, from the saved images, into the run's own tree, then
`deploy_containers_cluster` imported as it stands. The restore comes first
because the role keeps an RBD image it finds (D71), so the workload starts on
the restored state. Once the run has ended, the pulled archives go into the
artefacts. A run that cannot start reverts the commit.

The pull is `synchronize` in `pull` mode, rsync compressed over the run's SSH
path with `sudo rsync` on the member, rather than `fetch`. Under `become`,
`fetch` reads a file with `slurp`, the whole of it base64 in one answer: an
archive of 134 MB took 155 s on ccv, where rsync carries the 40 MB it
compresses to.

The directories a pull writes into are made real in the run's tree, with
every directory above them: the tree is otherwise symlinks into the artefacts
and the installed collection, and a file written through one would land there
before the run has done anything.

Refused before anything is written: a backup with no definition, taken before
the role recorded one, since the image alone would come back with nothing
running on it; a file the folder holds with other bytes; a guest with the
name; a collection without `deploy_containers_cluster`. A declared workload
is restored as D71 says, its state and nothing else.

### Why it keeps the acceptance criterion

The commit is an entry and files as an operator would write them, and the
run is the upstream playbook. An inventory exported after it and run from a
conventional control machine deploys the same workload. The definition on
the image is a copy the role writes from the inventory, never read back by a
run: the inventory stays the desired state, and the image carries what the
inventory was, for the day there is no inventory.

<a id="d74"></a>
## D74 - Settled: a gesture about one workload is a run limited to that workload

Every gesture of the Containers page is about one workload: installing a
delivery, applying a new version, saving site values, removing. Each launched
`deploy_containers_cluster` as it stands, and the role goes through every
workload of `cluster_containers`: for each one, on each member, it compares
the images and their archives, writes the quadlets and the configuration,
then reads the RBD image, its metadata and the Pacemaker resource. On a
cluster holding many workloads, a site that installs, updates and removes
them often waited for all of them at each gesture.

### A value given to one run, read by the role

The role reads `deploy_containers_cluster_only`, a name or a list, and deploys
or removes the workloads it names and no other. It is the fourth value of its
kind beside `deploy_containers_cluster_restart`, `_update` and `_recreate`:
given to one run, recorded with it, never committed, since an inventory
carrying it would keep every run from the other workloads. What a node keeps,
the images and the image archives in use, is still read from every workload
declared, so a limited run takes nothing from the others.

The page gives it with each of its runs, naming the workload the gesture is
about. The run a removal launches carries it too, and the listener of D72
then forgets the workloads the run was limited to and leaves any other entry
marked `state: absent` for a run of its own, which the card of the workloads
being removed still offers as a full run.

Two shorter ways were open and refused. `--limit` narrows machines, and every
member needs the quadlets of a workload Pacemaker may start there. Overriding
`cluster_containers` with one entry for the run would have needed no change
upstream, and the role would then have read the images and archives of every
other workload as no longer declared, and removed them.

### What changes for an operator

A workload committed without applying is no longer brought to the machines by
a gesture made on another one. It waits for its own "Apply", or for a run of
`deploy_containers_cluster` from the Deployment page, which goes through
every workload as before.

### An image whose collection predates the variable

Ansible takes an `-e` no task reads without a word. For the restart that is a
run that does nothing it was launched for, and it is refused before the
commit. Here the run without the variable does the same to the workload and
only takes longer, so the page launches it as a full run and refuses nothing.

### Why it keeps the acceptance criterion

Nothing is committed that was not before. An inventory exported after any of
these gestures and run from a conventional control machine, without the
variable, goes through every workload and changes nothing on the one the
limited run reached.

<a id="d75"></a>
## D75 - Settled: a node keeps its three hundred newest runs

A run is a directory, and nothing ever deleted one. On ccv1, a bench
launching ten to forty runs a day, `runs/` held 675 runs and 1.9 GB on
2026-10-10, most of what kept `/` growing. A run weighs about three
megabytes: ansible-runner's own `artifacts/`, one file per event, is two
of them. A few weigh 150 MB, when the files overlay of their mirror
held an image archive.

`RunStore` now deletes the runs older than the `runs_kept` newest
(`SEAPATH_WEBUI_RUNS_KEPT`, 300 by default, 0 keeps every one), when a
run is created and at every start. The run holding the lock and a run
still going are never deleted, whatever their age.

Three hundred is the deepest history a page reads: the Software page
looks that far back for each machine's last update, the Real time page
and the backup listing two hundred. Keeping that many changes nothing
any page shows, and bounds the history near one gigabyte.

A bound by age or by size was refused: a node nobody touches for a year
would lose the trace of its commissioning to the first, and the second
would let one heavy run push out a hundred ordinary ones.

### Runner's events, folded into one file

`artifacts/<ident>/job_events` is the only place a run keeps the full
result of each task: the output of a command, a diff, what a module
returned. `events.jsonl` keeps the reduction the pages read, and
`stdout.log` says nothing of a task that succeeded. Nothing here reads
runner's files, and they are what someone opens on the disk to find out
what went wrong after the fact, so they are kept, but in another shape.
Five hundred files of a few hundred bytes take 2.2 MB, each filling a
block of its own; the same events as one gzip stream take 63 KB.

Once a run has ended, `RunStore.compact` writes them, ordered by
runner's counter, one per line, to `artifacts/<ident>/job_events.jsonl.gz`
and removes the directory. A start does the same for every run, which
catches the runs a reboot cut short and the history of a node upgraded
in place. `zcat job_events.jsonl.gz | jq` reads them back.

With both, three hundred runs take some 250 MB.

<a id="d76"></a>
## D76 - Settled: a run launched while another is going waits in a queue

One run at a time stays the rule, since two convergences of the same
machines at once is what the lock is for. Launching three playbooks in a
row meant waiting for each to end before launching the next, at the desk,
with the page open. `POST /runs` now takes `queue: true`, and the
launch panels send it: a run accepted while another is going is recorded
`queued`, and starts on its own when every run queued before it has
ended.

**Checked and staged when it is queued.** A queued run goes through every
refusal a launch goes through, the preconditions, the scope, the
variables, so a run that would be refused is refused to the operator who
asked for it. Its inventory folder is copied into its run directory at the
same moment, and that copy is what it plays: what an operator confirms is
the inventory as it is then, and a commit landing during the wait leaves
the run they confirmed as it was. The collection is read when it starts,
since an installation can only happen between two runs and the mirror
links to the one installed. A root password for a guest's seed is hashed
on the request, held in memory with the run, and written into its copy
only when it starts, so a run waiting leaves no hash on disk.

**A failure does not stop the queue.** Each queued run was confirmed on
its own, with its own disruption sentence and its own machines. Holding
the runs behind a failure until someone resumes them was weighed, and
refused for that reason: the queue is a way of leaving the desk, and a
queue that stops on the first failure needs someone at the desk.

**The queue does not survive a restart.** It lives in the service's
memory. A restart closes the runs still waiting as cancelled, saying why,
and starts none of them: a machine that has just rebooted, often because
a run asked it to, does not then apply what somebody queued before the
reboot with nobody watching. This is also why the password can stay in
memory.

A queued run is taken out with `POST /runs/{id}/cancel`, which removes it
before it starts and leaves its record, cancelled, in the history. A launch
that does not ask to wait is refused while runs are queued, so that it
cannot go ahead of them. A collection installation still takes the same
lock and is still refused while a run is going; the queue waits for an
installation that holds the lock and starts when it lets go.

Every page's gesture waits the same way, a guest's start, a check for
updates, a backup, a measurement: they all go through the same launch,
and a refusal naming a run id was the answer to all of them. Three are
refused instead, because each commits to the inventory before its run
and reverts that commit when the run cannot start: deleting a guest,
removing a container workload, and restoring a backup that declares its
workload. Queued, the commit would stand while its run waits, and a run
taken out of the queue or dropped by a restart would leave the inventory
saying a thing no run did.

<a id="d77"></a>
## D77 - Settled: the machine driving an update is updated after the others, in the same run

Under [D60](#d60) the machine serving the Updates page was updated alone, in a
run of its own after the others, because one at a time, in the inventory's
order, a machine after it would never be reached once it rebooted. Every
update of a cluster then took two runs, and the machines were ticked one by
one, since ticking this machine cleared the others.

**The order is the generated play's, and the reboot is the end of the run.**
Since [D61](#d61), the playbook stops short of the reboot of the machine
driving the run and leaves its decision as a fact, and the run schedules that
reboot once it has checked the machines. What was left was the order. The
play generated for the Updates page imports `seapath_update_debian` twice:
the first import carries `when: inventory_hostname != software_controller`
and the second the opposite, with `defer_reboot`. A `when` on an import is
given to every task of the plays it imports, so the first updates the others
one at a time, each rebooting within the run as before, and the second
updates this machine alone, last. A machine that fails ends the run, so this
machine is never touched after a failure. The check gives `defer_reboot` to
this machine only, since the others rebooted within the run and await
nothing.

Putting this machine in standby beside the others was weighed and set aside.
Updated in the inventory's order with its reboot deferred, it would stay in
standby, with `noout` set, while the members after it were put in standby
and rebooted in turn, and the first of them to finish its boot would clear
`noout` with this machine's reboot still to come.

**The rule stays on the catalogue entry.** The Deployment page launches the
playbook as it is, in the inventory's order, and refuses this machine beside
others as before. The entry of the generated play carries `controller_last`,
which the run service accepts beside others only when the installed playbook
can defer the reboot; with an older one this machine is still updated alone.

The page has a box ticking every machine a run can take at once.

<a id="d78"></a>
## D78 - Settled: an RBD image is grown by its entry's size, and the role does it

A workload filling its RBD image was grown by hand: `rbd resize` on a member,
`resize2fs` on the node holding it. The inventory then said a size the image
no longer had, and a workload started again from nothing, or a cluster
rebuilt, came back with the old one.

**The size is desired state.** `rbd.size` was already in the entry, read by
`deploy_containers_cluster` when it created the image and never after.
`seapath-ansible` now grows an existing image to it: `rbd resize` on the
first host, then `resize2fs` online on the node `findmnt` finds it mounted
on, the workload running, every run, which finishes a growth a failed run
left half done. `seapath-rbd-mount` grows the filesystem as it mounts the
image, for a workload stopped during the run. A smaller size stops the run
for that workload: ext4 does not shrink mounted, and the end of the image
holds what the workload wrote.

**Here it is an entry edit and a run.** The Containers page shows under a
workload the size its entry gives and how full the filesystem is, read from
the `node_exporter` of the node that has `/mnt/rbd/<name>` mounted, in the GET
the unit states come from. Grow writes the larger `rbd.size` as one commit and
launches the role limited to the workload ([D74](#d74)). Nothing reaches
Ceph from this service, and an exported inventory run from another machine
grows the image the same way.

Refused before the commit: a size rbd would not read, or with a fraction,
which rbd refuses; one no larger than the entry's; one no larger than the
filesystem the node reports, an image grown behind the inventory, which the
role would refuse as a shrink; and a collection whose role predates the
growth, recognised by `rbd resize` missing from its tasks since the change
carries no variable, which would turn the gesture into a green run that did
nothing.

<a id="d79"></a>
## D79 - Settled: the home page is an overview made of the other pages' readings

The first page after signing in was this machine's facts, and a cluster's
state was four pages away: Usage for what the machines consume, Cluster for
the members, the resources and Ceph, Real time for the clocks and the tuning.
An operator arriving at a substation asks whether everything is fine before
asking anything else, and answered it by opening each of them.

**Composed in the browser, from what is already read.** `/` is now the
Overview, and the machine's facts moved to `/node`. The page asks `/usage`,
the window the recorder keeps ([D67](#d67)), every five seconds for what it
read since, as the Usage page does, so the two pages share one recorder. It
asks `/cluster`, `/storage` and `/realtime/pool` once, then on the control in
its lead line and on the switch in the bar ([D37](#d37)), with `fresh` as
every other control ([D45](#d45)). No endpoint was added: an aggregate on the
server would be a fourth fan out answering what three already answer, and a
second place where a count could disagree with the page that explains it.

**Counts that link to their page.** The row at the top counts the machines
answering, the members online and the quorum, the resources failed or
started, Ceph's health, the clocks synchronised, the machines with a tuning
warning, the filesystems past 85 % (95 % in red, Ceph's own thresholds), the
physical ports up, and the guests and the pods and containers running. Each
is a link to the page that has the detail and the acts. A cluster count is left
out on a standalone machine rather than shown at zero. A tuning finding an
operator ignored on the Real time page, in this browser, is not counted here
either: the two pages read the same key, or they would disagree on the same
machine.

**A card per machine, the same stack on each.** Its Pacemaker state, its clock
and PTP level, its kernel's preemption and its tuning warnings as chips; bars
for the housekeeping and isolated CPUs and the memory, each with its last five
minutes beside it, and for each filesystem; the traffic over the same window;
its load, uptime and physical disks; its guests and the site's workloads; and
its physical ports with their traffic, two to a row.

**A workload is a tile, and a pod is one workload.** The containers of a pod
are its parts, gathered by the `pod_name` prometheus-podman-exporter
publishes, and the tile sums their CPU and memory. A tile carries the fullness
of the RBD image mounted for it as a bar, which is why the images are no
longer a row of the machine's own, and a border saying whether Pacemaker holds
it and whether it failed. Opened, it spans the card and says the volume in
words, where it runs, what Pacemaker holds of it and each container of the pod
with its state. The containers every SEAPATH machine runs for itself (Ceph's
daemons, the exporters, this service and its proxy) are one line under the
site's, so a card shows first what the substation runs. The whole site then
fits one screen, as the SCADA's machine view does, rather than a card per
container scrolling past it.

The page acts on nothing. Every act stays on its own page, behind its own
confirmation naming the machines it touches.


<a id="d80"></a>
## D80 - Settled: an HTTP proxy is the web UI role's variable, and the cluster is read without it

A site whose machines reach the outside only through an HTTP proxy could not
update this service. The apply failed pulling the image, and the Deployment
page could not ask the registry which versions exist.

**A variable of the role, given to two things.** `seapath_webui_http_proxy`
and `seapath_webui_no_proxy` live in the inventory like every other setting
([D1](#d1)). The `seapath_webui` role hands them, as `http_proxy`,
`https_proxy` and `no_proxy`, to the task pulling the image and to the
container. A proxy for the whole machine, in `containers.conf` or
`/etc/environment`, was weighed and left to the site: it would change the route
of apt, of every other container and of every other role, which this role has
no business deciding, and no upstream role puts a proxy in either.

**The exporters are read directly.** `urllib` reads the proxy from the
environment, and the exporter fan-out uses `urllib` as the registry does. With
the proxy in the container and nothing else changed, every reading of the
cluster would have gone to the proxy, which cannot reach the administration
network or answers for it badly, and the pages would have emptied. `no_proxy`
cannot fix that in practice: Python matches names, suffixes and exact
addresses, and a cluster would have to be listed machine by machine and kept
in step with the inventory. So `UrllibMetricsClient` builds its opener with an
empty `ProxyHandler`, and the registry client is the one that follows the
environment. `tests/test_http_proxy.py` holds both against real sockets.

<a id="d81"></a>
## D81 - Settled: the overview names commissioning while no exporter answers

A sign-in lands on the Overview ([D79](#d79)), and the first sign-in of all
happens on a machine fresh from the ISO. Every figure on that page comes from
an exporter, and the exporters are deployed by `seapath_setup_main`, which has
not run yet. The operator saw a red count of machines up, one card saying its
node_exporter refused the connection, and nothing about what to do next.

**A panel while nothing answers.** When the usage reading holds no machine
whose node_exporter answered, including when the inventory names no machine,
the page says why it is empty and lists the two steps that fill it: the
Inventory, then commissioning on the Deployment page. Each step carries where
this node stands on it, read from what the other pages already ask:
`/inventory` for whether the file exists, parses and validates, with its
errors and warnings counted, and `/runs` for the newest commissioning run
launched from here, going, failed or succeeded, linked to its record. A check
run deploys nothing and is not counted. The two are read only while the panel
is shown, again every fifteen seconds and on the control that reads the page
again, so a run launched from another tab is followed. Once one machine
answers, the panel goes, and a machine whose exporter later stops is a
machine down, which the tiles and its card already say.

**The home page stays the Overview.** Sending the first sign-in to the
Inventory page instead would need a test for a machine never commissioned,
and none is exact: the run history starts empty on a node reinstalled into a
commissioned cluster, and an inventory adopted from a conventional control
machine carries no run of this service at all. Whether an exporter answers is
the one reading the page already makes, and it is the condition under which
the page has nothing to show. A commissioning that succeeded while nothing
answers is said as such, so the panel then points at the exporters rather
than at a step already done.

<a id="d82"></a>
## D82 - Settled: a cluster inventory is proposed from the three machines, read over the connection a run makes

A standalone machine has had its inventory proposed since first boot (section
3 of [inventory.md](inventory.md#3-seeding-by-discovery)). A cluster had the
reference example and a text editor. The variables that example leaves to the
reader are the ones a person gets wrong: which port of each machine is cabled
to which neighbour, which disks Ceph may wipe, which NIC receives PTP, and a
cluster network that collides with nothing already there.

**Four steps, each one asked for.** The wizard on the Inventory page finds the
machines, reads them, probes their links when reading them was not enough
([D83](#d83)), and proposes the file. The proposal opens in the editor as an
unsaved change, and saving it is the commit, through the endpoint every save
goes through. The server keeps nothing between two steps: the page sends back
what the previous step answered, so the proposal is computed again after every
answer.

**Finding asks the port this service answers on.** One TLS connection to 8006
per address of the administration network, the whole network when it is a /24
or smaller and the 254 addresses nearest this node otherwise, and a `GET
/healthz` where one answers. The certificate's common name gives the hostname
and `/healthz` the version. No SSH connection is made to an address found
this way: offering the site key to whatever answers on port 22 of a network
would hand an authentication attempt to any machine there, and a machine
running this service is the machine the wizard is looking for anyway. An
address outside the network can be typed and is asked the same way.

**The cluster network settles the choice.** The first version ticked this node
and the next two addresses found. On the demo cluster's administration network,
shared with other SEAPATH clusters, that chose two machines of another cluster
for a node whose own files named its two partners. What this node already knows
outranks everything the scan reports, and it is read on the node itself, with
nothing sent anywhere (`app/hosts/membership.py`): the nodelist of
`corosync.conf` when an authkey says a cluster was formed, resolved through the
lines `network_buildhosts` writes in `/etc/hosts`, and short of that the lines
of `/etc/hosts` that fall in the network of `team0`. The members found are
listed first, in the order the nodelist declares them, which is the ring's, and
they are the machines ticked. A member that does not answer on 8006 is named.
The other machines follow, those whose host key is accepted first, then by
distance, and on a node in no cluster nothing but this node is ticked: distance
is a hint about numbering and says nothing about cables. Moving past the first
step with a machine outside this node's cluster is refused.

The same files are read on each machine the wizard reads, and the proposal
refuses three machines one of which belongs to a cluster that does not hold
the other two, naming that cluster's members and where they were read.
Converging such a proposal would reform a running cluster around machines it
does not know. Three machines of one cluster are described as they stand. On
fresh machines, where nothing has formed yet, the cluster network can only
speak once the three can be read and probed together: the probe then says
when a machine's ports see somebody and none of the other two.

**Reading goes over the connection a run makes.** A machine other than this
one is read once an operator has accepted its host key and the site key is
installed, which is exactly what a run of `seapath_setup_main` needs, so a
wizard that reads all three ends on an inventory that can be applied. The
reading is one fixed command per machine: a POSIX script that prints
`/etc/hostname`, `/etc/os-release`, the UID 1000 line of `/etc/passwd`, the
quadlet of this service, `/proc` and `/sys` entries for CPUs, NICs and block
devices, udev's signature fields, the `by-path` links, and `ip -j addr`. The
corosync authkey is tested for existence and never read. The output is
written back into a tree under a temporary directory, path by path against a
fixed pattern, and that tree is read by `LocalHostReader`, the reader this
node uses on itself, so a remote machine and this one are parsed by the same
code and the same tests. A record whose path falls outside what the script
asks for is dropped and counted.

**The proposal is a pure function, held against the reference.** From the
three readings, the probe and the answers, `clusterproposal.propose` writes
the file in the layout of `inventories/examples/seapath-cluster.yaml`, every
value with a comment saying where it came from. Given the three machines the
example describes, the result resolves to the example's variables host for
host (`tests/golden/cluster-reference.yaml`), which is the claim D1 makes for
every file this service writes. Where a value could not be settled the
proposal still proposes one and marks the question: the page shows those
first, and the rest under a fold, with the roles' defaults, so a person in a
hurry answers three questions and goes on.

- **Cluster links.** A `team0` bridge already holding two ports is read as it
  is. Two links seen by the probe towards the two other machines are the
  answer, `team0_0` towards the next machine of the ring. Two links with a
  carrier and nothing more are proposed with their order unconfirmed.
  Otherwise the pair another machine uses is borrowed when the names exist,
  or the first two free NICs are taken, those without a PTP clock first, and
  the question is required.
- **Disks.** Only a disk with a `by-path` name, not removable, not read-only,
  carrying no partition and held by nothing, with no filesystem or partition
  table signature, and of 5 GiB or more is proposed. A disk with a
  signature is offered with a warning and never ticked: the cephadm role zaps
  the disks it is given.
- **Roles.** Three hypervisors, unless exactly one machine has no disk to
  give, which is proposed as the observer.
- **Cluster network.** `192.168.55.0/24`, the example's, unless an address of
  one of the machines falls in it, in which case the next free /24 above it.
- **Choices with a role default.** DNS, NTP, the PTP domain, CephFS,
  conntrackd, an iptables rules file and the GRUB password are asked with the
  value the reference or the role uses. A GRUB password typed in clear is
  hashed by the server, and the page keeps the hash as the answer from then
  on.

**After saving.** Each machine holds the inventory of its own first boot, so
the first replication to the two others is refused as diverged and needs
Force. Then `seapath_setup_main` converges the three from this inventory, as
it would from any control machine. The page says both.

<a id="d83"></a>
## D83 - Settled: the link probe, the one generated play that changes a link's state in order to read it

On a machine fresh from the ISO the ring ports are administratively down.
Down, a port reports no carrier and no neighbour, so nothing read on the
machine says which port is cabled to which other machine, and the wizard of
[D82](#d82) can only guess or ask. Asking is what an operator would answer
by bringing the port up at a console and looking at what answers.

**The probe does that, as a run.** It is a generated play, launched like any
other run: queued behind a run that is going, recorded with the operator who
launched it, its events streamed, its trace in the Runs page. It is opt-in,
behind a confirmation naming each machine and each port. On each machine, as
root, for the ports the page listed and no other:

1. bring up a port that is down, has no `master` and carries no address, and
   remember it;
2. wait eight seconds for the links to negotiate;
3. listen for nine seconds on every listed port for frames of ethertype
   `0x88B5`, the IEEE 802 local experimental one, carrying the probe's
   marker, and at 1.5, 4.5 and 7.5 seconds send one such frame, to the
   broadcast address, on each port the run brought up;
4. print, per listed port, its carrier, its speed, whether it sent, and the
   source address of every frame heard on it, which is the MAC of the port at
   the other end of the cable;
5. bring down, in an `always` block, every port step 1 brought up.

A port that was up already is listened on in step 3 and nothing is sent on
it: it belongs to something, a PTP port or a guest's. Its other end, when the
probe brought that one up, still hears nobody from it, so the proposal reads
each cable from both ends: what one end heard is also written into the
observation of the other.

Every machine starts step 3 at the same task of the play, within a second or
so of the others. A frame sent at 7.5 seconds still reaches a machine that
started listening up to 7.5 seconds later, and a machine that started that
much earlier is still listening when the frames of the other one go out at
1.5, so the exchange does not depend on the machines being in step. The step
is a Python script given to `python3 -I` on its standard input, with a raw
`AF_PACKET` socket per port; the suite runs that same text against a simulated
link. The ports listed are those
`candidates` offers, which leaves out the administration interface, its
lower device and its bond or bridge ports, every virtual function, and every
NIC carrying an IPv4 address. The answer comes back into the run's own
directory through `copy` delegated to this node. Nothing is written on the
machines, no file and no configuration, and no address is assigned: a frame
needs none, and leaves no neighbour entry and no route behind.

The first version of this decision sent three ICMPv6 echoes to `ff02::1`
from each port's link-local address, and read the neighbour table. SEAPATH
boots with `ipv6.disable=1`, set by `configure_seapath_distro` and checked by
cukinia, so the ports never had a link-local address, the echoes never went
out, and on real machines the probe saw carriers and nobody at the other end.
IPv4 offers nothing better, since the ports carry no address and assigning one
would be configuring them. A raw frame needs no IP stack at all.

**Why this is allowed, and where it stops.** [AGENTS.md](../AGENTS.md) holds
that this service never configures a machine directly. The probe changes no
desired state: it leaves every port as it found it, and what it changes for
about twenty seconds is the operational state of ports that carry nothing
yet. It goes through the run adapter, as everything that reaches a machine
does. The exception is bounded to this: down, unconfigured, listed ports,
brought up and back down within one run, and three frames on each. A run cut
between steps 1 and 5 leaves a port up with no address and nothing attached,
carrying no traffic of a guest, until a convergence configures it or the
machine reboots. Reading the cabling some other way was weighed: LLDP needs
the links up as well and a daemon on every machine, and asking the operator is
what the wizard does when the probe is skipped.

<a id="d84"></a>
## D84 - Settled: a run starts once no other machine of the inventory has one going

One run at a time was the rule of a node. Its lock is a file under
`/var/lib/seapath-webui/runs`, every node of a cluster serves the same pages,
and two operators on two nodes could converge the same machines at once.

**A node takes its own lock, then reads the others'.** The order is what makes
it hold. Of two nodes launching at the same moment, the last to take its lock
finds the other's. At worst each finds the other's and both step back, give
their lock back, and ask again after a delay drawn at random, so one of them
goes first. A run that waits holds no lock. It asks the machine that held it
back before it takes its own again, so two waiting nodes do not hold each
other.

**It is a reading, over SSH.** One command per machine, through
`app/hosts/remote.py` like the others ([D54](#d54)): whether
`seapath-webui.service` is up there, and what its lock names. Nothing is
written on the other machine. A lock in Pacemaker's attributes or in a RADOS
object was weighed, and refused because both are absent before the cluster is
formed and unavailable when it is broken, which is when a convergence is what
repairs it.

**The lock of a service that is down is ignored.** A run does not survive the
service that plays it, and the service clears its lock at its next start. One
that is being stopped still counts, since its run may be ending. A collection
being installed on another node holds back that node only, since each plays its
own collection.

**A machine that does not answer does not hold a run back.** Refusing would
make a dead member impossible to take out of the cluster from the ones that are
left. The run starts, its `warnings` name the machine and what `ssh` said, and
so does its line in the audit log. The connection is given five seconds and the
whole reading eight.

**One run for the whole inventory, whatever its scope.** Two runs aimed at
different machines wait for each other as they did on one node. Much of the
catalogue acts on Pacemaker or Ceph, which belong to every member whichever
machine the play runs on.

A queued run says which machine it waits for, and asks it again after two
seconds, then less and less often up to fifteen, since each question is an SSH
login on a machine that runs guests. It keeps its place in the queue of
[D76](#d76). The three gestures that commit before their run are refused, as
they are when the run is going here.

### What it does not see

- A node without the site key can ask nobody. It converges only itself, and
  says on each run whom it could not ask.
- A machine cut off from the network with a run going is one that does not
  answer.
- A playbook launched from a conventional Ansible control machine takes no
  lock.
- A node whose version predates this one reads nobody. The others read its
  lock all the same, so the protection is whole once every node is updated.

<a id="d85"></a>
## D85 - Settled: the inventory is read without its findings, except where they are acted on

Validating the inventory and looking for every file it names used to be part of
every reading of it. Each scrape made one such reading, to learn whether the
machine is behind its metrics proxy ([D67](#d67) takes twelve of them every
five seconds on four machines), and each panel made another. On a site naming
two hundred files that was most of what this service computed: its
`CPUQuota` stopped it in two periods out of three while an operator went from
page to page.

**Two readings.** `InventoryService.desired` is the parsed file, its commit and
which entry is this machine. It is what the pages, the scrapes and the runs
compare machines with. `InventoryService.state` adds what is wrong with it, for
the Inventory page and for the launch of a run, which are the two that act on
the findings. The type of the first has no `validation`, so a caller that needs
the findings and asks for the wrong one does not pass `mypy`.

**An exposition is parsed one family at a time, when it is asked for.**
`node_exporter` sends some five thousand lines for a hypervisor, and a page
reads a few hundred.

Measured on a laptop with the inventory and the expositions of a four machine
site, in milliseconds of CPU: a reading of the Usage recorder went from 621 to
23, the list of guests from 268 to 43, the containers from 292 to 80, the
cluster from 139 to 11.

**The quota is one CPU.** It was half of one, which made a page spend as long
stopped as running. It bounds a service that loops, on housekeeping CPUs where
`Nice` already lets the machine's own services go first.

<a id="d86"></a>
## D86 - Settled: the service is bounded at 3 GB of memory

Nothing bounded the memory of this service, on machines where it belongs to the
guests. A leak would have been paid by whichever process the kernel picked on
the whole host, a guest included.

**What a run takes.** Measured on the first node of a four machine cluster on
2026-12-25, during `seapath_setup_main` in check mode: 162 MB before the run,
452 MB at the highest, 200 MB after it. The process of this service stayed at
157 MB, and the rest is Ansible, about 45 MB per machine played in parallel.
Nothing grew from task to task. That run stopped after 562 tasks, on the
Cockpit role, so the Ceph and high availability roles are not in the figure. At
the 20 machines `forks` allows, the same arithmetic gives 1.1 GB.

**3 GB leaves room for what is unexplained.** The counter of the same unit had
read 2.5 GB earlier that day. File cache counts in it, and the kernel takes
that back before it kills anything, but what that peak was made of is not
known. The bound sits above it.

**On the unit, and in both places it is written.** `MemoryMax` covers the
container and the runs it drives, since they share one control group. It is in
the quadlet the ISO drops and in the `seapath_webui` role, as
`seapath_webui_memory_max`, where a site can raise it or lift it with
`infinity`. It applies on every machine, isolated CPUs or none.

**Reaching it costs the run going.** The kernel then kills the largest process
of the service. If that is the service itself, systemd starts it again and the
run is reported interrupted.
