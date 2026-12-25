<!--
Copyright (C) 2026, RTE (http://www.rte-france.com)
SPDX-License-Identifier: CC-BY-4.0
-->

# Packaging and deployment

## 1. Image

Multi stage `Dockerfile`, same shape as `insatomcat-exporter`. Published as
`docker.io/insatomcat/seapath-webui`, built and pushed by `buildpush.sh` on a
laptop and by `.github/workflows/image.yml` on every push to `main`. The
workflow runs `ruff`, `black`, `mypy`, the lint of the page scripts and
`pytest`, the suite under coverage with a floor on the statements and one on
the branches. Beside them it builds the
image and smoke tests it the way `buildpush.sh` does, with its layers kept in
the Actions cache so the collection is prepared again only when its branch
moves. Once both have passed it builds again from that cache and pushes three
tags: the commit's short sha, `latest`, and the version, that last one only
when it is not published already. It needs two repository secrets, `DOCKERHUB_USERNAME` and
`DOCKERHUB_TOKEN`, the second an access token from Docker Hub rather than an
account password, scoped read, write and delete. Another workflow,
`advisories.yml`, looks every week for a published vulnerability in the
packages the image installs.

A pull request runs the tests alone. The publish job is where the Docker Hub
credentials are used, and a workflow run triggered from a fork must never reach
them.

The last step of `image.yml` writes `README.md` to the Docker Hub page, so
the page an operator lands on describes the image that was just published. The
relative links are completed against this repository first, since Docker Hub
resolves them against nothing, and the content is truncated at 25000 bytes,
which is the limit the API enforces. The scope on `DOCKERHUB_TOKEN` is what
this step needs: a push only token logs in and pushes, then fails here.

Contents:

- Python 3.11, FastAPI, uvicorn, Jinja2, `ansible-runner`;
- `ansible-core` pinned to `==2.16.19`, inside the `~=2.16.0` series
  `seapath-ansible` installs in its own CI and which this image must match;
- the `seapath_ansible` collection with its galaxy dependencies and its
  submodules, installed at build time by running the upstream `prepare.sh`;
- an OpenSSH client;
- `rsync`, which `ansible.posix.synchronize` runs on the controller as well as
  on the target. Four roles push files with it, `configure_physical_machine`
  among them, so a commissioning run needs it;
- `ceph-common`, for `rbd`, which reads the images and the metadata of the
  guests. No libvirt client and no `vm_manager`: the runtime plane is a run of
  one task, and the module it calls executes on the hypervisor;
- `iproute2`, for the one reading that is not a file under `/proc` or `/sys`:
  sysfs carries no IPv4 address. No `systemd` and no `chrony`, which this image
  carried while it read unit states, the journal and the clock offset from the
  host. See section 2.1;
- `cloud-image-utils`, for the `cloud-localds` that `cloud_init_seed` runs on
  the control machine to build the seed of a guest whose entry carries a
  `cloud_init` mapping. A control machine driving the same playbook from a
  checkout needs it too, which is why a run that cannot find it is refused with
  the package named. See [D48](decisions.md#d48).

The image never carries the dependency tree, or the CVEs, of something no code
calls.

`git` is not incidental: the inventory repository is the configuration audit
trail, and the service shells out to `git` for every commit, diff and revert.

### What the build pins

The version an operator reads on a page is the identity of a build, and it is
worth as much as the build is repeatable. Four inputs decide what the image
contains, and three of them are named exactly:

- **The base image, by digest.** All three stages name
  `python:3.11-slim@sha256:...`, the same one. That tag moves under a rebuild
  of the same Python, so the interpreter and the Debian base of two builds of
  one commit here could differ with nothing in the image to show it. The tag
  the digest came from is in the reference, so moving it is a
  `docker pull python:3.11-slim` and a new digest.
- **The Python dependencies, by exact version,** `requirements.txt`,
  `ansible-core` included. It carries no hashes: `pip install` resolves the
  transitive tree at build time, so a dependency of a dependency is still free
  to move. A lock file with `--require-hashes` closes that, and it is a change
  to how this repository is maintained rather than a line in the `Dockerfile`.
- **pip, setuptools and wheel, by exact version.** They end up in the venv the
  image ships.
- **The Debian packages, by nothing at all.** `apt-get install ceph-common`
  takes what the archive serves that day, and `ceph-common` is the largest
  thing in the image. Pinning it means naming a version per package and a
  `snapshot.debian.org` source, which is worth doing the day a rebuild of an
  old version has to be exact.

So a rebuild of a given commit produces the same code and the same Python
tree. It stops short of a byte identical image: the layer timestamps differ,
and so can the Debian packages. What it buys is the part that matters most,
which is that the code and the playbook engine an image carries are decided by
the commit rather than by the day.

### Building the collection into the image

A dedicated stage clones `seapath-ansible` and runs its own `prepare.sh`. No
role is patched.

The branch is `seapathalloc`, carried by the `SEAPATH_ANSIBLE_REF` build
argument. `seapath_setup_prometheus_exporters` and
`seapath_setup_seapath_alloc` exist there and are absent from `main`, so
an image built from `main` offers neither. Every other entry in the catalogue is
present on both, and a site pinned elsewhere overrides the argument.

Two things about that build are worth knowing, and both were found by running it
rather than by reading it:

- `prepare.sh` installs the local collection **before** it updates the git
  submodules, so the copy it installs carries an empty
  `roles/deploy_cukinia/files/cukinia`. The image installs the collection a
  second time, afterwards.
- `build_ignore` in `galaxy.yml` is matched against whole relative paths, so
  `"*.tar.gz"` strips `roles/deploy_cockpit_plugins/files/*.tar.gz`. Those two
  archives are what `deploy_cockpit_plugins` unarchives, and
  `seapath_setup_main.yaml` imports that role on every distribution except
  Yocto. Without them the commissioning run fails on any machine that has
  Cockpit, which is every machine installed from the SEAPATH ISO. The image
  restores the two files after installing the collection. See
  [playbooks.md](playbooks.md).

The collection version is stamped into the image with `--build-arg
COLLECTION_VERSION`, reported by `GET /api/v1/node`, and recorded on every run
next to the inventory commit. `galaxy.yml` says `2.0.0` on every branch, so the
label carries the branch and the upstream commit instead: both `buildpush.sh`
and the workflow resolve the branch head with `git ls-remote` and stamp
`seapathalloc@<commit>`. That label, with the inventory commit, is what makes a
deployment reproducible, and the catalogue refuses to offer an entry the
shipped collection does not contain.

**That resolved commit is also passed into the build, and the build checks
it.** The clone command is otherwise identical from one build to the next, so
its layer is a cache hit and a build run just after a push to `seapathalloc`
ships the collection of the previous one, silently and with a label naming the
new commit. Passing the commit moves the cache key exactly when the branch
moves. The clone then compares what it got against what was asked for, so a
branch that moved in between fails the build rather than producing an image
whose label is a lie.

The collection version is part of the image identity. It determines which
playbooks exist and what they do, so it is recorded at build time, reported by
`/api/v1/node`, and shown in the run view next to the inventory commit. A run
is identified by the pair "inventory commit, collection version", and that pair
is what makes a deployment reproducible.

The image must therefore be released in step with SEAPATH. An image carrying a
collection newer than the machines is how a playbook meets a host it was not
written for.

That coupling is what makes a corrected playbook wait for an image build, and
[D23](decisions.md#d23) is where the way out is written down: the collection
moves to a volume fed by the artefact store, and the image is updated by a
playbook this service runs against its own machine.

### The collection the node runs, which is not always the image's

The service reads two roots and picks one whole:

| Root | What it is |
|---|---|
| `/var/lib/seapath-webui/collections` | The site's own, installed on the node. Empty on a machine nobody has updated |
| `/opt/ansible/collections` | What the image built, and the fallback. `SEAPATH_WEBUI_COLLECTIONS_PATH` names it, which is what a source checkout is pointed at |

The first wins as soon as it holds an installed collection, meaning a
`MANIFEST.json` under `ansible_collections/seapath/ansible`. The directory
existing is not enough: the quadlet creates the state volume, so an empty
`collections/` in it is the ordinary shape of every node, and choosing on it
would leave those nodes with no playbook at all.

The two are never stacked. A run records one fingerprint, and a tree assembled
from two installs is one no CI has ever executed. The root is resolved at every
access, so the next run executes a collection that has just been installed, with
no restart. An installation takes the run lock, so it never changes what a run
is halfway through executing.

The choice lands in the journal at every boot, with the fingerprint, whenever
it is the site's collection that is running. That is code which arrived outside
an image release, and the boot that starts applying it is where an operator
looks for it.

The volume is the one the quadlet already mounts, so this asks for no new mount
and no new host surface.

### Installing one

`PUT /api/v1/collection`, and *The code this node runs*, the window the state
line at the bottom of the Deployment page opens. The file is the tarball `ansible-galaxy collection build` writes, built from the
SEAPATH `ansible` repository:

```bash
# On a machine that has the repository, once per release.
git clone -b seapathalloc https://github.com/seapath/ansible && cd ansible
./prepare.sh
ansible-galaxy collection build --output-path /tmp
# Then upload /tmp/seapath-ansible-2.0.0.tar.gz through the Deployment page.
```

What the node does with it, in order: read the manifest and refuse anything
that is not `seapath.ansible`, take the run lock, copy the image's tree into a
staging directory beside the live one, unpack the archive over it with
`ansible-galaxy collection install --force --no-deps`, and rename the staging
directory over the live one. A failure at any step leaves the node running
exactly what it ran before, which matters: a node whose collection is half
replaced cannot converge, and cannot be repaired by converging.

Three consequences worth knowing:

- **The install is refused while a run is going.** A run stages a mirror of
  symlinks into the collection tree, so replacing that tree mid convergence
  breaks it on a live machine. It takes the same lock a second run would.
- **The seed comes from the image every time.** `community.general` and
  `ansible.posix` are what the roles call, and they come from the image's tree,
  so the installed one is self contained. Installing twice never accumulates:
  what the previous archive left behind and this one does not carry is gone.
- **The trace is a commit with no diff.** The desired state did not move and
  the code that applies it did. `git log` in the inventory repository carries
  who installed which fingerprint, and every run records the fingerprint it
  ran.

`DELETE /api/v1/collection`, or the button beside the upload, removes the tree
and the node runs the image's collection again. That is the undo, and it is
what makes installing on a live node safe to attempt.

## 2. Quadlet

`seapath-webui.container`, installed to `/etc/containers/systemd/`.

Note how much smaller the host surface is than in a design where the service
configures the machine itself. The configuration plane goes out over SSH, even
to the local node, so no host **configuration** is written from here. Exactly
two host paths are mounted writable: the service's own state, and the
`authorized_keys` of the `ansible` account, which is the trust material. Every
other mount serves a read only view.

Thirteen bind mounts, in four groups:

| Group | Mounts | Why |
|---|---|---|
| Service state and trust | `/etc/seapath/webui`, `/etc/seapath/inventory`, `/var/lib/seapath-webui`, `/home/ansible/.ssh`, `/etc/ssh` | The configuration plane, which is SSH and nothing else |
| Hardware and identity | `/sys`, `/dev/disk`, `/etc/hostname`, `/etc/os-release`, `/etc/corosync`, `/usr/lib/tuned` | What the seed inventory and the node view are written from |
| Ceph | `/etc/ceph` | Reading the images each guest has in the pool |
| Authentication | `/etc` at `/run/host/etc` | PAM against the machine's own accounts |

The file itself is [`seapath-webui.container`](../seapath-webui.container) at the
root of the repository, kept there rather than copied here so the two cannot
drift apart.

### The image reference

`Image=` names an exact tag, and it follows this service's `__version__`.
`latest` would leave a machine unable to say which code is answering on it,
which is the half of "which code, against which desired state" that the run
record cannot supply on its own. A test in `tests/test_packaging.py` holds the
tag and the version together, and `buildpush.sh` reads the version from the
source rather than repeating it.

Releasing is therefore one gesture: **bump `__version__`**, which
`tools/release` does, then build. The `image` workflow publishes three tags and
only one of them is a promise:

| Tag | What it names |
|---|---|
| `<sha7>` | Exactly this build, always published |
| `latest` | What a first deployment pulls, always moved |
| `<version>` | What the quadlet pins, published **once** |

A push to main carrying no bump leaves the version tag where it is and says so
in a notice. That is the point: a tag that moves says nothing about which code
answers on a machine, and the whole update path rests on it saying something.
`seapath_webui_image` in the inventory names that tag, `seapath_webui`
pulls it, and `GET /api/v1/node/update` compares it with the version answering.
`GET /api/v1/node/update/latest` reads the tag list of that same repository and
reports the highest version it holds, which is why the version tag is published
once and never moved: an ordered list of published versions is what makes
"there is a newer one" a fact rather than a guess.

### The listen socket

`Network=host` puts the service on every network the hypervisor is cabled to,
including the ones carrying sampled values and the storage traffic, so the
socket is bound to a single address: `SEAPATH_WEBUI_BIND_ADDRESS`, which the
Ansible role substitutes with `ip_addr` from the inventory.

That address is not known on a machine that has never converged, and a fresh
ISO is exactly the case where the UI has to be reachable. The quadlet ships the
value `auto`, which the entry point resolves to the IPv4 address of the
interface carrying the default route, the same address the inventory form
proposes as `ip_addr`. It ends up in the certificate too, since it is the name
the operator types. A machine with no default route has no administration
network to resolve, and refusing to serve there would leave no way in at all,
so that case falls back to the wildcard and says so on the console.

No `--privileged`, no host podman socket, no `--pid=host`, and no route to the
host's systemd, its bus or its journal. If an implementation finds itself
needing one of those, that is the signal that it is about to configure the host
directly, or to reimplement monitoring, and both are things this design
refuses.

### What the reading needs, and the reading that was removed

The reading answers one question: **what is this machine?** Its hardware, its
identity, its cluster membership. That is what the seed inventory is written
from at first boot, and it is the question no exporter answers.

It used to answer a second one, what the machine is currently *doing*, and that
is where every expensive mount in this quadlet came from. It is gone, and the
reasoning is section 2.1 below, because the temptation to add it back will
recur and it deserves a straight answer.

What is left:

- **`/sys`, read only.** CPU topology and the isolated set, the netdevs, the
  block devices. `/proc` is deliberately **not** mounted: `uptime`, `cpuinfo`,
  `cmdline` and `stat` are not namespaced, and with the host network namespace
  neither is `/proc/net`, so the container's own `/proc` already reports the
  host's values.
- **`/dev/disk`.** The stable `by-path` names are symlinks created by udev, and
  `ceph_osd_disks` is written in that form. Only the symlink directory is
  mounted, not the device tree. A metric about a disk is no substitute: what
  the inventory needs is the disk's stable name.
- **`/etc/hostname` and `/etc/os-release`.** The container has its own UTS
  namespace, so without the first the node view would show a container id where
  the machine's name belongs, and the certificate would be issued to one.
- **`/etc/corosync`, the directory.** What is read inside it is `authkey`,
  which is what tells a cluster member from a standalone machine. `dpkg -S
  /etc/corosync/corosync.conf` answers `corosync`: the Debian package ships a
  default configuration, so that file is on every machine that installs
  corosync and says nothing about membership. It was the first signal here, and
  it made the badge say "cluster" on a standalone node. The authkey is written
  by `corosync-keygen` in `configure_ha` and distributed to the members by the
  same role. Its presence is read and its content never is, which is the rule
  about the authkey this service holds to everywhere.
- **`/etc/ssh`, read only,** added at M1. It carries the machine's public SSH
  host keys, and reading them off the filesystem is how the first SSH
  connection is verified without either prompting, which hangs a run forever,
  or `StrictHostKeyChecking=no`, which is a real man in the middle window on
  the administration network. No network is involved, so there is nothing to
  intercept. See [cluster-join.md](cluster-join.md).
- **`/etc`, read only, at `/run/host/etc`,** for PAM, instead of a bind mount of
  `/etc/passwd`, `/etc/group` and `/etc/shadow`. `usermod` and `passwd` write a
  new file and rename it over the old one, so the container went on reading the
  files as they were when it started: adding an operator to `seapath-admin` did
  nothing until the service was restarted, and so did changing a password. The
  image symlinks the three files into that mount, and a symlink is resolved at
  every open. If the mount is missing the symlinks dangle, and the service says
  so in the journal at startup rather than silently refusing every password.
- **`/usr/lib/tuned`, read only.** The profiles the distribution ships. The
  name of the active profile comes from `/run/host/etc/tuned/active_profile`,
  and whether a profile of that name exists is what separates a tuned machine
  from one that selected a profile tuning nothing. `configure_hypervisor`
  writes its own under `/etc/tuned/profiles`, which the mount above carries,
  and everything else lives here. Without this mount the container searched its
  own `/usr`, where tuned is not installed, and a machine running a
  distribution profile was reported as untuned: a path the container does not
  share reads as absent rather than as an error, which is the failure
  [D36](decisions.md#d36) was written about. The daemon's live state,
  `/run/tuned`, stays out, and the exporter answers for it.

Some of those paths do not exist on a freshly installed machine:
`/etc/seapath/webui`, `/etc/seapath/inventory`, `/var/lib/seapath-webui`,
`/etc/ceph` and `/etc/corosync`. A missing source is a container that does not
start, and a node that does not answer its browser is the one failure this whole
project exists to prevent. So the quadlet creates them itself, in
`ExecStartPre`, rather than leaving them to the Ansible role or to the ISO.
Dropping the file on a machine and starting the unit is meant to be enough, and
it was not: the first deployment on real hardware needed three directories
created by hand before the container would start.

`/usr/lib/tuned` is created the same way, on a line of its own that the unit
tolerates failing. A machine that never installed tuned has no such directory,
and an empty one states what is true there: the distribution ships no profile.
The failure is tolerated because `/usr` can be mounted read only, and a node
that stops answering its browser over one conformance check being less precise
would be the wrong trade.

Each of those paths is inert when empty, which is what makes creating them
harmless, and that constraint is why the list may never grow carelessly:
`/var/log/journal` is the counterexample, because creating that one is how
journald switches to a persistent journal.

### 2.1 The monitoring that was here, and why it left

This service once served unit states, a journal tail, the chrony offset and the
active tuned profile. Removing them took eight bind mounts and about seven
hundred lines out of the project, and the argument is short: **every SEAPATH
node runs `prometheus-node-exporter`.** Live state is already collected,
already stored with history, and already alerted on. A node local UI holding a
second source of truth for it earns nothing, and cannot even be the better one:
a browser tab nobody has open is not monitoring.

The mounts it cost were `/run/systemd/system`, `/run/dbus`, `/var/log`,
`/run/log`, `/etc/machine-id`, `/etc/tuned` and `/run/tuned`, plus
`/var/lib/pacemaker`, which nothing ever read. The image carried `systemd` and
`chrony` for it.

The part worth keeping in writing is what reading a unit state from a container
actually takes, because it is the reason this section exists and the reason
nobody should propose it again lightly.

`systemctl` running as **root** does not go to the bus. It connects to
`/run/systemd/private`, deliberately, so that it still works during early boot
before dbus exists. That socket comes with `/run/systemd`, so the container had
it and the connection succeeded. What failed is the check immediately after:
systemd reads the peer credentials with `SO_PEERCRED`, the kernel cannot express
the host's PID 1 in a container that has its own PID namespace, so it reports
`pid 0`, and systemd rejects that as unusable with `ENODATA`. On screen:
`Failed to connect to system scope bus via local transport: No data available`.

Hiding the private socket only changed the errno to `ENOENT`, because
`bus_connect_system_systemd()` lost its fallback to the bus in systemd v257,
which is what the image shipped. Read as root, that route has no working end.
What made it work was running the reading under an unprivileged uid:
`bus_connect_transport_systemd()` branches on `geteuid()`, and any uid other
than 0 goes straight to `/run/dbus/system_bus_socket`, where the peer is dbus
rather than PID 1.

Two deployments went into that, and it worked. It was still the wrong thing to
build: the cost was not the debugging, it was that four of the mounts above and
thirty five lines of comment about `SO_PEERCRED` became part of what anyone
deploying this service has to read. The alternative on the table at the time
was `--pid=host`, and the design was right to refuse it. What the design missed
is that the weaker version of the same idea was not needed either.

The test `test_the_container_is_given_no_route_to_the_live_state` in
`tests/test_packaging.py` fails if one of those mounts comes back, so that
adding one is a decision taken on purpose rather than a line that slips in.

What came back instead is the asking half, and it cost no mount at all. The
CPU pool, each machine's real time tuning, the Pacemaker cluster and Ceph are
read over HTTP from the exporters a deployed SEAPATH cluster already runs:
`node_exporter` on 9100, `ha_cluster_exporter` on 9664, and the Ceph manager's
Prometheus module on 9283. Three ports this container reaches on the
administration network, no route to a host daemon, and Prometheus still owns
the history and the alerting. See D26, D27 and D29 in
[decisions.md](decisions.md).

A machine carrying `deploy_metrics_proxy_enabled` serves all of them on 9464
instead, each on its own path (`/metrics/node`, `/metrics/ha`, ...), over TLS,
and serves none of them on the administration network: the role moves its
exporters to the loopback and puts one nginx in front. The fan out follows
that variable per machine, and verifies the certificate against the copy it
read over the SSH connection a run already makes. D64 and D65 record it, and
`metrics_proxy_ca_file` is how a site with a PKI replaces the pinning.

`/home/ansible/.ssh` is not created either, and that is deliberate too. The
account comes from the ISO, and a service that invents a home directory for a
user nobody created has invented a second problem. If that mount is missing, the
machine was not installed from the SEAPATH ISO.

### Bringing a machine up by hand

The ISO does this at first boot, and the role at section 4 does it on a machine
that is already running. Both come later than the first real deployments, so
here is the same thing by hand, and it is short on purpose:

```bash
# The exact tag the quadlet pins, which is this service's own version. The
# quadlet never says `latest`: a machine has to be able to say which code is
# answering on it.
podman pull docker.io/insatomcat/seapath-webui:0.3.268
install -m 0644 seapath-webui.container /etc/containers/systemd/
systemctl daemon-reload
systemctl start seapath-webui

# The URL and the certificate fingerprint, printed once at startup. The
# fingerprint is what an operator verifies in the browser, and what the trust
# exchange between nodes pins.
journalctl --unit seapath-webui --boot
```

The state directories are created by the unit itself, so nothing has to exist
beforehand.

Then the accounts. Authentication is PAM against the machine's own accounts, and
the role comes from Unix group membership, so an operator needs an account on
the machine and a place in one of three groups:

```bash
groupadd --force seapath-admin
groupadd --force seapath-operator
groupadd --force seapath-viewer
usermod --append --groups seapath-admin alice
```

`root` is an administrator without any of this, which is what makes a freshly
installed machine usable before a single playbook has run. An account that
authenticates but is in none of the groups is refused, and told which groups
exist: that is the intended answer, not a failure.

The group takes effect at the next login. It used to take effect at the next
restart of the service, because the quadlet bind mounted `/etc/group` and
`usermod` replaces that file rather than editing it in place. See the mount
notes above.

To start from an inventory that already exists rather than from what this
machine discovers about itself, see
[inventory.md](inventory.md#adopting-an-inventory-that-already-exists), and do
it before the first start.

### Running from a source checkout on a node

`git pull` and a restart is seconds, and a build and a push is minutes, so
iterating on the service from a checkout on the machine is the reasonable thing
to do. It needs the collection installed once, and it is worth knowing what it
does not prove.

```bash
# Once. It survives every later git pull. -b takes the branch a site needs;
# seapathalloc is the one the image is built from, and the run view then
# reports that branch's fingerprint rather than the version every branch
# declares.
. .venv/bin/activate                 # prepare.sh reads `ansible` and `python3`
                                     # off PATH, and Debian 13 ships 2.19
git clone -b seapathalloc https://github.com/seapath/ansible /src/seapath-ansible
cd /src/seapath-ansible && ./prepare.sh
mkdir -p /opt/ansible && cp -a collections /opt/ansible/collections

# Then, from the checkout, on the housekeeping CPUs.
taskset -c 0-1 .venv/bin/python -m app
```

`prepare.sh` runs four preflight checks under `set -e` and creates
`collections/` only after all four pass, so a failed check leaves no directory
at all and the reason is one line of output that scrolls past easily:

| Check | What fails it |
|---|---|
| `ansible` on PATH | The venv is not activated and ansible is only in it |
| `core 2.16` | The venv is not activated: Debian 13 ships ansible-core 2.19 |
| `ansible-galaxy` on PATH | Same as the first |
| `import netaddr` | It reads `python3` off PATH, so it is the venv's when activated. `requirements.txt` carries netaddr for this and because the network roles import it at run time |

**`prepare.sh` rather than `ansible-galaxy collection install git+...`.** The
short form installs `seapath.ansible` and none of what it depends on, and the
roles call `community.general` and `ansible.posix` modules. The playbooks then
parse until the first task that uses one, and Ansible refuses the whole run
with `couldn't resolve module/action 'community.general.modprobe'` before
reaching any machine. `prepare.sh` installs `ansible-requirements.yaml` first,
fetches the git submodules, then installs the collection, which is the sequence
the Dockerfile follows for the same reason.

Without that first command **every catalogue entry is unavailable and nothing
on the Deployment page can be launched**, because the playbooks live in the
collection and the image is what usually installs it. That is correct behaviour
and it read as a broken page the first time it happened, so the service now
says it in the journal at startup and the Deployment page says it once, at the
top, above the commissioning entry and the picker.

Three things a source checkout does not reproduce. The CPU row is the one
that can perturb a running machine; the other two only mislead:

| | Image | Source checkout |
|---|---|---|
| Collection | Installed at build, version baked into `SEAPATH_WEBUI_COLLECTION_VERSION` | Whatever was installed by hand, version reported as `unknown`, and the version is what a run records |
| PAM | Ships `/etc/pam.d/seapath-webui` | Falls back to `/etc/pam.d/other`, so an authentication result here says nothing about the deployed one |
| CPUs | `CPUAffinity=0-1` and `Nice=5` from the quadlet | Free to run anywhere, **including the isolated CPUs**, which on a machine running real time guests is a latency source. `taskset` is the substitute |

So: iterate from the checkout, and confirm from the image before believing a
result. The image is what ships.

## 3. Surviving the runs it launches

A playbook can reboot the machine running it, and
`seapath_setup_hardening.yaml` does exactly that, on every host. The network
roles can also cut the connection. So a run will die mid flight, and the design
answer is not to prevent it but to make it harmless:

- artefacts are written to `/var/lib/seapath-webui/runs/<id>/` as the run
  progresses, never buffered in memory, so the trace survives;
- a run that ends without a final status is marked `interrupted`, not `failed`,
  and the view offers to relaunch it;
- relaunching is safe because the playbooks are idempotent, which is the whole
  point of converging rather than mutating;
- playbooks that reboot are flagged in `GET /playbooks` and the UI warns before
  launching one from the machine it will reboot, suggesting the operator drive
  it from another node instead.

Running the Ansible process in a sibling container, so that it survives a
restart of the service itself, is a possible hardening. It costs access to the
podman socket, which is root on the host, and buys little given that the
interruptions that matter are reboots. Left as D9, deliberately unimplemented.

## 4. Ansible role

`seapath-ansible/roles/seapath_webui`, named after the component like
`seapath_alloc`, so its variables carry the `seapath_webui_` prefix.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `seapath_webui_enabled` | no | `true` | Deploy and enable |
| `seapath_webui_image` | no | `docker.io/insatomcat/seapath-webui:latest` | Image reference. The default is the tag the ISO installs and preloads, so a first apply on a node with no route to a registry finds the image already there. Set it to an exact tag to pin a version: this is the variable [D23](decisions.md#d23) turns into the update lever, and editing it in the inventory then applying is how the service replaces itself |
| `seapath_webui_bind_address` | no | `{{ ip_addr }}` | Listen address, administration network. `auto` resolves it from the default route, which is what a fresh ISO boots with |
| `seapath_webui_port` | no | `8006` | Listen port |
| `seapath_webui_admin_group` | no | `seapath-admin` | Unix group granting the admin role |
| `seapath_webui_cpu_affinity` | no | computed from `isolcpus` | Housekeeping CPUs |
| `seapath_webui_ansible_user` | no | `{{ ansible_user }}` | The account the trust targets, must match the inventory |
| `seapath_webui_ansible_user_home` | no | looked up with `getent` | Source of the `.ssh` mount, never hardcoded to `/home/ansible` |
| `seapath_webui_image_retention` | no | `2` | How many versions of this image the machine keeps once the new one is in place. Two, because that is what a rollback costs: [D23](decisions.md#d23) makes `seapath_webui_image` the update lever, and a substation is not necessarily connected to a registry, so the previous version has to already be on the machine. The image the quadlet names, the one running, and the `latest` the ISO preloads are kept whatever their age. `0` keeps everything |
| `seapath_webui_http_proxy` | no | empty | HTTP proxy for the pull of this image and for the registry the Deployment page asks for versions. Empty is a direct connection. See [section 8](#8-behind-an-http-proxy) |
| `seapath_webui_no_proxy` | no | `localhost,127.0.0.1` | Reached without that proxy: names, domain suffixes and exact addresses, no CIDR range |

Tasks: create the state directories, initialise the inventory repository if
absent, create the three Unix groups, template the quadlet, `daemon-reload`,
enable and start, then bound the number of images kept. Strictly idempotent, with a handler restarting only the
service and only when the quadlet or the configuration changed.

### The one constraint the role has to honour: the restart is detached

The role deploys the tool that ran it, and on the machine serving the page it
is replacing the process that is recording the run. A `systemd` restart handler
would kill `ansible-runner` mid task: the SSH session dies, the play never
reaches its end, and the run record is whatever was on disk at that instant.

So the pull and the restart are handed to a job that outlives the container:

```yaml
- name: Restart seapath-webui out of band
  ansible.builtin.command:
    argv:
      - systemd-run
      - --unit=seapath-webui-update
      - --no-block
      - /bin/sh
      - -c
      - podman pull {{ seapath_webui_image }} && systemctl restart seapath-webui
  changed_when: true
```

`--no-block` returns as soon as systemd has queued the job, so the task
succeeds, the play finishes, and the container goes away a moment later with
its trace already written. What an operator sees is a page that stops
answering for a few seconds and comes back on the new version.

The run still ends without a final status on that machine, because the process
that would have written it is gone. The catalogue entry says so before the
confirmation, and the record says so afterwards rather than calling it a
failure. `GET /api/v1/node/update` is how the result is checked: it reports the
version answering now next to the one the inventory names.

An update whose role changed takes two applies. The first is played by the
version being replaced, with the role that version carries: it installs the new
image under a unit written the old way. The second is played by the new version
and writes the unit its own role describes. The Deployment page and the version
button say when that second one is due.

Two things the role must **not** do. It must not restart the service from a
handler in the ordinary way, for the reason above. And it must not be given
`podman-auto-update`: the update is an operator's decision, taken in front of a
confirmation that names the machines, and a timer decides nothing. See
[D23](decisions.md#d23).

The role has a pleasing property: it deploys the tool that runs the role. A
site can bootstrap from a fourth machine, then let the cluster take over, or the
other way round.

## 5. ISO integration

The ISO ships the image and the quadlet so a fresh machine serves the UI on
first boot with no network fetch. First boot must:

1. generate the TLS certificate and the session secret;
2. provision the **self trust**: an SSH key pair for the service, installed in
   the `ansible` account of this same machine, without which the service cannot
   converge even a standalone node, since the inventory sets
   `ansible_connection: ssh` for every host including the local one;
3. run hardware discovery and write the seed inventory;
4. print the URL and the certificate fingerprint on the console, because the
   whole trust exchange depends on the operator being able to verify it;
5. ensure one account can log in, per D6.

The ISO already provides what step 2 needs, verified in
`seapath-build_debian_iso`: the `ansible` account with sudo, and
`/home/ansible/.ssh/authorized_keys` seeded with the site key at build time. The
service appends its own line to that file and never rewrites it, because the
site key is how a conventional Ansible control machine reaches the node.

## 6. Beside vmmgrapi

`roles/vmmgrapi` exposes four `vm_manager` endpoints through gunicorn and nginx:
the list of guests, the state of one, start and stop. It is installed where
`enable_vmmgr_http_api` is true, and its client is the substation SCADA, which
has to know whether a guest runs and to stop or start it, and which reaches a
hypervisor over REST because it runs on Windows, with no Ansible and no SSH.

This service does not replace it. Asking a substation to run a management UI on
every hypervisor to answer four calls that a few dozen lines of Flask answer
today trades a small component for a large one. The two coexist on different
ports.

## 7. Behind a reverse proxy

The service answers on its own HTTPS port and needs no proxy. A site that
already fronts its machines with one can nonetheless mount it under a path,
because nothing this service serves names a path from the root of the origin:
every link, script, `fetch`, `EventSource`, websocket and redirect is relative.

That property rests on an invariant. Every page sits exactly one segment deep
(`/`, `/inventory`, `/deployment`, `/realtime`, `/runs`, `/login`), so all of them
resolve a relative URL against the same base directory. A page nested deeper
would break the others, silently and only behind a proxy. `test_ui_pages.py`
asserts the property on the served bytes, pages and scripts alike, so a
regression fails on a laptop rather than at a substation.

The prefix therefore lives entirely in the proxy, and the service is never told
what it is:

```nginx
# The entry point without its trailing slash. Without this redirect a browser
# arriving at /seapath resolves every relative URL one directory too high, and
# the page loads nothing.
location = /seapath { return 308 /seapath/; }

location /seapath/ {
    # The trailing slash strips the prefix, so the service sees the paths it
    # was written against and needs no root_path.
    proxy_pass https://127.0.0.1:8006/;

    # The certificate is the one the service generated for this node, signed by
    # nobody. An operator verifies its fingerprint in the browser; a proxy on
    # the same machine has nothing to verify it against.
    proxy_ssl_verify off;

    proxy_set_header Host              $host;
    proxy_set_header X-Real-IP         $remote_addr;
    proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    # The console websocket, and the run event stream. A convergence sends
    # nothing for minutes at a time, and a buffered proxy would hold the
    # progress an operator is watching.
    proxy_http_version 1.1;
    proxy_set_header Upgrade    $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_buffering off;
    proxy_read_timeout 3600s;

    # A VM image goes through as it arrives. nginx otherwise refuses any body
    # above one megabyte with a bare 413, and spools the rest to its own disk
    # before the service sees a byte of a twenty gigabyte upload. The service
    # watches the room left on its artefact partition itself.
    client_max_body_size 0;
    proxy_request_buffering off;
}
```

`$connection_upgrade` comes from the usual map, in the `http` block:

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}
```

One limit remains. The session and CSRF cookies are set with `path=/`, so under
a prefix they are offered to the proxy's other applications as well; their
names carry a per node suffix, so they collide with nothing, but a site that
cares scopes them at the proxy.

`/api/v1/docs` used to be the other one. FastAPI's own docs route writes
`openapi_url` into the page as the path it was given, which is a path from the
root, so under a prefix that page asked for `/api/v1/openapi.json` while the
document sat at `/<prefix>/api/v1/openapi.json` and Swagger UI rendered
"Failed to load API definition" over a 404. The page is served by `main.py`
now and asks for `openapi.json`, resolved against its own directory like every
other URL here.

## 8. Behind an HTTP proxy

Updating this service reaches a registry twice. The Deployment page asks it
which versions exist, from inside the container. Then the apply pulls the
chosen image on every machine, with `podman pull` run by the role. A site whose
machines reach a registry only through a proxy sets it in the inventory, under
`all` or per machine:

```yaml
seapath_webui_http_proxy: http://proxy.example:3128
seapath_webui_no_proxy: localhost,127.0.0.1,registry.example
```

The role gives `http_proxy`, `https_proxy` and `no_proxy` to the task pulling
the image and to the container, and to nothing else: apt, the other containers
and the other roles keep their own route. The first apply after setting it
still has to reach the registry the old way, or find the image already on the
machine, since the proxy arrives with that run.

Saving the variable alone changes nothing in the running container. Until
`seapath_setup_seapath_webui` has run, the version check fails as it did
before, and its message adds that the inventory names a proxy this service
does not run with yet. With the image already on the machine, that run pulls
nothing: it rewrites the quadlet and restarts this service.

Inside the container, the registry is the one request that uses it. The
exporters of the other machines are read directly whatever the environment
says, so `seapath_webui_no_proxy` never has to list the cluster, which Python
could not do with a range anyway: it matches names, domain suffixes and exact
addresses, and reads no CIDR. [D80](decisions.md#d80) records why.

Credentials in the URL end up in the quadlet, which any account on the machine
can read, and in `podman inspect`. A proxy that authenticates by source address
keeps them off the machine.

A site with its own registry reachable directly needs none of this: setting
`seapath_webui_image` to that registry is enough, since a pin moves only the
tag ([D23](decisions.md#d23)) and the Deployment page asks the registry the
reference names. That registry has to answer a tag list anonymously, as Docker
Hub does, because this service holds no registry credentials.

## 9. Settings

Every setting is an environment variable of the container, read once at start.
The defaults are the ones a node runs on.

The role writes the address, the port, the groups, the account and the extra
certificate names from the variables of section 4, and writes the quadlet again
at every run, so a line added to it by hand does not last. Any other setting
goes in a file beside it, which the role leaves alone:

```ini
# /etc/containers/systemd/seapath-webui.container.d/site.conf
[Container]
Environment=SEAPATH_WEBUI_CONSOLE_ENABLED=0
```

Then `systemctl daemon-reload` and `systemctl restart seapath-webui`. Podman
5.4, the version of Debian 13, reads that directory. On a machine whose Podman
does not, `systemctl cat seapath-webui` shows no trace of the variable.

A test holds the tables below to `app/core/settings.py`, names and defaults.

### Reaching the service

| Variable | Default | What it does |
|---|---|---|
| `SEAPATH_WEBUI_BIND_ADDRESS` | `auto` | Address the service listens on. `auto` is the one of the interface carrying the default route |
| `SEAPATH_WEBUI_PORT` | `8006` | Port it listens on |
| `SEAPATH_WEBUI_TLS_ADDITIONAL_SANS` | empty | Extra names in the certificate generated at first boot, comma separated |
| `SEAPATH_WEBUI_SESSION_TTL_SECONDS` | `28800` | How long a session lasts after the sign in |
| `SEAPATH_WEBUI_SESSION_COOKIE_NAME` | `seapath_session` | Start of the session cookie's name, completed with a suffix of the node |
| `SEAPATH_WEBUI_CSRF_COOKIE_NAME` | `seapath_csrf` | Start of the CSRF cookie's name, completed the same way |
| `SEAPATH_WEBUI_CSRF_HEADER_NAME` | `X-CSRF-Token` | Header the CSRF token is sent back in. The pages send this one, so another name breaks them |

### Accounts and roles

| Variable | Default | What it does |
|---|---|---|
| `SEAPATH_WEBUI_ADMIN_GROUP` | `seapath-admin` | Unix group granting the `admin` role |
| `SEAPATH_WEBUI_OPERATOR_GROUP` | `seapath-operator` | Unix group granting the `operator` role |
| `SEAPATH_WEBUI_VIEWER_GROUP` | `seapath-viewer` | Unix group granting the `viewer` role |
| `SEAPATH_WEBUI_ALLOW_ROOT_LOGIN` | `true` | Whether `root` signs in, as an administrator. A site turns it off once another administrator exists. See [D6](decisions.md#d6) |
| `SEAPATH_WEBUI_PAM_SERVICE` | `seapath-webui` | PAM service passwords are checked with, shipped in the image |
| `SEAPATH_WEBUI_ANSIBLE_USER` | `ansible` | Account every run connects as. It must match `ansible_user` in the inventory |
| `SEAPATH_WEBUI_ANSIBLE_SSH_DIR` | `/home/ansible/.ssh` | The `.ssh` directory of that account |

### Console and logs

| Variable | Default | What it does |
|---|---|---|
| `SEAPATH_WEBUI_CONSOLE_ENABLED` | `true` | Whether the terminals exist at all. See [D19](decisions.md#d19) |
| `SEAPATH_WEBUI_CONSOLE_MIN_ROLE` | `admin` | Lowest role that opens one. A console is root on the machine it reaches |
| `SEAPATH_WEBUI_CONSOLE_MAX_SESSIONS` | `4` | How many are open at once on this node |
| `SEAPATH_WEBUI_CONSOLE_IDLE_TIMEOUT_SECONDS` | `900` | A console nobody types into closes after this long. `0` never closes one |
| `SEAPATH_WEBUI_CONSOLE_TARGET` | `127.0.0.1` | Address the console of this machine connects to. The loopback is the one the trust always covers |
| `SEAPATH_WEBUI_LOGS_MIN_ROLE` | `viewer` | Lowest role that reads the journal of the machines. See [D63](decisions.md#d63) |
| `SEAPATH_WEBUI_LOGS_CONNECT_TIMEOUT_SECONDS` | `5` | How long a machine is given to accept the connection |
| `SEAPATH_WEBUI_LOGS_TIMEOUT_SECONDS` | `20.0` | How long it is given to answer |

### What is kept, and where

| Variable | Default | What it does |
|---|---|---|
| `SEAPATH_WEBUI_STATE_DIR` | `/etc/seapath/webui` | Certificate, session secret and SSH keys |
| `SEAPATH_WEBUI_INVENTORY_DIR` | `/etc/seapath/inventory` | The inventory repository |
| `SEAPATH_WEBUI_MAX_INVENTORY_FILE_BYTES` | `4194304` | Above this, a file is refused by the repository and sent to the artefacts |
| `SEAPATH_WEBUI_ARTEFACTS_DIR` | `/var/lib/seapath-webui/artefacts` | Large files the inventory names, out of git |
| `SEAPATH_WEBUI_IMPORTS_DIR` | `/var/lib/seapath-webui/imports` | Container deliveries between their upload and their installation. On the filesystem of the artefacts |
| `SEAPATH_WEBUI_RUNS_DIR` | `/var/lib/seapath-webui/runs` | One directory per run |
| `SEAPATH_WEBUI_RUNS_KEPT` | `300` | How many runs are kept, the newest. `0` keeps every one. See [D75](decisions.md#d75) |
| `SEAPATH_WEBUI_SITE_COLLECTIONS_DIR` | `/var/lib/seapath-webui/collections` | The collection installed on this node, which wins over the image's. See [D23](decisions.md#d23) |

### Reading the machines

| Variable | Default | What it does |
|---|---|---|
| `SEAPATH_WEBUI_NODE_EXPORTER_PORT` | `9100` | Port of `prometheus-node-exporter` |
| `SEAPATH_WEBUI_LIBVIRT_EXPORTER_PORT` | `9177` | Port of `libvirt-exporter` |
| `SEAPATH_WEBUI_PODMAN_EXPORTER_PORT` | `9882` | Port of `prometheus-podman-exporter` |
| `SEAPATH_WEBUI_HA_CLUSTER_EXPORTER_PORT` | `9664` | Port of `ha_cluster_exporter` |
| `SEAPATH_WEBUI_CEPH_EXPORTER_PORT` | `9283` | Port of the Ceph manager's Prometheus module |
| `SEAPATH_WEBUI_METRICS_PROXY_PORT` | `9464` | Port of the proxy that serves all of them on the machines carrying `deploy_metrics_proxy_enabled` |
| `SEAPATH_WEBUI_METRICS_PROXY_CA_FILE` | empty | CA that signs the certificates of those proxies. Empty, each one is read once over SSH and pinned |
| `SEAPATH_WEBUI_SCRAPE_WINDOW_SECONDS` | `3.0` | How long one reading of an exporter serves the panels that ask for it. `0` reads again for each. See [D45](decisions.md#d45) |
| `SEAPATH_WEBUI_USAGE_PERIOD_SECONDS` | `5.0` | How often the Usage page's readings are taken. See [D67](decisions.md#d67) |
| `SEAPATH_WEBUI_USAGE_WINDOW_SECONDS` | `300.0` | How far back they go |
| `SEAPATH_WEBUI_USAGE_IDLE_SECONDS` | `900.0` | They stop when nobody signed in has asked for anything for this long |
| `SEAPATH_WEBUI_REGISTRY_TIMEOUT` | `5.0` | Seconds the registry is given to say which versions of this service exist |

### The image and the test suite

These describe how the container is built and mounted. A node leaves them alone.

| Variable | Default | What it does |
|---|---|---|
| `SEAPATH_WEBUI_COLLECTION_VERSION` | `unknown` | Version of the collection in the image, written by its build |
| `SEAPATH_WEBUI_COLLECTIONS_PATH` | `/opt/ansible/collections` | Where the image holds that collection. A source checkout points it at its own |
| `SEAPATH_WEBUI_UNIT_ROLE` | empty | Signature of the `seapath_webui` role that wrote the unit, set by that role. See [D23](decisions.md#d23) |
| `SEAPATH_WEBUI_HOST_ROOT` | `/` | Root the hardware is read under. The tests point it at a recorded machine |
| `SEAPATH_WEBUI_HOST_ETC_ROOT` | `/run/host/etc` | Where the quadlet mounts the machine's `/etc` |
| `SEAPATH_WEBUI_SSH_CONFIG_DIR` | `/etc/ssh` | Where the machine's public host keys are read |
| `SEAPATH_WEBUI_CLIENT_SSH_CONFIG_FILE` | `/root/.ssh/config` | The ssh client configuration written for the runs, inside the container |
| `SEAPATH_WEBUI_USE_FAKES` | `false` | Serve invented readings, to work on the pages without a machine. Never on a node |
| `SEAPATH_WEBUI_LOG_LEVEL` | `INFO` | Level of the service's own log |
