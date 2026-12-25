<!--
Copyright (C) 2026, RTE (http://www.rte-france.com)
SPDX-License-Identifier: CC-BY-4.0
-->

# Manual validation on a real machine

Point 4 of the definition of done in [AGENTS.md](../AGENTS.md). The test suite
runs against fakes, which is what makes it fast and portable, and which is
exactly why it cannot answer the questions below. Each milestone adds its
checklist here, with the result and the machine it was run on.

## M0

Nothing on this list changes the machine. If any step does, that is a bug of
the highest severity in this project.

### Prerequisites

Install the image and the quadlet, and start it:

```bash
sudo cp seapath-webui.container /etc/containers/systemd/
sudo systemctl daemon-reload
sudo systemctl start seapath-webui
```

That is the whole prerequisite. It used to be preceded by a `mkdir -p` of six
directories, because podman refuses to start a container whose bind mount source
is missing, and the first real deployment needed exactly that. The unit now
creates them itself. See [deployment.md](deployment.md#2-quadlet).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | The container starts on a **standalone** node, where `/etc/corosync/authkey`, and possibly `/etc/ceph`, do not exist, and the badge reads `standalone` | A missing bind mount source is a podman behaviour, and the Debian package puts a `corosync.conf` on a machine that is in no cluster | |
| 2 | `journalctl -u seapath-webui` shows the URL and the certificate fingerprint | The console banner is the whole trust story of the first connection | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 3 | The browser reaches `https://<ip_addr>:8006/` and the certificate fingerprint matches the one on the console | | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 3b | The certificate common name is the **node's** name, not a container id | The container's UTS namespace, which `Network=host` does not share | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 4 | `root` signs in with the password set by the installer | D6, and no group exists yet on a machine that never converged | |
| 5 | An account in `seapath-viewer` signs in and sees the node view; an account in no SEAPATH group is refused, naming the groups | PAM and `getgrnam` against the host's real files | |
| 6 | The node view shows the **machine's** hostname, not a container id | `/etc/hostname` mount and the UTS namespace | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 7 | The kernel release, distribution and uptime match `uname -r`, `/etc/os-release` and `uptime` | | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 8 | The isolated set matches `cat /sys/devices/system/cpu/isolated` | | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 9 | Interface addresses match `ip addr`, and the default route interface matches `ip route` | `ip -j` output and the host network namespace | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 10 | The disk list shows every disk with the same `by-path` name as `ls -l /dev/disk/by-path`, the boot disk marked in use and any spare marked available | The OSD selector at M4 depends on exactly this | |
| 11 | `podman exec seapath-webui systemctl list-units` fails, and `podman exec seapath-webui journalctl -n1` fails | The container is meant to have no route to the host's systemd. This one is expected to fail and passes when it does | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 12 | `systemctl show seapath-webui -p CPUAffinity` reports the housekeeping CPUs only | Real time safety | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 13 | `cyclictest` results on the isolated CPUs are unchanged with the service running and stopped | The service must be invisible to a real time guest | |
| 14 | After a `podman stop` and start, the certificate fingerprint is unchanged and sessions are still valid | The material must be generated once, and the session secret persisted | |
| 15 | Nothing outside `/etc/seapath/webui` was written. Compare `find /etc /var/lib -newer <marker> -not -path '/etc/seapath/*'` before and after a full browse of the UI | **The point of M0.** No writing anywhere | |

This list used to carry three more checks: unit states against `systemctl
status`, the journal button, and the time card's offset. They were the ones
expected to need a quadlet adjustment, and check 10 duly did, twice. The
readings are gone, along with the mounts they needed, because every node runs
`prometheus-node-exporter` and that is where live state belongs. Check 11 is
what is left of them, and it passes when the command fails. See
[deployment.md](deployment.md#21-the-monitoring-that-was-here-and-why-it-left).

Checks 8, 9 and 10 remain the ones a laptop cannot rehearse: they read the real
`/sys`, the real `ip -j` output and the real udev symlinks. If one of them
fails, the reading must degrade with a message naming what is missing, never
fall back to a plausible looking value.

### Result

Checks 2, 3, 3b, 6 to 9, 11 and 12 passed on the `ccv` cluster on 2026-12-25.

## M1

M1 is the first milestone that changes a machine, so the checklist is mostly
about the two things a laptop cannot rehearse: SSH to the local machine, and a
playbook that reboots the host running it.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | After the first start, `/home/ansible/.ssh/authorized_keys` still holds the ISO's site key, with one line appended | The suite proves the editing; only a real ISO proves the file it starts from | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 2 | `ssh -i /etc/seapath/webui/ssh/id_ed25519_self ansible@<ip_addr> true` succeeds from inside the container, with no prompt | The whole self trust: the key, the `from=` restriction, and the `known_hosts` read from `/etc/ssh` | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 3 | The seed inventory describes this machine correctly: address, interface, prefix, gateway | Discovery against a real `ip -j addr` and a real default route | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: the seed proposed names the macvlan that carries the administration address, its prefix and its gateway |
| 4 | Editing the inventory in the page and saving produces a commit whose author is the operator, visible in `git -C /etc/seapath/inventory log` | | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 5 | Exporting the inventory, then running `seapath_setup_main.yaml` from a conventional Ansible control machine, reports **no change** | **The acceptance criterion that matters.** If it fails, something configured a machine behind Ansible's back | |
| 6 | A preview run (`check: true`) of `seapath_setup_main.yaml` completes and changes nothing | Check mode against real roles | |
| 7 | A real `seapath_setup_main.yaml` with "converge without rebooting" succeeds, and the node view keeps saying the machine has not rebooted | | |
| 8 | A real `seapath_setup_main.yaml` **with** the reboot ends as `interrupted`, not `failed`, and the run view offers to relaunch | The case the whole interruption design exists for, and the one no fake can produce | |
| 9 | Relaunching after that reboot succeeds and reports mostly unchanged tasks | Idempotence is the recovery story | |
| 10 | The artefacts under `/var/lib/seapath-webui/runs/<id>/` survive the reboot, event stream included | Written as the run progresses, never buffered | |
| 11 | After the reboot, the service marks the interrupted run closed and the run lock is free | A lock nobody releases is a node that can never converge again | |
| 12 | Cockpit still works after the run, meaning `deploy_cockpit_plugins` found its archives | The `build_ignore` problem: without the image's restore step this task fails and takes the run with it | |
| 13 | `GET /playbooks` marks as unavailable any entry the shipped collection does not carry, naming the collection version | Depends on what the image was built from | Passed on elabo1 on 2026-08-31, against the image built from `seapathalloc`: the thirteen entries come back available, `seapath_setup_prometheus_exporters` and `seapath_setup_seapath_alloc` included, and those two are what an image built from `main` reports unavailable |
| 14 | The administration address changed in the page, then applied, leaves the self trust working after the reboot | The `from=` repair at startup | |
| 15 | `cyclictest` on the isolated CPUs is unchanged with a run in progress | A convergence must not disturb a running guest | |
| 16 | On a node whose repository holds only the seed, a save from the page commits the file byte for byte as it was typed, comments included | The page must leave a freshly installed machine alone | Pending |
| 17 | The site's own inventory, imported from the browser, shows every machine with its group variables resolved, no validation finding, and `this_host` naming this machine | The read only version of this check passed on elabo1 on 2026-08-31. Re-run against the importer | Passed on 2026-12-25 with the inventory exported from the `ccv` cluster, imported in a 0.3.265 on a laptop: four machines, fourteen guests, `this_host` right and the text byte for byte. On the cluster itself the one finding left is true, a machine with no PTP interface |
| 18 | After 17, changing one variable in the page produces a commit whose diff is that one line, with every comment and every group variable of the site file still in place | The claim the page makes, against a file no fixture can fully stand in for | Passed on 2026-12-25 on that same copy: one line removed, one added, every comment in place |
| 19 | The site key uploaded through the page reports the fingerprint `ssh-keygen -lf` prints for it, and `/etc/seapath/webui/ssh/id_site` is `0600` | | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 20 | Scanning the inventory's machines reports fingerprints matching `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` read on each machine | The scan is over the network, and comparing it against the machine is the whole point | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, for the three other machines |
| 21 | After accepting them, a check mode run of `seapath_setup_main.yaml` reaches all three machines and reports no unreachable host | **The one that says the interim path works.** Everything before it can pass with a cluster nobody can converge | Pending |
| 22 | Removing the site key makes the same run fail on the two other machines, and only on them | A revocation that does not revoke is worse than no button | Pending |
| 23 | The console opens from the node view, the prompt is the `ansible` account of this machine, and `hostname` in it answers the machine's name | The whole point: a pseudo terminal, a real sshd, and the key the self trust provisioned. The suite only ever spawns a fake. This is where `restrict` without `pty` shows up, as "PTY allocation request failed on channel 0" | Passed on the `ccv` cluster on 2026-12-25, 0.3.265. It had failed on the first attempt for exactly that reason, fixed by `pty` on the self relation |
| 24 | Resizing the browser window reflows the shell, meaning `stty size` in the console reports the new geometry | `TIOCSWINSZ` on the master and the `SIGWINCH` that follows it, which only a real `ssh` acts on | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: `stty size` went from 70 by 196 to 42 by 176 with the window |
| 25 | `sudo -n sh -c id` answers `uid=0(root)` in the console, `sudo -n true` refuses, and the panel had already said which of the two works | The consequence the site has to accept before enabling this, said out loud rather than discovered | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 26 | A run launched while a console is open is unaffected, and the console survives the run | The run holds a multiplexed connection open; the console must not join it or break it | Pending |
| 27 | Leaving the console untouched for the idle timeout closes it, saying why, and the Reconnect button opens a new one | A timeout nobody sees firing is a timeout nobody trusts | Pending |
| 28 | With `SEAPATH_WEBUI_CONSOLE_ENABLED=0`, the button is gone and the websocket refuses with `console_disabled` | A site that turns the shell off must find it off, endpoint included | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox: no button, and the websocket closes with code 4409 after `console_disabled` |

Check 5 is the one that decides whether the milestone is real. Everything else
can pass while the product claim is false.

Checks 16 to 18 are the adoption rule of [D14](decisions.md#d14), and 17 is
worth running on the site inventory rather than on a copy of the fixture: the
fixture was written from one real file, and the next real file will have a
shape neither of them has.

The read only version of these checks ran on elabo1 on 2026-08-31 and passed:
31 divergences named, led by `hostname` reverting to the host key on all three
machines, and the repository byte for byte what it was. That version is gone,
replaced by an editor that makes the same file editable, so the checks above are
the ones that now matter and they are unrun. What the earlier run established
stands: the shapes in the site file are the shapes in the fixture.

### First contact with real hardware

The checklist above has not been filled in yet, because the first attempt to run
it turned up seven things that had to be fixed before the answers would mean
anything. All seven are packaging and interface faults rather than product ones,
and none of them is visible from a laptop, which is the point of this document.

| Found | Cause | Fix |
|---|---|---|
| The quadlet needed `/etc/seapath/webui`, `/etc/seapath/inventory` and `/var/lib/seapath-webui` created by hand | A missing bind mount source is a container that does not start, and the directories were left to a role that does not exist yet | The unit creates them in `ExecStartPre` |
| Nothing said how to start from an inventory that already exists | Only the discovery path was documented | [inventory.md](inventory.md#adopting-an-inventory-that-already-exists) |
| Adding an operator to a SEAPATH group needed the service restarted | `usermod` renames a new `/etc/group` over the old one, and the quadlet bind mounted the file, pinning the inode | The host's `/etc` is mounted read only at `/run/host/etc` and the image symlinks the three account files into it |
| Every unit read "unknown", with `Failed to connect to system scope bus` on screen at every sign in | `systemctl` as root uses `/run/systemd/private` and nothing else, and no container can use that socket: its peer is PID 1, whose credentials do not survive a PID namespace. Since v257 it does not fall back to the bus either | The reading ran under an unprivileged uid, which is the branch that uses the bus, plus `/run/dbus` and `/run/systemd/system` mounted. This was check 10, expected to need a quadlet adjustment, and it turned out not to be a mount problem at all. **Since removed entirely**: the reading duplicated `prometheus-node-exporter`, so the right fix was not to make it work but to delete it, mounts included |
| The banner went on naming faults that had been fixed, across service restarts | The node view accumulated warnings in a set that lived as long as the page, and the page refreshes itself without ever reloading | Rebuilt every poll, so a repaired condition disappears on its own |
| A permanent caveat about how disk claim state is derived sat in the warning banner | It was a warning on every reading, whether or not anything went wrong | Moved into the disks card, next to the table it qualifies |
| Tables spilled out of their cards, and clicking Configuration or Runs opened a confirmation dialog that could not be dismissed | The cards sit in flexible grid tracks, so nothing widens one to fit a `by-path` name; and the modal is `display: grid`, which beats the `hidden` attribute | The tables of machine values take the whole page width, scroll inside their own card when that is still not enough, and `[hidden]` is enforced |

The last two are the ones worth remembering: a warning nobody can act on, and a
dialog that appears unasked, both teach an operator to stop reading what the UI
says. On a substation hypervisor that is a safety property, not a cosmetic one.

### Result

Checks 17, 18 and 28 passed on 2026-12-25. Checks 1 to 4, 19, 20,
23, 24 and 25 passed on the `ccv` cluster the same day.

## Real time

Added after M1, and separate from it because the checks below are about one
page and one playbook. See D24 in [decisions.md](decisions.md).

The conformance half changes nothing and can be read on any machine. The
measurement half loads every machine the inventory declares, at real time
priority, for as long as the duration says, so it wants a machine that is not
carrying production traffic the first time it is run.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | On a converged hypervisor, the tuned check reads `seapath-rt-host` and marks it a conformance pass | `/etc/tuned/active_profile` reached through `/run/host/etc`, on a machine `configure_hypervisor` actually ran on | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 2 | On a machine with no `isolcpus` in the inventory, the same check is advice and reports no profile, without a red badge | The role gates the whole tuned block on that variable, so this is what an unconfigured machine legitimately looks like | |
| 3 | Editing `isolcpus`, converging, and **not** rebooting leaves the isolation check reporting a mismatch that names the reboot | The kernel reads `isolcpus` at boot. This is the finding the page exists for and no fake can produce it | |
| 4 | After the reboot, the same check passes with the observed and declared columns equal | | |
| 5 | The preemption check reads `PREEMPT_RT` on a SEAPATH image | `/proc/version` of the real kernel, which is the one place the build flag appears | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 6 | On a machine whose inventory carries `nics_affinity`, the NIC interrupt check reads the process bus interface on the declared CPU and marks it a conformance pass | A real NIC with real MSI vectors, and `configure_nic_irq_affinity` having actually run. The role applies the placement on link up, so bringing the interface down and up again must leave the check passing | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: the nine interrupts of the interface are on the declared CPU |
| 6b | Declaring an interface on a CPU the kernel is not isolating is reported as such, naming the CPU, rather than as an absence | The reading describes only what reached an isolated CPU, so this is the one cause it cannot show and the check derives. A wrong CPU here is silent everywhere else | |
| 7 | Hugepages are reported per NUMA node on a two socket machine | The fixture has one node; a starved second node is the case that costs a guest its start | |
| 8 | Launching a measurement asks for confirmation naming the machines and saying what it runs, rather than what it writes | | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 9 | The run completes and `results/cyclictest_<host>.txt` exists under the run directory for **every** machine of the inventory | The role's `fetch` with `flat: true`, over the real SSH mesh | |
| 10 | The histogram is charted per thread, and the per thread maximum matches the `# Max Latencies` footer of the fetched file | The parser is tested; only a real run proves the file it parses is the one the role produces | |
| 11 | A measurement pinned with `cyclictest_affinity` to the isolated set labels each series with the right CPU | The mapping is read off the command line the role's script built | |
| 12 | While the measurement runs, this service stays responsive and its container stays on the housekeeping CPUs | The whole point of measuring on the target instead of here. `systemd-cgls` and `taskset -pc` on the container answer it | |
| 13 | Nothing on any machine changed: `seapath_setup_main.yaml` from a conventional control machine still reports no change afterwards | **The acceptance criterion.** A measurement that configured something would be the worst kind of bug here | |
| 14 | `hwlatdetect` completes and `results/hwlatdetect_<host>.txt` exists for every machine | The role's `fetch`, over the real SSH mesh | |
| 15 | On a SEAPATH kernel the result reports samples rather than a missing tracer | The `hwlat` tracer detection, against a real `available_tracers` | |
| 16 | On a machine whose kernel has no `hwlat` tracer, the page says the machine **could not be asked**, visibly apart from a machine that was asked and found nothing | The failure this whole card exists to avoid: an unmeasurable machine reading as clean firmware. Needs a non-RT kernel to reproduce | |
| 17 | That machine does not fail the run, and the other machines still return their results | `any_errors_fatal` is set, so one kernel refusing must not take down a run that has already loaded the others | |
| 18 | An interruption the detector reports is absent from the `cyclictest` figures taken at the same time | The whole claim of the card: an SMI is invisible to the kernel and therefore to cyclictest. Needs a machine with real SMIs | |
| 19 | While `hwlatdetect` runs, the guests on the machine feel it | Honesty about the cost. The detector holds interrupts off for the sampling width of every window, and the confirmation says so before the run | |
| 20 | On a three node cluster, every node has a column and every column has twelve checks | The whole of D27. Each node answers from its own exporter, and only real machines have a real `/etc/tuned` and a real `/proc/irq` | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, with four machines |
| 21 | A node whose collector predates `seapath_rt_*` shows no rows and one sentence naming `seapath_alloc`, beside nodes that answered | A site pinned to an older collection is the ordinary state during an upgrade, and it must read as a node to upgrade rather than as ten failures | |
| 22 | Editing `isolcpus` for **another** node, converging it and not rebooting it shows the mismatch on that node's column, from the machine the browser is on | The finding this reversal exists for. Before it, the mismatch was invisible from anywhere but that machine | |
| 23 | Fetching `localhost:9100/metrics` on a converged hypervisor returns a `seapath_rt_` block carrying the tuned profile, the command line, the sysctls and the interrupt count | The exporter side, on a real machine, before believing anything the page says about it | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 24 | The tuning columns and the pool grid come from one request per node: `tcpdump` or the exporter's own access log shows one GET per node per refresh | Two panels of the same reading must not double what a page refresh costs a hypervisor | |
| 25 | On a cluster of four machines with 48 threads each, no value in the conformance view is cut, and the pool view holds every machine without scrolling | The layout of D28. A laptop cannot produce four real machines of that width, which is where the old three panel page was truncating everything | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, in a window of 1920 by 1080 |
| 26 | Each of the five tabs carries its own status and figure before it is opened, and switching between them asks no node for anything | The bar is the page's summary, and a view is a show and a hide. `tcpdump` on the exporter port answers the second half | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox, on one machine: switching sent no request to the service |
| 27 | The ACPI row reads the same on every column, and the same from every node's page | D36. Podman masks `/sys/firmware`, so the reading a container makes of itself differed from the one its own exporter published, and only a real container reproduces that | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, from one node |
| 28 | Stopping `node-exporter` on the node serving the page leaves that column answered from its own files, while the other columns fall back to their reason | The other half of D36. The fallback needs a real `/proc` and a real `/sys` under a real mask, which no fake provides | |
| 29 | With the exporter stopped, a machine whose tuned profile comes from the distribution rather than from `configure_hypervisor` still reads as installed | The `/usr/lib/tuned` mount, on the fallback path. Only a real container, whose own `/usr` carries no tuned, distinguishes a mounted profile directory from a missing one | |
| 30 | Choosing `packing` under one node of the CPU pool asks for confirmation naming that node, commits `seapath_alloc_strategy` on its entry, and runs `seapath_alloc` on it alone; `/etc/seapath/alloc.yaml` then reads `allocation_strategy: packing` there and nowhere else, and the next guest started on it fills both threads of a core | The template, the allocator reading the file at the next allocation, and a real pair of hyperthreads | |

### Result

Checks 8 and 26 ran on a laptop on 2026-12-25. Checks 1, 5,
6, 20, 23, 25 and 27 passed on the `ccv` cluster the same day. Checks
9 to 19 need `test_run_cyclictest.yaml` and `test_run_hwlatdetect.yaml` in the
collection the image ships. Both are on the `seapathalloc` branch the
Dockerfile builds from, so an image built after that branch moved has them; a
site pinned to an older collection sees both entries report themselves
unavailable through `playbook_present`.

Check 16 needs a machine whose kernel lacks `CONFIG_HWLAT_TRACER`, which a
SEAPATH image does not produce. Any ordinary Debian kernel does, and the case
matters enough to be worth borrowing one for.

Checks 20 to 24 need a collection carrying `conformance.py` in
`seapath_alloc`, and the role run on every node so the timer writes the
block. Check 21 is the easiest to stage deliberately: stop
`seapath-alloc-export.timer` on one node and delete its `.prom` file, which is
what a node running an older collector looks like from here.

## Inventory replication

The **Replicate** button: this node's repository pushed to the machines the
inventory declares, over the connection a run makes. See
[D32](decisions.md#d32).

The suite pushes between real git repositories, so what a fake cannot rehearse
is everything on the far side: the sudo rule the ISO grants, whether the host
carries git at all, and the file the peer's own service reads afterwards.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | `sudo -n /bin/sh -c 'exec git receive-pack "$0"' /etc/seapath/inventory` in the console of a peer starts and waits for input | The ISO's sudo rule is `NOPASSWD:EXEC:SETENV: /bin/sh`, and this is the exact line the push runs through it. The subcommand rather than the `git-receive-pack` binary: node3 answered "not found" for the dashed form with git installed | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the three peers |
| 2 | With no site key uploaded and no host key accepted, every machine reports unreachable with a sentence naming the reason, and the page still renders | Replication needs what a run needs, and a node that has neither must say so rather than hang | Pending |
| 3 | After the trust exists, the page lists every other machine of the inventory with the commit it holds, and the guests of `VMs` are absent from it | A guest read as a machine is the mistake this list must not make | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: the three peers were behind, each with the commit it held |
| 4 | Replicating from node1 leaves `git -C /etc/seapath/inventory log` on node2 and node3 carrying the same commits, authors included | The audit trail is what travels, and only a real push proves the history arrives with it | Pending |
| 5 | The file on the peer changed too, meaning `receive.denyCurrentBranch=updateInstead` did its work and the peer's own page shows the new inventory without a restart | A branch that moved without the worktree is a copy whose service reads the old file | Pending |
| 6 | Editing the inventory on node2, then replicating from node1, is refused with node2 named, and node2 keeps its commit | The refusal is the whole safety of pushing a branch rather than copying a folder | Pending |
| 7 | Replicating from node2 afterwards is accepted, and node1 is then behind until it replicates in turn | The one direction the act has, seen from both ends | Pending |
| 8 | With node3 powered off, node2 is updated and node3 is one line naming the timeout, in under a minute | A partial success is the ordinary outcome, and the page must not wait on a dead machine | Pending |
| 9 | A machine whose repository was never created reports it by name, and nothing is created there | The service does not create a repository on a machine that runs no service | Pending |
| 9b | A node with no `git` on its host, a Yocto observer typically, is replicated to through its own `seapath-webui` container, and `git -C /etc/seapath/inventory log` inside that container carries the commits | The fallback exists for a machine only a real deployment has. node3 answered "exec: git: not found" with the service running | Pending |
| 9c | With that node's `seapath-webui` stopped, the same replication names it and says to start the service, rather than carrying the shell's own words | A message naming no machine and no fix is what this replaced | Pending |
| 10 | Nothing else changed on any peer: `seapath_setup_main.yaml` from a conventional control machine still reports no change after a replication | **The acceptance criterion.** The push writes the inventory repository and nothing else | Pending |
| 11 | On a node whose repository predates this version, `git -C /etc/seapath/inventory symbolic-ref HEAD` says `refs/heads/main` after a restart, and `git log` still has its commits | The repair only matters on a repository nobody made here. Failed on ccv-admin, which sat on `master` and took a push into a branch it did not serve | Passed on the `ccv` cluster on 2026-12-25, 0.3.267: the three machines still on `master` moved to `main` as the service started, and the four hold the same 1262 commits. 0.3.265 had failed, on a `main` left by an early push |
| 12 | A machine that still serves another branch is reported as such rather than as updated, and its files are checked to be unchanged | The failure that shipped once: the page said up to date while three inventories were empty | Pending |
| 13 | A file placed by hand on a peer, where the inventory carries one of the same name, stops an ordinary push with the file named and is still there afterwards | Git refuses even when the two are byte for byte identical | Pending |
| 14 | With **Force** ticked, that same peer is overwritten: the file matches this node's, its branch is this node's commit, and the journal carries one `inventory.replicated.forced` line naming the machines | The case ccv-admin hit, where an uncommitted `inventories/` stopped every replication. It runs through hooks the peer installed at its own start | Pending |
| 15 | Forcing towards a node still running an older image reports that it cannot be forced, and that machine is unchanged | Doing the ordinary push under a button that says Force is the failure this avoids | Pending |

### Result

Checks 1, 3 and 11 passed on the `ccv` cluster on 2026-12-25. The rest
needs the trust of [cluster-join.md](cluster-join.md), which
in the interim means the site key uploaded on the node that replicates.

## Cluster

The Cluster page: Pacemaker membership, the resources and where they run, and
Ceph. See D29 in [decisions.md](decisions.md).

Every check below is a reading, and none of them changes a machine. That is
also what makes the last one the important one: a page that monitors a cluster
has to leave the cluster exactly as it found it.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | On a converged cluster, `curl localhost:9664/metrics` returns `ha_cluster_pacemaker_nodes` on every member | The exporter side, on a real machine, before believing anything the page says about it. `configure_ha` is what deploys it | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 2 | Every member of the cluster has a row, with the coordinator tagged, and the page names the node its reading came from | Only a real cluster elects a DC | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 3 | Putting one node in standby with `crm node standby` shows that node as `standby` and still online, and the Membership tab turns amber rather than red | A deliberate operator action must never read as a fault | |
| 4 | Stopping `corosync` on one member of three leaves the cluster quorate, marks that member unclean or offline, and turns the tab red | The distinction the page is for. Two members losing each other is the case an operator opens it in | |
| 5 | Stopping two of three shows the surviving node reporting no quorum, from the browser pointed at it | The reading is then the survivor's rather than the coordinator's, and `from_dc` must say so on screen | |
| 6 | With the cluster partitioned, the two halves disagree and the page reports whose answer it is showing rather than merging them | The whole reason the coordinator's exposition is the one believed | |
| 7 | A VM that has failed on its node shows its failure count and its migration threshold, and the Resources tab names it | A real `crm_mon` failure. `crm resource fail` stages it | |
| 8 | A resource Pacemaker will not start anywhere reports `INFINITY` rather than a broken page | Pacemaker's INFINITY reaches the exporter as `+Inf`, which JSON cannot carry. The reader is tested; only a real cluster proves the exporter writes what the test assumes | |
| 9 | A cloned resource running on three members has three rows, one per node | | |
| 10 | Clearing the failure with `crm resource cleanup` on the machine is reflected on the next page load | The fix is on the machine, which is the boundary this page keeps | |
| 11 | On a cluster with Ceph, the Storage tab reports the same health, capacity and daemon counts as `ceph -s` on the machine, figure for figure | The one comparison that says the reading is right. Binary units on both sides | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 12 | Stopping one OSD shows it down and out with its host and device class, and lists `OSD_DOWN` among the messages Ceph itself raises | `ceph_health_detail` is published from Pacific on. A cluster older than that answers the health alone, which is check 13 | |
| 13 | On a Ceph release too old to publish `ceph_health_detail`, the health is still reported and the page claims nothing about why | Degrading rather than blanking is the behaviour, and only an old cluster proves it | |
| 14 | Failing the active manager over with `ceph mgr fail` leaves the Storage tab answering, from the new manager, with no configuration change | The reason every machine is asked instead of one | |
| 15 | On a cluster with local storage and no Ceph, the Storage tab is hollow and says so, and the other two tabs are unaffected | A supported SEAPATH configuration must never render as a fault | |
| 16 | With one member powered off, the Membership tab lists it as unreachable with the reason, and the members that answered are still drawn | A cluster half built, or half up, is the ordinary state | |
| 17 | The page costs at most one GET per machine per exporter per load: the exporters' access logs, or `tcpdump`, answer it | Three readings on one page must not multiply what opening it costs a hypervisor | |
| 18 | A viewer can open the page and read all three tabs | The role an operator on call is likely to have | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 19 | Nothing changed on any machine from *reading*: with no button pressed, `crm configure show` and `ceph config dump` are identical before and after a session on this page, and `seapath_setup_main.yaml` from a conventional control machine still reports no change | **The acceptance criterion.** A monitoring page that configured something would be the worst kind of bug here. The acts the page offers are in the Placement section below, each one a run in the history | First half passed on the `ccv` cluster on 2026-12-25, 0.3.265: `crm configure show` and `ceph config dump` are byte for byte the same after an afternoon of reading every page |
| 20 | On a resource with a failure count, **Refresh** launches a run whose one task is `crm resource refresh <resource>`, and `crm_mon` on the machine reports the count cleared afterwards | The button exists for a state only a real cluster reaches. `crm resource fail` stages it | Pending |
| 21 | Refreshing a resource that is running leaves it running, on the same node, and the guests on that machine are undisturbed | The whole reason this is offered rather than a stop and a start | Pending |
| 22 | After 20, `crm configure show` is identical before and after: the refresh cleared history and changed no configuration | What makes this act belong on a page that configures nothing | Pending |
| 23 | A viewer sees neither Refresh button, and both endpoints as a viewer are refused | They reach a live cluster, so they are an operator's act | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox: both endpoints answer 403 `permission_denied` |
| 24 | **Refresh every resource** runs `crm resource refresh` with no resource named, and `crm_mon` reports every fail count cleared | The wide act, whose cost only a real cluster shows | Pending |
| 25 | During 24, the guests keep running and `cyclictest` on the isolated CPUs is unchanged | A burst of monitor operations on a live substation is the thing to measure before trusting this button | Pending |

### Result

Checks 18 and 23 ran on a laptop on 2026-12-25. Checks 1, 2
and 11 passed on the `ccv` cluster the same day. Checks 3 to 10 need a real
Pacemaker cluster with `ha_cluster_exporter` deployed, which is `configure_ha`
on a collection that carries it. Checks 11 to 15 need Ceph, and check 13 needs
a cluster older than Pacific, which is worth staging only if a site runs one.

Check 6 wants a partition rather than a stopped service: `iptables -j DROP` on
the cluster interface of one member reproduces it and `crm_mon` on both halves
says whether it took.

## Placement

Moving a resource, giving its placement back, and putting a node in standby.
See D34 in [decisions.md](decisions.md).

These are the only acts in this service that write to a live CIB on purpose, so
what has to be proved on real hardware is twofold: that each one does exactly
the one thing it says, and that the inventory still describes the cluster
afterwards. Every check runs on a converged three node cluster with guests on
it, and the guests are what an operator watches while it happens.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | On a guest deployed with `preferred_host`, `crm configure show` names a `seapath-preferred-<guest>` constraint on that node | The premise of the whole design, read off a real deployment rather than off the `vm_manager` source | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on four guests |
| 2 | **Move** on that guest, then a second one to another node, each launch a run whose first act on the CIB is `crm resource move <guest> <node>` or the ban check 18 describes, and afterwards `crm configure show` names one `cli-prefer-<guest>`, on the last node chosen | The second move replaces the first one's constraint rather than doubling it, which only the real crmsh proves | Pending |
| 3 | With `live_migration` on the guest's image, check 2 leaves the guest running throughout: `virsh list` on both machines, and a ping to the guest, show a migration rather than a stop and a start | What the confirmation promises. A guest under a substation function must not be stopped by a button that said it would not | Pending |
| 4 | Without `live_migration`, check 2 stops the guest on one machine and starts it on the other, and the confirmation had said so | The other half of the same promise | Pending |
| 5 | **Return** on that guest runs `crm resource clear` alone, and `crm configure show` ends with `seapath-preferred-<guest>` in place and no `cli-` constraint | The declared placement is a rule of its own, which a clear has to leave where it is | Pending |
| 6 | On a guest the inventory declares no `preferred_host` for, **Return** runs the clear alone and `crm configure show` names no `cli-prefer` for it afterwards | The other branch of the same act | Pending |
| 7 | On a guest deployed with `pinned_host`, no Move or Return button is drawn and both endpoints refuse with `resource_pinned`, naming the `pin-` constraint | A pinned guest runs there or nowhere, and a clear would not remove that constraint anyway | Pending |
| 8 | **Standby** on a member launches `crm node standby`, `crm_mon` shows the node standby and online, and every resource it held is placed elsewhere | The act with no per resource residue, and the one an operator uses before a reboot | Pending |
| 9 | After check 8, `crm configure show` names no new constraint: a standby leaves nothing behind on any resource | What makes standby the better gesture than a move for showing a cluster place its guests | Pending |
| 10 | During check 8, quorum is unchanged and the node still votes: `corosync-quorumtool` before and after | The confirmation says so, and a wrong claim here is one an operator acts on | Pending |
| 11 | **Bring online** ends the standby, and Pacemaker places what it chooses to place, which may be nothing | A resource with nothing holding it elsewhere staying put is the cluster behaving correctly | Pending |
| 12 | The Move button is absent for a member in standby as a destination, and the endpoint refuses one with `node_in_standby` | Pacemaker places nothing there, so the constraint would hold the guest where it already is | Pending |
| 13 | On a cloned resource, no Move is drawn and the endpoint refuses with `resource_is_cloned` | Only a real cluster carries a clone with the exporter's `clone` label filled in | Pending |
| 14 | The VMs page marks a guest a `cli-prefer` holds on a node its entry does not declare, and leaves a guest held by its `seapath-preferred-` alone unmarked | The only way an override is visible at all: the CIB cannot say who asked for a constraint | Pending |
| 15 | A viewer sees no Move, Return or Standby button, and all four endpoints as a viewer are refused | They write to a live CIB, so they are an operator's act | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox: no such button on the VMs and Cluster pages, and the endpoints answer 403 `permission_denied` |
| 16 | **The acceptance criterion.** After a session of moves and standbys, `disable` then `enable` on the guest through the VMs page restores the declared placement, and `deploy_vms_cluster` from a conventional Ansible control machine reports no change | Placement written here must never outlive a redeployment, or the inventory has stopped describing the cluster | Pending |
| 17 | Every one of these appears in the run history with the machine it ran on, the command line, and the user who launched it | The audit trail is the product claim, and a CIB write with no run behind it would break it | Pending |
| 18 | **Move** of a resource off the node its `seapath-preferred-` names runs `crm resource move` and `crm resource ban` on that node, the resource ends on the node chosen, and **Return** brings it back with no `cli-` constraint left | A `cli-prefer` alone only ties with the infinite rule, and on a tie Pacemaker keeps the resource where it runs: `crm_simulate` on Pacemaker 3.0.0 shows it, and only a real cluster shows the ban breaking it | Pending |

### Result

Check 15 ran on a laptop on 2026-12-25. Check 1 passed on
the `ccv` cluster the same day. Every other one needs a converged
cluster with guests, and checks 3 and 4 need two guests differing only in
`live_migration` so the two costs can be watched side by side.

Check 16 is the one to run last and the one to run twice: once after a move
that was returned, and once after a move that was left in place, because the
second is the state a demonstration actually leaves behind.

## Containers

The Containers page: the quadlets the inventory uploads, the systemd unit each
machine made of them, and the Pacemaker resource where the cluster holds one.
See D33 in [decisions.md](decisions.md).

The reading is new only in what it asks for: the units come out of the
`node_exporter` exposition the CPU pool is already read from, so the first
checks are about the collector actually being there and publishing what the
parser expects. The writing checks are the ones that matter most, because a
declaration written at the wrong scope produces a clean commit, a green run and
a machine quietly missing files.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | On a converged machine, `curl localhost:9100/metrics \| grep node_systemd_unit_state` returns one series per state for the site's quadlet units | The collector has to be enabled and its unit filter has to include those units. Everything on the page rests on this | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 2 | A quadlet the inventory uploads shows `active` on the machines where `systemctl is-active <unit>` says active, and the same start time | The parser against a real collector, unit by unit | Passed on the `ccv` cluster on 2026-12-25: the state on 0.3.265, and on 0.3.267 the start time of the fourteen active workloads, to the second. It needs `--collector.systemd.enable-start-time-metrics` on `node_exporter`, which `deploy_prometheus_exporters` sets since that day |
| 3 | A machine whose `node_exporter` runs without the systemd collector is named as such, and the rest of the page still renders | Only a real exporter proves the difference between "no collector" and "no answer" | Pending |
| 4 | A container declared in the inventory and never converged shows "no unit yet" rather than stopped | The machine has never received the file, and calling it stopped would call it deployed | Pending |
| 5 | On a cluster, a quadlet handed to Pacemaker shows one row, its resource, and the node the cluster placed it on, matching `crm_mon` | The resource is matched on the unit rather than on the resource id | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 6 | Declaring a container on the group the site's `upload_extra_files_upload_files` already sits on appends one entry, and `git diff` on the repository touches those lines alone | The write against a real hand written inventory, which is the case `fidelity` exists for | Passed on a laptop on 2026-12-25 with `tests/golden/adopted-cluster.yaml` and the correction 0.3.266 carries: three lines added, none removed, the comments of the list in place. On 0.3.265 the whole list was written again, and a comment inside it was lost |
| 7 | After 6, `ansible-inventory --list` on the exported repository gives every machine the full list, the site's entries included | **The check that catches the whole class of failure this page could cause.** Ansible replaces a variable rather than merging it | Passed on a laptop on 2026-12-25 with `tests/golden/adopted-cluster.yaml` and ansible-core 2.21.5: each machine has the two entries of the site and the new one, and no other variable moved |
| 8 | Declaring on a scope the machines do not read that variable from is refused, and the message names where they do read it | The refusal is the feature; a real inventory is where the two places differ | Passed on a laptop on 2026-12-25 with `tests/golden/adopted-cluster.yaml`: `node1`, `mons`, `hypervisors` and `cluster_machines` are refused, each naming `all` |
| 9 | Running the prerequisites playbook after a declaration puts the file on the machines, `systemctl daemon-reload` writes the unit, and the page reports it | The end to end path, and the only proof the entry this service wrote is the entry the role wanted | Pending |
| 10 | With `pacemaker` asked for, the workload lands in `cluster_containers`, `deploy_containers_cluster` creates its resource, and the container starts on one member | The declaration the form writes is the smallest workload the role accepts, and only a run proves it | Pending |
| 11 | Start and stop on a Pacemaker container write the target role, and `crm_mon` shows the container stopped and staying stopped | The runtime act against a real cluster | Pending |
| 12 | Start and stop on a systemd container act on the machine named and on no other, checked with `systemctl is-active` on all three | The reason the machine is part of the act | Pending |
| 13 | A quadlet carrying `[Install]` under Pacemaker is flagged, and the machine confirms the conflict: the container comes back at the next boot with the resource stopped | The finding is about what systemd does at boot, which no fake reproduces | Pending |
| 14 | A viewer sees no start or stop button, and both endpoints as a viewer are refused | They reach a live machine, so they are an operator's act | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox: no such button, and both endpoints answer 403 `permission_denied` |
| 15 | Nothing else changed: `seapath_setup_main.yaml` from a conventional control machine reports no change on the machines after a session on this page, and the exported inventory produces the same containers from that machine | **The acceptance criterion.** A container declared here has to be a container that control machine would deploy | Pending |
| 16 | Installing a supplier's delivery archive from the page, then running `deploy_containers_cluster`, starts the workload on one member | The whole path, archive to running pod, against a real delivery and a real cluster. Checked end to end over HTTP against the service with fakes, and by hand on ccv for the role | Pending |
| 17 | Changing a site value of a running workload, running `deploy_containers_cluster`, then Restart, gives the workload the new value | The value reaches the process only through the restart, which is the claim the form makes | Pending |

### Result

Checks 6, 7, 8 and 14 passed on a laptop on 2026-12-25. Checks 1, 2 and
5 passed on the `ccv` cluster the same day. Checks 3 and 4
need a machine running the collection that ships
`deploy_prometheus_exporters` with the systemd collector on; 5, 10 and 11 need
a Pacemaker cluster; 6 to 8 need a site inventory that keeps its upload list on
a group, which the reference file `tests/golden/adopted-cluster.yaml` came
from.

## The version pin on a hand written inventory

The suite pins against fixtures this repository wrote. What it cannot see is a
file a site wrote over a year, where `seapath_webui_image` sits on the group
that holds the hypervisors and every machine repeats it, which is the shape the
first real cluster had. See [D23](decisions.md#d23).

The planner was run offline against a copy of that file, and it produced
exactly five changed lines: the group's tag moved, and the four host lines that
repeated it removed, with no divergence in what any machine resolves. The
checklist below is what remains, on the machines themselves.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Pinning a version on a cluster whose inventory carries the variable on a group produces one commit, whose diff moves the group's tag and removes the host lines | The file is the site's, with its comments, its blank lines and its variables this service never models | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the commit an earlier pin left: one line moved, and there was no host line to remove |
| 2 | `ansible-inventory --list` on the committed file gives every machine the new reference, and gives the guests what it gave them before | The resolver agrees with Ansible on the fixtures, and this is the file that matters | Passed on 2026-12-25 on the commit that pinned 0.3.265 on the `ccv` cluster, read from its exported repository with ansible-core 2.21.5: the four machines have the new reference, and nothing else moved on any of the eleven hosts it lists |
| 3 | The apply that follows replaces the service on all four machines, and each one then reports the pinned version as the one answering | The run reaches the machines over SSH, and the last of them is the one recording the run | Pending |
| 4 | An inventory this service seeded, with the variable on the machine and no group carrying it, is still pinned on the machine | The seed path, which is what a freshly installed node has | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes: one line changed, on the machine |
| 5 | After an update to a version whose `seapath_webui` role changed, the Deployment page and the version button offer one more apply, and offer nothing once it has run | The unit the old version writes for the new one, and the restart between the two runs | Pending |

### Result

Checks 1, 2 and 4 passed on 2026-12-25.

## Response headers

The tests assert what the header says. A browser is the only thing that acts on
it, so what the suite cannot see is a page that renders and then does nothing
because the policy blocked the script that fills it. See
[D35](decisions.md#d35).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Each of the fourteen pages loads with an empty browser console, no CSP violation reported, and no flash of the wrong palette | Only a browser enforces the policy, and the theme script is one of the two the nonce exists for | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 2 | The console opens, the terminal renders its grid, and it takes keystrokes | xterm builds a style element at run time, which is what `'unsafe-inline'` on `style-src` is there for | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 3 | A run's progress keeps arriving while it plays, and the terminal stays connected, on Firefox and on Chromium | `connect-src` covers an `EventSource` and a WebSocket, and the two engines have read `'self'` differently for a ws: URL | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 4 | Signing out and back in leaves no page blank | The nonce is new on every response, so a document served with a stale one would be silently inert | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 5 | On a browser that has already visited another node, the certificate warning of a fresh node is still a click the operator can accept | The decision to send no HSTS, visible only against a real self signed certificate | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome: two clicks |
| 6 | `/api/v1/docs` renders on a laptop with a route to the internet | The one path allowed a CDN, and the check that the exception is still needed | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 7 | `curl -ksI https://<node>:8006/` shows the policy, `nosniff`, `DENY`, `no-referrer`, and no `Strict-Transport-Security` | The headers as the machine actually serves them, past uvicorn and any proxy in front | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, with a `GET`: `-I` sends a `HEAD`, which the service answers with 405 and the same headers |

### Result

Checks 1 to 6 passed on a laptop on 2026-12-25. Check 7 passed
on the `ccv` cluster the same day.

## The scope of a run

The suite asserts the command line, against fakes. What no fake answers is what
Ansible does with `--limit all:!VMs` on a real inventory: whether the guests are
really left out of the plays that reach into them, and whether the roles that
loop over `groups['VMs']` still see every guest. See [D39](decisions.md#d39).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | `seapath_setup_main` on a site whose guests are not SEAPATH machines converges the machines and reaches no guest, where it used to die on the first guest that refused a connection | The failure being fixed is an SSH connection to a machine nobody prepared for Ansible | Pending |
| 2 | The run's `PLAY RECAP` lists the machines and none of the guests, and the command line in the run view carries `--limit all:!VMs` | The recap is Ansible's own account of what it played | Pending |
| 3 | `deploy_vms_standalone` under the default scope still creates, defines and starts every guest the inventory declares | The claim that a limit narrows the plays and leaves `groups['VMs']` alone, which only a real run proves | Pending |
| 4 | A run narrowed to one machine of a cluster converges that machine and leaves the others untouched, `crm status` unchanged on them | What a narrowed convergence does to a live cluster | Pending |
| 5 | A run narrowed to one guest that *is* a SEAPATH machine converges it, from a `VMs` entry that the default scope leaves out | The escape hatch the default needs, over a real SSH path to a guest | Pending |
| 6 | On a node whose neighbour is down, narrowing to this node produces a run that is offered and succeeds | `peer_reachable` following the scope, against a machine that really does not answer | Pending |
| 7 | Exporting the inventory and running the same playbooks from a control machine with the same `--limit` reports no change | Point 5 of the definition of done, on the scope this service now chooses | Pending |

### Result

Not yet run.

## The latency inside a guest

Every part of this runs against fakes here: the catalogue entry, the refusal of
a launch that names no guest, the `--limit`, and the parsing of a histogram whose
host name is a guest's. What no fake answers is whether the measurement happens
at all, which is an SSH connection into a VM, `sudo`, `rt-tests` and a real
`cyclictest` inside a guest whose vCPUs are pinned by `seapath-alloc`. See
[D41](decisions.md#d41).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | A guest carrying an `ansible_host`, this node's key in its own account and `rt-tests` installed is offered on the Guest latency panel, and a guest carrying none of it is not | The reading of a real inventory against a real guest an operator prepared | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: the four guests with an address are offered and the ten others are not |
| 2 | The run reaches the guest, `cyclictest` runs inside it and the histogram comes back named after the guest | The SSH path into a VM, `become` in the guest, and the role's `fetch` from it | Pending |
| 3 | The guest figure is worse than the machine figure taken under the same inventory commit, and the difference is stable across two runs | The number itself, which is the whole point and which no fake produces | Pending |
| 4 | The application in the guest is visibly disturbed while the measurement runs, as the confirmation says | What the measuring threads do to the guest's own real time threads | Pending |
| 5 | A guest with no `rt-tests` fails at the role's own check, naming the package, rather than with a traceback | The upstream role's guard, on a guest that really lacks the package | Pending |
| 6 | The public key the panel copies, pasted into the guest's `authorized_keys`, is enough for the run: nothing else was needed | The trust into a guest, which this service deliberately does not install | Pending |
| 7 | The same playbook run from a control machine with the same `--limit` measures the same guest and reports the same shape of result | Point 5 of the definition of done, on the one entry that reaches into a guest | Pending |

### Result

Check 1 passed on the `ccv` cluster on 2026-12-25.

## The run watched over the page that launched it

Everything here is reachable against the fakes: the window opens, the stream
draws, the panels underneath are read again. What a fake never produces is the
thing the change exists for, an operator standing in a page while a real
convergence runs against real machines, and the failure modes belong to a run
that lasts minutes rather than milliseconds. See [D43](decisions.md#d43).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Starting a guest from the VMs page opens the window over that page, the log fills as the run goes, and the table behind it is still the one the operator was reading | The whole gesture, over a run that takes long enough to watch | Pending |
| 2 | Closing the window leaves the run going: the Runs page shows it finishing, with the events that arrived after the window was shut | A run long enough that closing it happens in the middle of one | Pending |
| 3 | When the run ends with the window open, the panel underneath shows the new state without a navigation or a reload | The reading, against machines that really changed | Pending |
| 4 | A `seapath_setup_main` that reboots this node ends the window's stream without a final state, and the Runs page reports `interrupted` | The connection dying under the window, which only a real reboot does | Pending |
| 5 | Cancelling from the window stops the run, and the record says `cancelled` | A process that is really running under `ansible-runner` | Passed on the `ccv` cluster on 2026-12-25, 0.3.269: a run on four machines stopped five seconds after the request, with no process left behind and no change made |
| 6 | A measurement launched from the Real time page lands in the measurement list when its window reports the end, without leaving the page | The run and the file it fetches back | Pending |
| 7 | Clicking beside any window of this UI shuts it, and selecting text inside one and releasing the button outside it does not | Pointer behaviour, in a real browser | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |

### Result

Check 7 passed on a laptop on 2026-12-25, and check 5 on the `ccv` cluster the
same day. The others need a real run.

## A navigation inside a release

Every assertion here is about what a browser does with a header, a cached file
and a first paint, and the suite can only check what the service sends. See
[D44](decisions.md#d44).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | With the network panel open, clicking through the fourteen tabs after the first page shows one request per navigation, the document, and none for the stylesheet or any script | Only a browser decides to honour `immutable`, and only it shows what a navigation really asked for | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox. Chrome asks for the icon again on each page while the certificate is one the operator clicked through |
| 2 | Neither switch in the bar moves when tabs are changed, with the automatic reading on and the palette set against what the system says | The flicker is a paint, and a paint is the one thing a test client has none of | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 3 | The name, the mode and the identity are on screen in the first paint of every page, with no placeholder passing through | Same reason: what the operator sees before the scripts run | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 4 | A forced reload, Ctrl+Shift+R, still fetches the current release's stylesheet and scripts | A cache override is a browser gesture | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome |
| 5 | After pinning and applying a new version of this service, the first page of the new release loads the new assets, and no page is half from one version and half from the other | The case the stamp exists for, over a real upgrade in place, and the one that cost an afternoon once | Pending |
| 6 | A rename or a cluster join applied from this node shows in the bar of the Node page without a navigation | A run that really changes the machine's identity | Pending |
| 7 | A session left to expire with a page open sends the next reading to the sign in page rather than a banner | A session TTL passing in a real browser, with the cookie it was given | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox, with a session of 14 seconds |

### Result

Checks 1 to 4 and 7 passed on a laptop on 2026-12-25.

## The cost of answering a page

Every number in D45 was measured against the fakes, on a laptop, with one machine
in the inventory. What a real substation cluster does with it is what is left to
see, and the parts that matter are the ones a fake cannot have: three machines
answering over the administration network, and one of them switched off.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | The Cluster, VMs, Containers and Real time pages draw in well under a second on a three node cluster, from a browser on the administration network | The fan out over a real network, and `node_exporter` reading a real `/proc` on a machine whose CPUs belong to its guests | Pending |
| 2 | With one node switched off, those pages still draw, name the machine that did not answer, and pay its timeout once per page rather than once per panel | The timeout is the expensive case, and only a machine that is really off produces it | Pending |
| 3 | The reread control on a panel reaches the machines: switch a resource off through `crm` on a member and the panel shows it on the next press | A cluster whose state changes behind the service | Pending |
| 4 | The automatic reading, on for ten minutes on the Cluster page, shows a failover within one period of it happening | Same, over a real failover | Pending |
| 5 | `git log` on the inventory repository after an hour of use shows exactly the commits the operator made, and `git fsck` is clean | The commit hash is read out of `.git` now rather than by running git, and a repository on a real node has been gc'd, pushed to and pulled from | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, over 1259 commits |
| 6 | An inventory whose branch git has packed, and one left on a detached HEAD by hand, both still show their commit on every panel | `git gc` on a repository with real history, and an operator working in it on the node | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes: after `git gc` and `git pack-refs --all`, then on a detached HEAD, the eight readings that carry a commit all named the right one |
| 7 | Uploading a file the inventory names clears the warning that it is missing, on the next reading of the Inventory page | The scan is the part of a reading that is deliberately not kept, and this is what it is not kept for | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes |
| 8 | `top` during a minute of navigation shows this service staying inside its `CPUQuota` on the housekeeping CPUs, with the real time guests untouched | The whole point of the change, measurable only where the guests are real | Passed on the `ccv` cluster on 2026-12-25, 0.3.267: an eighth of a CPU on average over 75 seconds, on the housekeeping CPUs. 0.3.265 was stopped by its quota in two periods out of three ([D85](decisions.md#d85)) |
| 9 | With the Usage page open and an operator going from page to page, `nr_throttled` of the unit's `cpu.stat` stays under one period in ten, and the readings of the recorder are five seconds apart | The cost on the CPUs of a real hypervisor, where the readings had drifted to 6.4 seconds | Passed on the `ccv` cluster on 2026-12-25, 0.3.267: 23 periods out of 317, and readings 5.2 seconds apart |
| 10 | A complete `seapath_setup_main` ends with `oom_kill` at 0 in the unit's `memory.events`, and its `memory.peak` well under the 3 GB of `MemoryMax` | The Ceph and high availability roles, which the measurement of [D86](decisions.md#d86) did not reach | Pending |

### Result

Checks 6 and 7 passed on a laptop on 2026-12-25. Checks 5, 8 and 9 passed
on the `ccv` cluster the same day. The others need machines.

## Moving between the tabs

The numbers in D46 were measured in a headless browser against the fakes, with
80 ms of added latency standing in for an ssh tunnel. What a real deployment adds
is a service answering over a real network, machines that take their time, and an
operator who knows what the pages should say.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Moving between the tabs on a real node shows each page's table straight away after the first visit, with the line saying what it is and how old | The wait this change exists to remove, over the link the operator actually uses | Pending |
| 2 | The line disappears within a second or two on a healthy cluster, and the table it leaves is the current one | The reading behind the kept answer, against machines that really answer | Pending |
| 3 | With one node switched off, a page still draws at once from what was kept, and the reading that follows names the machine that did not answer | The timeout is what makes the kept answer worth having, and only a machine that is really off produces it | Pending |
| 4 | While the line is up, the row controls are dead: starting a guest, migrating a resource, applying a playbook cannot be clicked until the reading lands | The rule the whole design rests on, checked with a pointer rather than by reading the code | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox, on the VMs, Cluster and Deployment pages. The Containers page has no row on the fakes |
| 5 | A guest migrated from another machine shows on the next visit to the VMs page, rather than the position it was in when this browser last looked | What the kept answer must never hide: the reading behind it is what is finally on screen | Pending |
| 6 | Signing out and back in as another operator shows nothing of what the first was reading | `sessionStorage` is cleared on the way out | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 7 | Two nodes open in two tabs through two ssh tunnels never show each other's tables | One origin, two nodes, which is the case the per node key exists for | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox: two services answering in turn at one address, with no table of the first drawn on the second and both sessions kept |
| 8 | After applying a new version of this service, the first page of the new release draws correctly, and no panel is drawn from what the previous release kept | The per release key, over a real upgrade in place | Pending |
| 9 | The Inventory page opens the file for editing as it always did, with no kept copy of the text | An editor drawn from a kept copy is how somebody saves over a change they never saw | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox. The browser keeps the parsed reading, the list of files and the history, and the editor is empty until the file is read |
| 10 | While the Inventory page shows a kept folder, Add files, New file and Commit cannot be clicked, and the tree can still be browsed | The rule and its exception on the one page whose acts are buttons rather than rows | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 11 | The Node page says the age of what it shows until its own reading replaces it, and the console still opens while the line is up | Its one control is a shell on this machine, which depends on no reading | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |

### Result

Checks 4, 6, 7, 9, 10 and 11 passed on a laptop on 2026-12-25. The others need
machines.

## The Runs page

What D47 fixed was found in an operator's own network panel, on a node reached
through an ssh tunnel, and the numbers below were then reproduced against the
fakes. What is left to check is the half a fake history cannot have: a run that
is still going while the page is open.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Opening the Runs page on a node with a real history draws it at once and asks for the history once, checked in the network panel | The count is the whole of the fix, and it is read where the defect was found | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: one request for the history |
| 2 | A run launched from another page, watched to its end in the window over that page, shows its final state in the Runs list without the page being loaded again | The list is read again exactly when a run ends under the page | Pending |
| 3 | Opening the Runs page while a run is going shows the stream live, and the row's badge turns to its final state when it ends | The one case where reading the record and the list again is right | Pending |
| 4 | The log of a commissioning run is still complete on `GET /runs/{id}` and in the download, with every task duration | The list carries less now, and the run's own record must carry everything it did | Pending |
| 5 | An automation client that lists runs gets what it needs from the summary, or says which field it lost | A surface change, checked against whatever a site actually scripts | Pending |
| 6 | The tab shows the mark rather than a blank square, and `/favicon.ico` is no longer requested | A browser's own behaviour, and a proxy in front of the service answered that request with eighty kilobytes | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |
| 7 | On a node with a long history, the Runs and Real time pages answer as quickly as on a fresh one | `limit` bounds the reading now, and only a real year of commissioning says whether anything else grows with it | Pending |
| 8 | The Node page no longer reads itself on its own, and its control and the switch in the bar do read it | It used to poll every five seconds, which is what an operator on a slow link notices first | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox |

### Result

Checks 6 and 8 passed on a laptop on 2026-12-25, and check 1 on the
`ccv` cluster the same day.

## A guest seeded with cloud-init

The precondition is exercised against fakes on both of its sides, and so is the
sentence each one prints. What no fake answers is whether the seed this
container builds is a disk a guest boots from: `cloud-localds` writing a
filesystem, libvirt attaching it, and cloud-init inside the guest finding it by
its label and applying it. See [D48](decisions.md#d48).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | A guest whose entry carries a `cloud_init` mapping is created with the seed attached, and comes up with the hostname and the address the entry gives it | The whole path, from `cloud-localds` in this container to netplan inside the guest | Pending |
| 2 | The qcow2 it was created from carries no address of its own: two guests are created from one image, at two addresses | The claim the feature exists for, which only a second guest demonstrates | Pending |
| 3 | `cloud-localds` runs in the container as it ships, with no extra package installed by hand | Whether `cloud-image-utils` and what it pulls are enough on this base image | Pending |
| 4 | An image whose collection has no `cloud_init_seed` role refuses the deployment with the sentence that says the guest would be created unseeded | A collection built from a branch without the upstream support | Pending |
| 5 | The seed's files left under `/tmp` in the container, and the run's artefacts on the node, are read afterwards to see what of the mapping they kept | Never log a secret, held against a real run rather than against a fake's events | Pending |
| 6 | The same inventory, exported and run from a control machine carrying `cloud-image-utils`, creates the same guest and reports no change | Point 5 of the definition of done, on the one thing this container builds | Pending |
| 7 | A guest added with a bridge, an address and a gateway comes up on that address, reachable from this node over SSH once its key is in the guest | The three variables one form section writes, against a real bridge and a real image | Pending |
| 8 | The MAC the form reports is the MAC `virsh dumpxml` shows on the domain, and the one the guest's own interface carries | The YAML 1.1 trap, end to end: a number here would show as a MAC nobody typed | Pending |
| 9 | A guest added with DHCP gets a lease, and its entry carries no `ansible_host` | The one case where the address is not knowable when the entry is written | Pending |
| 10 | Two guests created from one uploaded image answer on two addresses with two hostnames | The claim the whole feature exists for | Pending |
| 11 | A guest added with the log in option accepts `ssh ansible@<address>` from this container with this node's key, once its host key is accepted, and the account's sudo rights are still the image's | cloud-init applying `users` to an account the image already created, which no fake runs | Pending |
| 12 | The latency measurement runs inside that guest with nothing pasted by hand, and no `debian` account exists in it | The loop D41 left open, closed on a real guest | Pending |
| 13 | A second guest added by picking the image and the template already on the node transfers nothing, and deploys from the same bytes as the first | The lists read from a real folder, and a deployment that copies a held artefact rather than an upload | Pending |
| 14 | A guest added with a plain `.xml` and an address, no bridge and no MAC, is declared with the MAC its XML carries, and on a standalone machine its entry names the file as `vm_template` and deploys | The case first refused on a real machine, then the standalone role actually defining a domain from a template with no `{{ }}` | Pending |
| 15 | A guest from an XML whose one interface has no `<mac>` comes up on its address, the seed having matched `e*` | netplan inside a real image, and whatever the image names its interface | Pending |
| 16 | The image lists `templates/vm/guest.xml.j2` in the installed collection, the VMs page offers it, and two guests declared with it and one bridge get two MACs and two addresses | The restore in the `Dockerfile`, and the template rendered by the real role | Pending |
| 17 | A guest declared on one node with a site key uploaded, from an image built without that key, is measured from another node of the cluster, and its `authorized_keys` holds both lines | The site key reaching the guest through the seed alone, and a run from a node that never declared the guest | Pending |
| 18 | Adding a guest from the VMs page ends with a `vms: forget how <name> was created` commit authored by the operator, naming the run, and the entry keeps `ansible_host`, `ansible_user`, `ansible_ssh_common_args` and `bridges` | The exporters reporting a domain created seconds earlier, within the delays D50 waits | Pending |
| 19 | A deployment run that fails on one guest forgets the others it created and leaves the failed one's recipe, and the next run creates it | A partial run on real machines, which no fake event stream produces | Pending |
| 20 | Deleting the files of that guest, from the mark beside its name, removes the uploaded image from the artefacts and a brought XML with a commit, the guest keeps running, and after a reboot of its node it still starts | The guest's disk living in Ceph or the libvirt pool, independent of the file it was imported from | Pending |
| 21 | The inventory exported after 18 and 20, run from a conventional control machine, reports no change on the guest | Point 5 of the definition of done, against lines this service removed | Pending |

### Result

Not yet run.

## A console on another machine or in a guest

The suite asserts the command line and every refusal against a fake terminal.
What it cannot show is that a real sshd on a peer and in a guest hands the
console a terminal for the keys it offers. See [D51](decisions.md#d51).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | From this node, the console's ssh command line, run as root with the service's keys and `known_hosts`, allocates a terminal on a peer reached with the site key | The site key's line on a peer is the ISO's, and its options decide whether `pty` survives | Passed on ccv1 on 2026-09-15: `tty` answered `/dev/pts/2` on ccv2, and the site key line carries no option |
| 2 | The same command line allocates a terminal in a guest reached with this node's key through its seed, at the address a run recorded a key for | The seed's line in a real guest | Passed on ccv1 on 2026-09-15: `tty` answered `/dev/pts/0` in debian13c1 at 10.132.159.212 |
| 3 | The node page lists every machine and addressed guest, and a console opened on a peer from it prompts as `ansible` on that peer, `hostname` answering its name | The whole path through the websocket, from the container's network namespace | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 4 | The VMs page offers **Console** on a guest whose key is recorded, and the shell it opens is inside that guest | | Pending |
| 5 | A machine whose host key was never accepted is listed disabled, and a websocket opened on it by hand refuses with `host_key_unknown` without any ssh in the journal | Strict host keys against the real file the startup writes | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 6 | The journal line of each console names the inventory entry and its address | The audit trail, read where an operator reads it | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |

### Result

Checks 1 and 2 ran against the demo cluster before the code was written, since
their answer decided whether the feature needed a change to the trust. It did
not.

## A guest's serial console

The suite asserts the command, its quoting and where it is sent. What it cannot
show is `vm_manager` finding the hypervisor and libvirt handing over the serial
port. See [D52](decisions.md#d52).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | `sudo -n /bin/sh -c 'exec vm-mgr console <guest>'`, run over the console's ssh command line on a hypervisor that does not host the guest, attaches to it | Pacemaker's location, `libvirtadmin`'s trust and libvirt's console, end to end | Passed on ccv1 on 2026-09-15: through node2, "Connected to domain 'debian13c1'", which runs on node3 |
| 2 | **Serial console** on the VMs page shows the guest's login prompt after `Enter`, and a login works | The websocket, the pty and a real serial port together | Pending |
| 3 | **Detach** ends the session with the panel saying so, and Reconnect opens a new one straight away | `Ctrl+]` reaching `virsh` through xterm.js and ssh, and libvirt releasing the console | Pending |
| 4 | A second browser opening the same guest's serial console gets libvirt's refusal in the terminal, and the first session is untouched | The one session per domain libvirt enforces | Pending |
| 5 | A standalone machine's guest opens its serial console from that machine, with `virsh console` | `vm-mgr console` failed there on ccvadmin, asking `crm_mon` for a cluster: the bindings the ISO installs put `vm_manager` in its cluster mode | Pending |
| 6 | A guest declared with a root password answers `root` and that password at its serial console | cloud-init reading `hashed_passwd`, the hash computed here rather than by `mkpasswd`, and agetty letting root in on the serial line. The suite asserts the hash against the algorithm's published vectors and can assert nothing about the guest that boots with it | Pending |
| 6b | After that deployment, `git log -p` on the inventory and the working tree both hold no `$6$` string, and the run's own copy of the inventory holds none either once the run has ended | The hash living in the run's staged copy alone, and being wiped from it. The property the whole design is for, and the one a test on a laptop can only half prove | Pending |
| 7 | The same guest still refuses a password over SSH, and the `ansible` account still gets in by key | `ssh_pwauth` left as the image set it, which is what says this password reaches the console alone | Pending |

## A standalone guest's domain and pinning profile

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | The XML window of a standalone guest on ccvadmin opens with the domain `virsh dumpxml --inactive` prints there | The `sudo` rule, `virsh` and the SSH path together | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, byte for byte |
| 2 | An edited `<vcpu>` saved with "Apply and restart" is one run that defines the domain, shuts the guest down, and starts it with the new count, which `virsh dumpxml` then shows | `community.libvirt.virt define` over a domain that exists, and libvirt applying it at the start the same run makes | Pending |
| 3 | Saved with "Apply at its next start", the run defines the domain and leaves the guest running; closing the run window mid run changes nothing about it | The run going on without anybody watching | Pending |
| 4 | On a guest that ignores ACPI, the restart is forced off after two minutes and started, and the run succeeds; the same guest stopped from the VM page is forced off the same way | The `until` on `command: status`, `ignore_errors` and `destroyed` against a real guest | Pending |
| 5 | A pinning profile saved with "Apply and restart" is one commit and one run that writes `/etc/seapath/alloc.d/<guest>.yaml` and restarts the guest, and its vCPUs then sit where the profile says | The value read from `hostvars` in the staged inventory, the seapath-alloc hook and the CPU pool together | Pending |
| 6 | Exporting the inventory after step 5 and running `deploy_vms_standalone` from a control machine changes nothing | The acceptance criterion: the file the play writes is the one the role writes from the same entry | Pending |

## A guest's graphic console

The suite runs the relay itself against a `virsh` printing what libvirt prints
and a TCP server in place of QEMU's display, and the whole websocket against a
fake VNC server that noVNC draws. What it cannot show is `sudo`, `virsh` and
QEMU on a hardened hypervisor, and a real guest's screen. See
[D62](decisions.md#d62).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | On a hypervisor, the console's ssh command line with `-T` and `graphic_command(<guest>)` answers `RFB 003.008` for a guest whose domain has a VNC display | `python3`, `sudo -n /bin/sh` and `virsh domdisplay` on the hardened machine, with forwarding off | Passed on the demo cluster on 2026-09-19: the websocket for PORUN, a guest defined by hand with SPICE and VNC, answered `RFB 003.008` through node2 |
| 2 | **Graphic console** on the VMs page shows a Windows guest's login screen, **Ctrl+Alt+Del** reaches it, and a password typed on an AZERTY keyboard is accepted | QEMU's extended key events and the guest's own layout | Pending |
| 3 | The pointer follows the mouse with no offset, at fit and at actual size | The USB tablet the template adds | Pending |
| 4 | A cluster guest opens from a member that does not run it, and after a migration Reconnect opens it on its new host | Pacemaker's location read through the exporter | Pending |
| 5 | A cluster guest whose XML in Ceph has a VNC display shows the button and one with SPICE alone does not; a guest given the display but not yet restarted closes with virsh's reason | The `xml` metadata `vm_manager` wrote, and `virsh domdisplay` on a domain with no VNC | Pending |
| 6 | Left untouched, the panel closes after the idle timeout, and moving the mouse over it keeps it open | noVNC's own update requests not counted as input | Pending |


## Backup and restore

The suite asserts the seven settings, every refusal, the exact command line of
each act and the parsing of the listing, all against fakes. What it cannot show
is the scripts themselves running under `ansible-runner` on a real cluster with
a real backup server behind it. See [D53](decisions.md#d53).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | With the seven settings committed, **Back up everything** ends green, and the backup server holds a directory named for the minute it started, with a qcow2 per image and the libvirt XML and metadata of each guest | `rbd sparsify`, `rbd snap purge`, `qemu-img convert` and rsync end to end, over root's own trust to the backup server | Pending |
| 2 | The guests stay up throughout, and the Cluster page reports no resource having moved | The claim the confirmation makes about a live substation | Pending |
| 3 | The `read -r` each script pauses on is answered by the play rather than hanging the run, and the run's log shows the script having gone past it | A task's standard input against a script that reads from it. The suite asserts the `stdin` value and nothing about what bash does with it | Pending |
| 4 | **Back up the changes** afterwards writes `.diff` files into that same directory and pushes them, and a guest whose disk was added since the full backup is skipped with the warning in the log | The snapshot each diff is taken against, which only a real pool has | Pending |
| 5 | **Show the backups** answers in a second or two and shows what check 1 and check 4 wrote, with the two dates the guest can be restored to | The one POSIX shell command against a real backup server's shell, over two real SSH hops | Pending |
| 5b | With the backup server unreachable, or its host key never accepted on that member, the panel says what ssh answered within about ten seconds rather than waiting | `BatchMode` and `ConnectTimeout` on the second hop. The first version had neither and sat there with the cluster's run lock held, which is the defect this checks has gone | Pending |
| 6 | The estimate on the page is at or above what check 1 actually transferred, and within a reasonable margin of it | `rbd du` read here against what a qcow2 export weighs. It is a ceiling by construction, so a figure below what was transferred is a defect and a figure far above it on a snapshot heavy pool is the bound being loose | Pending |
| 7 | **Restore** on a guest, to the incremental date, ends green, and the guest comes back running with the data it had at that date | `vm-mgr create --force`, the diffs replayed in order, and the metadata put back | Pending |
| 8 | After the restore, `rbd image-meta list` on the guest's image carries the keys the backup saved, and the Pacemaker resource is back with the placement its metadata declares | The restore of the metadata, which is what makes a restored guest the guest it was | Pending |
| 9 | A member whose root account has no trust to the backup server fails the run on its first task with ssh's own message | The trust this service neither holds nor installs | Pending |
| 10 | Exporting the inventory and running the same playbooks from a conventional control machine reports no change on any machine | The acceptance criterion, against the seven variables this page writes | Pending |
| 11 | On a machine whose `/etc/backup-restore.conf` the menu had filled, the Settings form opens with those seven values already in it, and the page names any that differ from the inventory | The file as a real site left it, against a parser held only against written fixtures | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: the one value that differs is named |
| 12 | After committing them, a convergence renders `/etc/backup-restore.conf` on **every** member from the inventory, and `backup-restore.sh` on each machine shows those values in its settings menu | The role's template landing on machines nobody is looking at, which is the half this service cannot do by itself | Pending |
| 13 | On a site that sets none of the seven, the same convergence leaves `/etc/backup-restore.conf` exactly as it was | The compatibility guard, against a file the role has been touching for two years | Pending |
| 14 | **Measure it** on a real pool answers in about the time `rbd du` of the selected images takes at the member's shell, and the figure is close to what check 1 transferred | `rbd ls` and `rbd du` per image over SSH on a real member. The first cluster this met timed out at ten seconds, which moved it behind a button, and then took a minute from the container's half CPU, which moved it to the member | Pending |
| 15 | On a pool whose guests were snapshotted by last night's backup, no selected guest is reported at `0 B`, and a guest whose image reads thirty gigabytes is reported near thirty rather than near nothing | The deltas `rbd du` answers, which only a pool carrying snapshots produces. The first pool this met reported three of three guests at a few hundred megabytes | Pending |

### Result

Check 11 passed on the `ccv` cluster on 2026-12-25. The others need a backup to
be made.

## Updating the machine serving the page

The suite asserts the refusals and the record of a run that ends with the
reboot of this machine, against fakes. What it cannot show is `system_check`
finishing the update on a real machine once the controller is gone. See
[D60](decisions.md#d60).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | On a cluster member, ticking this machine alone and updating it with a new kernel takes the page away only after the run has ended, and once the page is back the Runs page shows that run as a success | The container going down with the machine it updates | Pending |
| 2 | On that machine after the reboot, `uname -r` is the new kernel, `lvs vg1` has no `root-snap`, `grub-editenv /boot/efi/bootcountenv list` says `bootcount=disabled`, `/etc/grub.d/01_password` is back and `/boot/efi/seapath_update` is empty | `system_check` doing at boot what the controller used to do | Pending |
| 3 | `crm_mon -1` shows the member online, and `ceph osd dump \| grep flags` has no `noout`, with `journalctl -b -t system_check` naming both | Pacemaker and Ceph answering a unit that runs early in the boot | Pending |
| 4 | A check run afterwards shows the machine on its new kernel with nothing left undone | The check reading the counter and the ESP of a real machine | Pending |
| 5 | Ticking this machine with the others updates them all in one run, this machine last, and the Deployment page refuses it beside another, naming the one to update first | The order over the page, see [D77](decisions.md#d77) | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox, with the run played by a fake: the confirmation names this machine last, the generated play imports the playbook for the others and then for this one, and the Deployment page refuses |
| 6 | A standalone machine updates itself from its own page, with the same checks as 2 | The case D59 could not serve at all | Pending |
| 7 | An update whose check shows no kernel package, on this machine and on another member, ends in success without a reboot: `uptime` unchanged, no `root-snap`, the member online, no `noout`, `/boot/efi/seapath_update` absent | The decision reading a real simulation, see [D61](decisions.md#d61) | Pending |
| 8 | An update of this machine that brings a kernel ends the run in success, the table shows it with "reboots into" its new kernel, and the machine reboots about fifteen seconds later, with the same checks as 2 afterwards | The scheduled reboot outliving the run, see [D61](decisions.md#d61) | Pending |
| 9 | Once the page is back after 8, the row of this machine shows the new kernel with nothing pending, and no "check again" | The kernel read off `/proc` against the reading taken before the reboot | Pending |

### Result

Check 5 ran on a laptop on 2026-12-25. The others need a real update.

## The cluster's journal

The suite asserts the refusals, the command and the merge against fakes, and no
fake can show what a real `systemd` writes. Two halves of this were checked
against a three node SEAPATH cluster while the feature was written, and they
are recorded here as done because the numbers in [D63](decisions.md#d63) come
from them: the commands this builds run on a real machine and return what is
expected of them, and the parser read 600 entries of three real journals with
nothing it could not read. What remains is the service doing it from inside its
own container, which is where the trust and the addresses are real.

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Each scope returns entries from every member, and the table interleaves the three machines by time | The journal of a machine that has been running, and clocks held by PTP | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 2 | The reading goes out over the administration address and is not refused by `from=` in `authorized_keys` | The restriction the trust writes, which no fake enforces | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 3 | A member that is powered off is named in the page with its reason, while the other two are drawn | An `ssh` that reaches nothing, against its `ConnectTimeout` | Pending |
| 4 | A pattern carrying a quote, a dollar and a semicolon matches nothing and runs nothing on the far end | The two shells the command crosses | Done, on `ccv2`: the pattern reached `journalctl` whole and exited 1 |
| 5 | `sudo -n /bin/sh -c` reaches the journal on a machine where the `ansible` account is in neither `adm` nor `systemd-journal` | The sudoers rule the ISO grants, which D62 and D63 both rest on | Done, on `ccv2` |
| 6 | A line `systemd` wrote about a unit is labelled with that unit rather than with `init.scope` | Only a real `systemd` sets `UNIT` beside `_SYSTEMD_UNIT` | Done: verified on a real node shutdown on `ccv1` |
| 7 | The whole reading of a three node cluster is under half a second | The machines, the network and a journal of real size | Done: 417 ms for three machines, 600 entries, on a 517 MB journal |
| 8 | From the VMs page, a guest's link opens the journal narrowed to it; from a run, the link opens the window that run occupied on the machines it was aimed at | The links against a real inventory and a real run | Passed on the `ccv` cluster on 2026-12-25, 0.3.265 |
| 9 | A viewer reads the page, and raising `SEAPATH_WEBUI_LOGS_MIN_ROLE` takes it away from them | The setting on a running service | Passed on a laptop on 2026-12-25, 0.3.265 on its fakes, in Chrome and Firefox. The tab stays, and the page says the role it needs |

### Result

Partly run, on the `ccv` cluster, 2026-09-20. Checks 4 to 7 passed against the
real machines, by generating the commands from this code and running them over
the trust the node already holds. Check 9 passed on a laptop on
2026-12-25. Checks 1, 2
and 8 passed on the `ccv` cluster the same day, and check 3 is left.

## Usage

The parsers are held against expositions recorded on the demo cluster on
2026-09-23, from `ccv-admin` and `ccv1`, and the page was drawn against the
fakes, which advance those recordings at the pace they had since boot. What no
fake shows is a rate: two real readings five seconds apart, taken through the
metrics proxy by the recorder in the service's container. See [D67](decisions.md#d67).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | Each machine of the cluster has a tab, and the three exporters of each answer through its metrics proxy, `podman_exporter` included | The proxy's paths and its certificate, on a machine that serves nothing else | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on the four machines |
| 2 | The CPU a guest is drawn with agrees with `virsh domstats --cpu-total` taken twice over the same interval, and a container's with `podman stats` | Real counters, divided by a real interval | Passed on the `ccv` cluster on 2026-12-25, 0.3.265: seven guests within a twentieth of a CPU of `virsh domstats`, and a container within one point of `podman stats` |
| 3 | The housekeeping and isolated percentages agree with `mpstat -P ALL 5` on the same CPUs | The machine's own clock against the one the page divides by | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on three machines, within a tenth of a CPU |
| 4 | The network band agrees with `sar -n DEV 5` summed over the physical ports, and a team or bridge over them is not counted twice | The `addr_assign_type` of real ports, teams and bridges | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, on two machines carrying traffic, within a few percent over ten seconds |
| 5 | A guest started again during the window leaves one gap in its band and resumes, with no spike | A counter that really resets | Pending |
| 6 | A tab switched away for two minutes finds the charts whole on its return, and fifteen minutes after the last page was closed the service stops reading the exporters | The recorder's thread against real time, and the exporters' own logs | Pending |

### Result

Checks 1 to 4 passed on the `ccv` cluster on 2026-12-25.

## Growing the RBD image of a container workload

The service writes `rbd.size` and launches `deploy_containers_cluster` limited
to the workload; the tests hold the commit, the run and every refusal against
the fakes. What they cannot show is the role doing it on Ceph, with the
workload running. See [D78](decisions.md#d78).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | The Containers page shows under a running workload its entry's size and how full `/mnt/rbd/<name>` is, matching `df -B1` on the node running it | node_exporter's reading of a real RBD mount | Passed on the `ccv` cluster on 2026-12-25, 0.3.265, byte for byte on fourteen workloads |
| 2 | Grow from 1G to 2G, the workload running: `rbd info` says 2 GiB, `df` on its node about 2 GiB, the workload never restarted (`crm_mon` fail count and `systemctl show -p ActiveEnterTimestamp` unchanged) | `rbd resize` and an online `resize2fs` under a running container | Pending |
| 3 | Grow a stopped workload, then start it: the run says it found no mount, and the filesystem is 2 GiB once it starts on any member | `seapath-rbd-mount` growing the filesystem at mount | Pending |
| 4 | An entry made smaller by hand stops the run for that workload with the role's message, the image untouched | The role's refusal, before anything changes | Pending |
| 5 | The inventory exported after the growth, run from a conventional control machine, changes nothing | The acceptance criterion of AGENTS.md | Pending |

### Result

Check 1 passed on the `ccv` cluster on 2026-12-25. The others need a growth.

## One run at a time from any node

A node reads the run lock of the other machines of its inventory before it
starts a run. The tests play two services against each other through a real
shell; the network, `sshd` and the machines' own units are what they leave out.
See [D84](decisions.md#d84).

### Checklist

| # | Check | Why it cannot be tested against a fake | Result |
|---|---|---|---|
| 1 | With a convergence going from one node, a launch from another is `queued`, names the first machine and its run, and starts by itself within some fifteen seconds of its end | Two real services, over the trust of a real cluster | Pending |
| 2 | Deleting a guest from the second node meanwhile is refused, names the machine, and the guest is still declared | The same, on a gesture that commits first | Pending |
| 3 | With a member powered off, a launch starts within some ten seconds and its record names that member | A machine that really does not answer | Pending |
| 4 | With `seapath-webui` stopped on a member while a run is going from it, a launch from another node starts | The state `systemctl` reports for the real unit | Pending |

### Result

Pending an image carrying this version.
