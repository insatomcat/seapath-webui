<!--
Copyright (C) 2026, RTE (http://www.rte-france.com)
SPDX-License-Identifier: CC-BY-4.0
-->

# Changelog

A version here is the identity of a build. It is stamped in
`app/__init__.py`, pinned by `seapath-webui.container`, published as an image
tag, and reported by the service on a running machine, so a number is used
once. Each shipped change gets its own version, which is why the list below is
long and each entry is short.

Versions up to 0.3.41 are reconstructed from the git history, where the commit
subjects were the only release notes. Later entries are written when the
version is cut.

Dates are the date of the release commit. The milestones these versions belong
to are described in [README.md](README.md), and what remains to be checked on
real hardware is in [docs/validation.md](docs/validation.md).

## 0.3.270 - 2026-12-25

- feat: bound the memory of the service at 3 GB

## 0.3.269 - 2026-12-25

- feat: say when an update needs a second apply

## 0.3.268 - 2026-12-25

- fix: cancelling a run stops it, and the page says when it did not
- docs: record the four checks read again on 0.3.267

## 0.3.267 - 2026-12-25

- perf: read the inventory without looking for its files
- fix: four readings that said something untrue
- docs: record the checks read on a four machine cluster

## 0.3.266 - 2026-12-25

- fix: a list keeps the entries a change leaves alone
- docs: record the checks a laptop can answer

## 0.3.265 - 2026-12-25

- fix: compare a save with the files it writes
- fix: an answer lands on the question it was asked for

## 0.3.264 - 2026-12-25

- fix: a page acts on what it shows, and says when it is old

## 0.3.263 - 2026-12-25

- fix: read every series an exporter publishes, and only numbers

## 0.3.262 - 2026-12-25

- fix: the cluster proposal gives each machine its own ring address

## 0.3.261 - 2026-12-25

- fix: read and write the inventory the way people spell it

## 0.3.260 - 2026-12-25

- refactor: the types say what the code does, and unused code goes
- ci: check the types, the page scripts and the published advisories

## 0.3.259 - 2026-12-25

- docs: a link stays inside the repository or names a site
- feat: a run waits for the one going on another machine

## 0.3.258 - 2026-12-25

- test: a test waits for its own run before reading what it was given
- docs: the documents say what the service does

## 0.3.257 - 2026-12-25

- fix: a run going is written once a second, an ended one is read once
- fix: a large upload does not hold up everybody else
- feat: scripts and stylesheets cross the network compressed

## 0.3.256 - 2026-12-25

- fix: a console loses no input and holds no more than it can show

## 0.3.255 - 2026-12-25

- fix: guessing a password costs something, and a session can end
- fix: the hash of a guest's root password leaves with the run
- fix: one writer at a time on the trust files
- fix: an account with no password cannot sign in

## 0.3.254 - 2026-12-25

- fix: a page saves against the commit its text was read at
- fix: a run names the commit of the tree it plays

## 0.3.253 - 2026-12-25

- fix: one writer at a time on the inventory
- fix: a run gives the lock back however it ends

## 0.3.252 - 2026-12-25

- fix: a diff or a revert takes a commit and nothing else
- fix: move to Starlette 1.10.0 and FastAPI 0.141.1
- fix: move to Jinja2 3.1.6, whose sandbox holds

## 0.3.251 - 2026-12-15

- fix: probe the cluster links with Ethernet frames

## 0.3.250 - 2026-12-15

- fix: trust this node at the address its inventory gives it

## 0.3.249 - 2026-12-08

- collection: seapathalloc e8f5ad72

## 0.3.248 - 2026-12-06

- fix: read the whole health answer of the machines the scan finds

## 0.3.247 - 2026-12-06

- fix: find the machines nearest this node when looking for its cluster

## 0.3.246 - 2026-12-06

- fix: choose the machines of the cluster this node already belongs to

## 0.3.245 - 2026-12-06

- feat: propose a cluster inventory from what the machines report

## 0.3.244 - 2026-11-19

- fix: never offer an older version as the update
- fix: name the proxy a failed version check is still waiting for

## 0.3.243 - 2026-11-19

- ui: the overview names commissioning while no exporter answers

## 0.3.242 - 2026-11-19

- feat: update the service through an HTTP proxy

## 0.3.241 - 2026-11-16

- collection: seapathalloc 14fa38d4

## 0.3.240 - 2026-11-07

- ui: the RBD image and quadlet cells stay in their columns

## 0.3.239 - 2026-11-07

- ui: the containers table keeps one line per row, with a version

## 0.3.238 - 2026-11-05

- realtime: a core held outside seapath-alloc, and its NIC IRQ rule

## 0.3.237 - 2026-11-04

- ui: an overview tile opens the tab or machine it counts

## 0.3.236 - 2026-11-04

- ui: a guest row keeps its main controls and folds the others
- containers: a delivery starts on the update of an installed instance

## 0.3.235 - 2026-11-04

- collection: seapathalloc 8e67007a

## 0.3.234 - 2026-11-04

- collection: seapathalloc 8e67007a

## 0.3.233 - 2026-11-04

- collection: seapathalloc 84f7f3b2

## 0.3.232 - 2026-10-31

- tools: release cuts a version from the commits since the last one

## 0.3.231 - 2026-10-29

- overview: the lead line is gone, its clock and reread control sit at the end of the row of counts, and each count reads on one line with shorter wording

## 0.3.230 - 2026-10-29

- overview: a machine's card opens Usage on that machine, and Usage keeps the machine chosen in its address
- ui: a followed link keeps the accent colour
- containers: an update keeps an RBD image grown past its delivery's size, which deploy_containers_cluster would refuse as a shrink

## 0.3.229 - 2026-10-29

- overview: a pod is one tile with its RBD image's fullness, opened in place to show its volume, its node, its Pacemaker resource and each container's state; the card is denser so four machines fit one screen; a tuning finding ignored on the Real time page is no longer counted
- usage: each container carries the pod it runs in, from the exporter's pod_name

## 0.3.228 - 2026-10-29

- overview: the home page is an overview of the whole site, counts that link to their page and a card per machine with its usage, workloads, clock and ports; the Node page moves to /node
- containers: Grow gives a workload's RBD image a larger rbd.size and runs deploy_containers_cluster for it, which resizes the image and grows its filesystem online; the page shows how full each image is
- collection: seapathalloc 7a232356, deploy_containers_cluster grows an RBD image with its entry and seapath-rbd-mount grows the filesystem at mount

## 0.3.227 - 2026-10-27

- collection: seapathalloc 644a6b1d, the same base as 0.3.224 with twelve commits on top: deploy_containers_cluster deploys the container workloads (what a supplier delivers, the site's configuration kept apart, restarts on request, updates without silence, a non-root image), backup_restore backs them up and restores them, seapath_alloc lets a pinned application set its own policy, deploy_prometheus_exporters reports the health of the physical disks, configure_nic_irq_affinity sets the NICs' receive coalescing, and network_systemdnetworkd lets the administration IP sit on a macvlan

## 0.3.226 - 2026-10-24

- runs: the history redraws when a run ends while another one is open, or when a run is launched from another desk

## 0.3.225 - 2026-10-21

- tests: the compaction test waits on the compaction itself, which could run after the test read its result

## 0.3.224 - 2026-10-21

- collection: seapathalloc d8ba9845, the same branch rebased on the upstream main of 2026-10-16: cluster_remove_machine refuses to drop a machine still in Corosync or still serving OSDs, timemaster has chrony trust the PTP source, seapath_setup_prerequisitesyocto applies syslog_ng_client, whose service template instance can be set, and the example inventories describe `isolcpus` anew

## 0.3.223 - 2026-10-14

- updates: the machine serving the page can be ticked with the others and is updated last, in the same run, its reboot scheduled at the end; a box in the table header ticks every machine

## 0.3.222 - 2026-10-14

- runs: the runs of every page wait in the queue as well, a check for updates, a guest's start, a backup, a measurement; deleting a guest, removing a container workload and a restore that declares its workload are still refused while a run is going, since each commits to the inventory first

## 0.3.221 - 2026-10-14

- runs: a run launched while another is going waits in a queue and starts on its own when the runs before it have ended, on the inventory as it was when it was queued; a queued run can be taken out, and a restart drops the queue without starting any of it
- runs: the relaunch confirmation opens again

## 0.3.220 - 2026-10-14

- containers: installing a delivery chooses between updating each installed copy and a new workload from a list, and a new one can start from the site values and placement of an installed copy
- containers: choosing a name for a delivery is answered at once: the staged archive is checked once rather than hashed again for every name, and the install waits for the form to match the name shown

## 0.3.219 - 2026-10-11

- runs: a node keeps its 300 newest runs (`SEAPATH_WEBUI_RUNS_KEPT`, 0 keeps every one) and deletes the older ones when a run is created and at every start, sparing the run holding the lock and any run still going
- runs: once a run has ended, ansible-runner's per event files under `artifacts/<ident>/job_events` are folded into `job_events.jsonl.gz` beside them, about 60 KB instead of 2 MB; a start does the same for every run already on the node

## 0.3.218 - 2026-10-10

- collection: seapathalloc 86df9c4a, deploy_prometheus_exporters deploys the smartctl exporter on the physical machines and deploy_metrics_proxy serves it as `/metrics/smartctl`, network_systemdnetworkd can put the administration IP on a macvlan of br0 with `network_systemdnetworkd_br0_macvlan`, and the name check of a delivery spares the paths of its application

## 0.3.217 - 2026-10-08

- runs: while a run is going on the node, whoever launched it, the top bar of every page shows a turning ring that opens the run on the Runs page; it arrives with the document, is lit by a launch, and is kept true by reading the newest run of the history, every three seconds while one is going and every fifteen otherwise

## 0.3.216 - 2026-10-08

- containers: a delivery is installed under the name the form gives it, the one it proposes by default, so that one application runs twice; under another name its quadlets, unit and update steps are renamed after it, and a delivery whose quadlets still write the proposed name where `container.name` belongs is refused before anything is written
- containers: the form of a delivery offers the workloads running one of its images, and follows the name typed, a new copy or the update of the one of that name
- collection: seapathalloc 053e358a, the templates of a workload read its name as `container.name`, two workloads writing the same quadlet are refused, and DELIVERY.md has a delivery name what it makes on a node after its entry

## 0.3.215 - 2026-10-07

- containers: installing a delivery, applying it, saving site values and removing a workload launch `deploy_containers_cluster` limited to that workload with `deploy_containers_cluster_only`, where each run went through every workload of `cluster_containers`; a workload committed without applying now waits for its own "Apply" or for a run from the Deployment page
- containers: the run of a removal takes out of the inventory the entry of the workload it removed, and leaves any other entry marked `state: absent` for a run of its own
- collection: seapathalloc ef5b0f79, deploy_containers_cluster limits a run to the workloads `deploy_containers_cluster_only` names and leaves the others as they are

## 0.3.214 - 2026-10-07

- containers: the settle time of an update step can name a site value, which the form of the delivery then asks for and a new version no longer writes back; `values.yaml` may describe the keys the update steps name
- collection: seapathalloc a2075a58, deploy_containers_cluster takes a step's settle as seconds or as the site value that holds them, and its README says the first update of a workload is also under a stand-in

## 0.3.213 - 2026-10-07

- containers: a delivery that declares `update_steps` can be applied without interruption: the fourth choice of its installation launches `deploy_containers_cluster` with `deploy_containers_cluster_update`, and the steps go from `inventory-example.yaml` to the entry, checked with the delivery
- containers: a VLAN list that names a VLAN twice is refused in the site values, where Open vSwitch refused the trunk once the workload started
- collection: seapathalloc 0368cbb0, deploy_containers_cluster updates a running workload: a stand-in keeps a container handed over in service while its workload is updated

## 0.3.212 - 2026-10-04

- ui: the Konami code reveals a Bookmarks tab, a list of links kept in the browser's local storage

## 0.3.211 - 2026-10-02

- collection: seapathalloc bdafd6e6, seapath_update_debian tells a cluster member by its corosync authkey, so a standalone machine is no longer put in standby

## 0.3.210 - 2026-10-01

- fix: pull a restored image archive with rsync rather than fetch
- docs: say what the backups take, the guests and the containers
- collection: seapathalloc d9061bff, backup_restore describes the guests and the containers

## 0.3.209 - 2026-10-01

- collection: seapathalloc 93500219, the definition a workload records on its RBD image holds its delivery folder

## 0.3.208 - 2026-10-01

- fix: write a workload into a cluster_containers left empty

## 0.3.207 - 2026-10-01

- feat: restore a container workload whole from its backup alone

## 0.3.206 - 2026-10-01

- feat: restore a removed container workload whole from the Backup page

## 0.3.205 - 2026-10-01

- revert: drop declaring a removed container workload again

## 0.3.204 - 2026-10-01

- feat: declare a removed container workload again

## 0.3.203 - 2026-10-01

- feat: remove a container workload from the Containers page

## 0.3.202 - 2026-10-01

- fix: name the container workloads on the Backup page, keep a cleared setting

## 0.3.201 - 2026-10-01

- feat: back up and restore the state of the container workloads

## 0.3.200 - 2026-09-30

- feat: force a standalone guest off when it ignores ACPI

## 0.3.199 - 2026-09-29

- fix: do not report this machine's pending reboot as an unfinished update

## 0.3.198 - 2026-09-28

- feat: set up PTP from a wizard on the inventory page

## 0.3.197 - 2026-09-28

- fix: refuse a run whose role would ignore its variable

## 0.3.196 - 2026-09-28

- build: ship the collection of seapathalloc at 22146d4

## 0.3.195 - 2026-09-27

- fix: ban the declared node when a move leaves it
- feat: apply an update or new site values in one gesture
- style: format deliveries.py with black

## 0.3.194 - 2026-09-27

- feat: keep the site's configuration apart from a delivery
- fix: give the controller lxml for the checks of a workload
- fix: move an installation's file into site/ under its own name

## 0.3.193 - 2026-09-27

- fix: widen the containers page to the guest table's width

## 0.3.192 - 2026-09-27

- fix: let the delivery picker offer a .tar.gz

## 0.3.191 - 2026-09-27

- feat: read a guest's preferred_host from seapath-preferred
- feat: ask a delivery's placement, and start a workload again from nothing

## 0.3.190 - 2026-09-27

- feat: install a container delivery from its archive, and edit its values
- fix: read a container's preferred_host against the rule in force

## 0.3.189 - 2026-09-27

- feat: show every file a container is made of

## 0.3.188 - 2026-09-27

- build: ship the collection of seapathalloc at 197cfef

## 0.3.187 - 2026-09-27

- feat: read and declare the containers of cluster_containers

## 0.3.186 - 2026-09-26

- fix: keep a guest's disks when the exporter publishes them as 0

## 0.3.185 - 2026-09-26

- fix: follow the seapath_alloc rename of vm_pinning_profile

## 0.3.184 - 2026-09-24

- fix: say on a playbook's card what its launch will ask for

## 0.3.183 - 2026-09-24

- fix: keep the top bar's right half in place on a narrow window

## 0.3.182 - 2026-09-24

- fix: follow the seapath_alloc and seapath_webui role renames

## 0.3.181 - 2026-09-24

- fix: refuse a pinning profile with an unknown isolation

## 0.3.180 - 2026-09-23

- feat: reboot this machine from the Node page
- fix: widen the VMs page so the guest table's last buttons show
- docs: reshoot the README, with the Usage and Logs pages

## 0.3.179 - 2026-09-23

- feat: keep the Usage page's five minutes in the service

## 0.3.178 - 2026-09-23

- feat: a Usage page with each machine's CPU, memory, disks and network

## 0.3.177 - 2026-09-23

- fix: stop showing a guest's disks as 0 B when a scrape fails

## 0.3.176 - 2026-09-23

- feat: show each guest's vCPUs, memory and disk size on the VMs page

## 0.3.175 - 2026-09-23

- fix: offer a guest's graphic console only when it has a VNC display

## 0.3.174 - 2026-09-22

- feat: choose a machine's CPU allocation strategy from the pool

## 0.3.173 - 2026-09-22

- feat: a guest's domain or profile change is one run, restart included

## 0.3.172 - 2026-09-22

- feat: a pinning profile is written without the VM deployment

## 0.3.171 - 2026-09-22

- fix: a standalone guest's serial console runs virsh console
- fix: ask only the cluster members for Pacemaker and Ceph
- feat: the top bar says the inventory's mode beside the node's
- feat: edit a standalone guest's domain and pinning profile

## 0.3.170 - 2026-09-21

- feat: a pinned guest has a colour of its own on the VMs page

## 0.3.169 - 2026-09-21

- feat: read a machine through its metrics proxy, one path per exporter

## 0.3.168 - 2026-09-21

- fix: a run reaches this node by an address that came up after the start

## 0.3.167 - 2026-09-21

- fix: a pattern that matches nothing reads as no entry
- fix: the Logs link on a guest row is the size of its buttons

## 0.3.166 - 2026-09-21

- fix: the version button shows its tick and hides its arrow

## 0.3.165 - 2026-09-21

- fix: a sign in after an expired session asks for updates again
- fix: the version glyph moves while the registry is asked

## 0.3.164 - 2026-09-20

- fix: read a moving guest on the node it runs on

## 0.3.163 - 2026-09-20

- fix: the version button says its two quiet states as a glyph

## 0.3.162 - 2026-09-20

- feat: read a machine through its collector when it has one

## 0.3.161 - 2026-09-20

- feat: read the whole journal, and the units an operator names

## 0.3.160 - 2026-09-20

- feat: read the journal of every machine from one page

## 0.3.159 - 2026-09-20

- fix: a table too wide for a phone is read as a list of records

## 0.3.158 - 2026-09-19

- fix: say what an update does to the guests of a machine it does not reboot

## 0.3.157 - 2026-09-19

- feat: check for a newer version when a session opens

## 0.3.156 - 2026-09-19

- fix: offer the graphic console from the domain XML Ceph holds

## 0.3.155 - 2026-09-19

- feat: open a guest's graphic console from the VMs page
- fix: let the version button ask again after an up to date answer

## 0.3.154 - 2026-09-19

- feat: check the machines in the same run as their update
- fix: close the backup settings once they are saved
- feat: check and upgrade this service from the top bar

## 0.3.153 - 2026-09-19

- feat: reboot a machine on update only when it gets a new kernel

## 0.3.152 - 2026-09-19

- docs: show the Updates page in the README

## 0.3.151 - 2026-09-19

- fix: keep a tag on the Updates page whole on one line

## 0.3.150 - 2026-09-19

- feat: let the machine serving the page update itself, alone

## 0.3.149 - 2026-09-19

- docs: describe the update playbook as seapathalloc now has it

## 0.3.148 - 2026-09-19

- fix: wrap a docstring line ruff refused

## 0.3.147 - 2026-09-18

- docs: record why the root of a member was never unmounted

## 0.3.146 - 2026-09-18

- docs: record why a member booted its previous kernel

## 0.3.145 - 2026-09-18

- fix: say before an update whether a machine has room for its snapshot

## 0.3.144 - 2026-09-18

- feat: check the machines for software updates, and update them

## 0.3.143 - 2026-09-18

- fix: measure a backup directory not created yet on the server

## 0.3.142 - 2026-09-18

- fix: open the backup connection details below the other cards

## 0.3.141 - 2026-09-18

- fix: read the backup server's room from df alone

## 0.3.140 - 2026-09-18

- fix: keep "Where the time went" on a finished run
- docs: the README shows the Backup page, and every image the new top bar

## 0.3.139 - 2026-09-18

- feat: list where the staging can go, and choose one with a click

## 0.3.138 - 2026-09-18

- fix: offer only a local disk's file system for the staging

## 0.3.137 - 2026-09-18

- feat: create a local volume by a run, and keep nothing in the inventory

## 0.3.136 - 2026-09-18

- fix: list the pool's images through sh, the one command sudo allows

## 0.3.135 - 2026-09-18

- fix: measure the backup volume on a member, selected images only

## 0.3.134 - 2026-09-18

- feat: list the backups in a window, and restore from it

## 0.3.133 - 2026-09-18

- feat: say whether a full backup fits, on the staging and on the server

## 0.3.132 - 2026-09-18

- fix: hold the reading guard to its new wording in the tests

## 0.3.131 - 2026-09-18

- fix: keep the Backup page off the automatic reading

## 0.3.130 - 2026-09-18

- fix: run the backups and read the server on one named member
- feat: show whether the staging directories exist and their room
- feat: give the staging directories a local volume of their own
- feat: set up the members' connection to the backup server

## 0.3.129 - 2026-09-17

- fix: count the snapshots a guest reads in the backup estimate

## 0.3.128 - 2026-09-17

- fix: read the backups over one ssh instead of a run that could hang

## 0.3.127 - 2026-09-17

- fix: name the backup variables the way ansible-lint requires of the role

## 0.3.126 - 2026-09-17

- fix: wrap the console window's head so the way out stays in it
- fix: leave a window's form fields the width the window gives them
- docs: say what 0.3.125 actually carried

## 0.3.125 - 2026-09-17

- fix: wait for a run's listeners rather than for its lock, in the tests
- fix: a responsive pass over the windows and the two page layouts, which
  the commit above carried without naming: the head of a run window, the
  rows of buttons, the Inventory and Runs layouts, and the form rules the
  Add a VM and Add a container windows had never received

## 0.3.124 - 2026-09-17

- fix: keep the scripts' own defaults out of the backup settings form

## 0.3.123 - 2026-09-17

- fix: say why the backup server's directory needs its trailing slash

## 0.3.122 - 2026-09-17

- fix: read /etc/backup-restore.conf, and measure the volume on demand

## 0.3.121 - 2026-09-17

- feat: port the backup_restore role onto a Backup tab

## 0.3.120 - 2026-09-17

- feat: offer the files a guest came from on its own row

## 0.3.119 - 2026-09-16

- feat: open a container's quadlet, and place one the cluster holds

## 0.3.118 - 2026-09-16

- feat: hide the VMs Creation column where it would be empty on every row

## 0.3.117 - 2026-09-16

- fix: wipe a run's seed copy before the record says the run ended

## 0.3.116 - 2026-09-16

- feat: keep a guest's root password out of the inventory entirely
- fix: drop the VMs column that read "left alone" on every row

## 0.3.115 - 2026-09-16

- docs: list what a root password has to be checked on a machine for

## 0.3.114 - 2026-09-16

- feat: allow a live migration on a guest unless it is unchecked
- feat: give a guest a root password for its console

## 0.3.113 - 2026-09-16

- fix: read a placement against where the guest is running

## 0.3.112 - 2026-09-16

- test: wait for the run lock rather than for the record alone

## 0.3.111 - 2026-09-16

- feat: say a guest's placement in the colour of its node name

## 0.3.110 - 2026-09-15

- feat: open a guest's serial console with vm-mgr console

## 0.3.109 - 2026-09-15

- docs: say what the ansible account's sudo actually allows

## 0.3.108 - 2026-09-15

- feat: open the console on another machine or a guest of the inventory

## 0.3.107 - 2026-09-15

- feat: offer passwordless sudo to the account a guest's seed creates

## 0.3.106 - 2026-09-15

- fix: a guest declared after a last line with no newline

## 0.3.105 - 2026-09-15

- feat: ping the address a new VM is given before creating it

## 0.3.104 - 2026-09-14

- fix: the login page fits a phone screen

## 0.3.103 - 2026-09-14

- fix: the top bar wraps on a phone screen

## 0.3.102 - 2026-09-14

- docs: the VMs image shows Delete files where Forget was

## 0.3.101 - 2026-09-14

- fix: the Delete files button leaves Metadata on screen
- ci: the image builds beside the tests, from a layer cache

## 0.3.100 - 2026-09-14

- fix: the run window reads the page again once a deployment run forgot

## 0.3.99 - 2026-09-14

- feat: a deployment run forgets how it created a guest, and the row deletes its files

## 0.3.98 - 2026-09-14

- docs: the VMs image shows a seeded guest and Forget

## 0.3.97 - 2026-09-14

- test: the suite runs one worker per core
- docs: the README shows the run window, the machine choice and cloud-init

## 0.3.96 - 2026-09-13

- feat: a created VM can forget how it was created
- feat: the tab title names the machine and the page

## 0.3.95 - 2026-09-13

- feat: a declared VM installs packages and accepts its host key

## 0.3.94 - 2026-09-13

- fix: the host key scan reaches the guests again

## 0.3.93 - 2026-09-13

- feat: a disabled cluster guest can be deleted for good

## 0.3.92 - 2026-09-13

- fix: the conformance tab counts the machines that carry a finding

## 0.3.91 - 2026-09-13

- feat: a conformance answer can be ignored in this browser

## 0.3.90 - 2026-09-13

- fix: the seed installs the site key too, so any node reaches the guest
- fix: the guest measurement panel shows every key a run offers

## 0.3.89 - 2026-09-12

- fix: a brought XML gives the seed its MAC, and names itself right
- fix: one XML or template serves many guests, and the MAC stays unique

## 0.3.88 - 2026-09-12

- feat: a guest asking for a cloud-init seed can be seeded from here
- feat: a VM is given its network on the page that declares it
- feat: a guest declared here can be logged into by runs from its first boot
- feat: guests are declared from one image, and the table says where each is

## 0.3.87 - 2026-09-12

- fix: the same defect, looked for and found in three more places

## 0.3.86 - 2026-09-12

- fix: the Runs page reads the history once, and a list answers what a list needs

## 0.3.85 - 2026-09-12

- fix: the Node and Inventory pages are drawn from what this browser kept too

## 0.3.84 - 2026-09-12

- fix: a panel is drawn from what this browser last read, and says so

## 0.3.83 - 2026-09-12

- fix: a page asks each question once, and a reading asks the machines

## 0.3.82 - 2026-09-12

- fix: a navigation inside a release fetches the document and nothing else

## 0.3.81 - 2026-09-12

- docs: refresh Real time screenshots, add the guest latency view
- docs: reshoot conformance on 0.3.80, document the screenshot recipe

## 0.3.80 - 2026-09-12

- fix: a check that shows a measurement compares its answer

## 0.3.79 - 2026-09-12

- feat: a run is watched over the page that launched it

## 0.3.78 - 2026-09-12

- fix: an unreachable host says what SSH answered, and a guest key can be accepted

## 0.3.77 - 2026-09-12

- fix: the interrupt row asks where the process bus interrupts are
- feat: nics_affinity is checked against the isolated set when it is written
- fix: the top bar keeps its switch and its identity from page to page
- fix: a host nothing could reach is not reported as a task failure

## 0.3.76 - 2026-09-12

- fix: the narrowing reaches Ansible, and not only the recorded command
- fix: the vCPUs of a guest are chosen from a list, like a machine's CPUs
- fix: a tuned profile shipped by the distribution reads as installed

## 0.3.75 - 2026-09-12

- feat: the latency is measured inside a guest, over the operator's key

## 0.3.74 - 2026-09-11

- feat: a guest declared by a failed attempt can be declared again

## 0.3.73 - 2026-09-11

- feat: the pinning profile field offers a basic profile

## 0.3.72 - 2026-09-11

- fix: an upload refused by a reverse proxy says so

## 0.3.71 - 2026-09-11

- fix: the guest filter counts the rows of the table it sits on

## 0.3.70 - 2026-09-11

- feat: a cluster guest can be disabled and enabled, and filtered
- feat: the real time conformance reads the clock and the PTP level
- feat: the measurement tabs name the tool behind them

## 0.3.69 - 2026-09-10

- fix: the update panel offers the apply the inventory already asks for

## 0.3.68 - 2026-09-10

- feat: the machines a run plays are chosen before Apply, by checkbox

## 0.3.67 - 2026-09-10

- fix: the completion stops offering four other collections

## 0.3.66 - 2026-09-10

- feat: a run leaves the guests out, and can be narrowed

## 0.3.65 - 2026-09-09

- feat: the seed proposes a resolver instead of none

## 0.3.64 - 2026-09-09

- feat: the completion offers what the installed collection declares

## 0.3.63 - 2026-09-09

- fix: the completion list opens under the line it completes

## 0.3.62 - 2026-09-09

- docs: the README describes the editor as it is drawn today

## 0.3.61 - 2026-09-09

- feat: the editor completes a variable name where one is being typed
- fix: a commit sha that is all digits is not offered as a newer version

## 0.3.60 - 2026-09-09

- fix: a variable the inventory itself reads is read by something

## 0.3.59 - 2026-09-09

- fix: the assistant reads the collection before saying nothing reads a name

## 0.3.58 - 2026-09-09

- feat: the inventory editor says what no role reads, behind a switch

## 0.3.57 - 2026-09-09

- feat: the panels that carry Read again can take it on a timer, from a
  switch in the top bar

## 0.3.56 - 2026-09-09

- fix: the API docs page finds its specification behind a reverse proxy

## 0.3.55 - 2026-09-09

- ci: the Docker Hub description step follows the other actions to Node 24

## 0.3.54 - 2026-09-09

- feat: the service names the variables a SEAPATH inventory is written in,
  answered by `GET /inventory/vocabulary`

## 0.3.53 - 2026-09-09

- feat: a panel that ages is read again where it is, without a page reload
- docs: D37 records the control, and why it is manual for now

## 0.3.52 - 2026-09-09

- fix: the ACPI check reads a path the container can see

## 0.3.51 - 2026-09-09

- fix: a machine has one reading of itself, whichever node serves the page
- docs: D36 narrows D27, the local node is judged on its exporter

## 0.3.50 - 2026-09-09

- fix: a guest reports its state in the same words on both kinds of machine
- docs: the README explains the two measurement forms

## 0.3.49 - 2026-09-09

- feat: the inventory editor shifts a block, keeps an indentation and comments
  one out

## 0.3.48 - 2026-09-09

- fix: the VMs page fits a screen, and its badge fits a line

## 0.3.47 - 2026-09-09

- fix: a button and a field are the size of the text beside them
- fix: the two Inventory lines stay inside their column
- fix: the header paints the node this browser already saw

## 0.3.46 - 2026-09-09

- fix: the credentials window on Deployment waits to be asked
- feat: Escape dismisses the window on top, on every page
- feat: the Inventory page fits a screen, the machines and the history in a
  window each
- feat: a run's per host counts fold, and its timings open in a window

## 0.3.45 - 2026-09-08

- feat: the whole interface at four fifths, which is how it was being read
- feat: the top bar stays put on a page that scrolls
- feat: the two deployment panels open in a window instead of folding the page

## 0.3.44 - 2026-09-08

- fix: a pin moves the tag where the inventory keeps it, group included

## 0.3.43 - 2026-09-08

- fix: the image is decided by the commit, not by the day it was built
- docs: the deployment page describes the workflow that runs today

## 0.3.42 - 2026-09-08

- feat: tell the browser what a page of this service may do

## 0.3.41 - 2026-09-07

- fix: the resources card counts the active ones instead of assuming

## 0.3.40 - 2026-09-06

- fix: a placement says which node, and never the one it is already on

## 0.3.39 - 2026-09-06

- docs: the README says the inventory travels, and drops what is not there
- feat: a resource is placed on a named node, and a node is emptied

## 0.3.38 - 2026-09-06

- feat: the containers a site deploys are read, declared and started

## 0.3.37 - 2026-09-06

- fix: a node with no git is replicated to through its own container

## 0.3.36 - 2026-09-06

- feat: the whole cluster's resource history is cleared in one act

## 0.3.35 - 2026-09-06

- feat: a resource is refreshed from the page that reports its failures

## 0.3.34 - 2026-09-06

- fix: forcing a replication reaches the files, and the helper only needs git

## 0.3.33 - 2026-09-06

- fix: a replication reaches the files of the machine it is sent to
- docs: the service says what it writes, rather than what it never does

## 0.3.32 - 2026-09-06

- fix: the add form follows the deployment it is told
- ci: the Docker Hub page follows the image that was just published
- feat: the inventory reaches the other machines when an operator asks

## 0.3.31 - 2026-09-06

- fix: a page loads the script its own version served, and says when it cannot
- fix: the catalogue answers on a machine with no ansible account

## 0.3.30 - 2026-09-06

- feat: read what libvirt says, for the guests Pacemaker does not answer for

## 0.3.29 - 2026-09-06

- fix: stop saying a standalone guest is not deployed
- test: assert the runtime note where Pacemaker actually answers

## 0.3.28 - 2026-09-06

- feat: a guest says which deployment creates it, and everything follows

## 0.3.27 - 2026-09-06

- fix: a variable outside the model is written, rather than silently dropped
- feat: the version the registry holds is offered as a pin and an apply

## 0.3.26 - 2026-09-06

- fix: a guest is placed on a cluster member that runs libvirt, and not on any host

## 0.3.25 - 2026-09-06

- fix: the real time profile is not a cluster feature, and say what disk_bus is

## 0.3.24 - 2026-09-05

- feat: ask for what a creation bakes in, where it is still cheap

## 0.3.23 - 2026-09-05

- feat: confirm a metadata removal, and add a VM in its own window

## 0.3.22 - 2026-09-05

- refactor: ask Ceph for the metadata instead of asking a machine to ask it

## 0.3.21 - 2026-09-05

- feat: read and edit a guest's RBD image metadata from the VMs page

## 0.3.20 - 2026-09-05

- feat: start and stop a guest from the VMs page

## 0.3.19 - 2026-09-05

- feat: reviewed catalogue entries for the two VM deployment playbooks
- feat: add a VM from the VMs page, in one act

## 0.3.18 - 2026-09-05

- fix: the libvirt XML a guest names is a file the page looks for

## 0.3.17 - 2026-09-05

- style: quote the workflow assertion the way black wants it
- fix: read the VMs group as guests rather than as machines
- feat: a VMs page, joining what is declared to what is running

## 0.3.16 - 2026-09-05

- build: label the image, so a machine can recognise its own old versions

## 0.3.15 - 2026-09-05

- feat: add a Cluster page, reading Pacemaker and Ceph from their exporters
- fix: say in green that a firmware measurement came back clean

## 0.3.14 - 2026-09-05

- refactor: name the System page after what it does, Deployment

## 0.3.13 - 2026-09-05

- docs: bring the README up to the pages the service now has
- ci: retry prepare.sh, so a galaxy timeout does not fail a build
- fix: keep the conformance matrix at the width the pool answered with
- fix: show the real time page's timestamps in the browser's timezone
- fix: say what a machine printed when hwlatdetect brought back no report

## 0.3.12 - 2026-09-05

- feat: give each real time panel the screen, and summarise it on its tab

## 0.3.11 - 2026-09-05

- fix: a console is root, so require admin to open one
- fix: name the machine in an inventory validation warning

## 0.3.10 - 2026-09-05

- fix: give the histogram ramp a name the chart does not already use
- fix: stack the "this node" tag under the hostname it marks

## 0.3.9 - 2026-09-05

- feat: draw the UI in the system's palette, with a switch

## 0.3.8 - 2026-09-05

- fix: order the real time nodes by name

## 0.3.7 - 2026-09-04

- feat: seed the image reference from the quadlet the machine boots on
- feat: run the conformance checks on every machine of the cluster

## 0.3.6 - 2026-09-04

- feat: emit every URL relative, so a proxy can serve this under a prefix

## 0.3.5 - 2026-09-04

- fix: name the cookies after the node, so two tunnels can coexist
- fix: give the measurement panel the room a cluster's results need

## 0.3.4 - 2026-09-04

- feat: group the histogram, check every node's isolation, detail every core

## 0.3.3 - 2026-09-04

- feat: read the seapath-alloc pool of every node, and aggregate the cluster

## 0.3.2 - 2026-09-04

- fix: a measurement run could be launched and never relaunched

## 0.3.1 - 2026-09-04

- Merge branch 'realtime': absorb rtperfui as a Real time page
- feat: lay the Real time page out as one screen

## 0.3.0 - 2026-09-04

- fix: move the clone layer's cache key when the branch moves
- ci: publish the version tag the quadlet pins
- feat: absorb rtperfui as a real time page
- feat: carry hwlatdetect, and drop the per VM CPU map

## 0.2.0 - 2026-09-04

- fix: name the node, not the container, in the certificate
- feat: self trust, and the inventory repository
- feat: M1, a machine configured from a browser with no control machine
- fix: run the Ansible this image pins, not the one PATH happens to offer
- bug fixes
- bug fixes
- bug fixes
- refactor: the time reading shrinks to the PTP clock list
- refactor: unit states and the journal are the exporter's job
- refactor: drop the tuned profile reading
- refactor: the quadlet after the observation plane moved out
- doc: record the boundary, not just the deletion
- doc: say what M5 does to vmmgrapi, and what it does not
- feat: refuse to rewrite an inventory this service cannot reproduce
- doc: the adoption rule, checked on a real cluster
- feat: import an inventory, and edit it without rewriting it
- feat: hold the site key, so one node can drive the others
- feat: edit the inventory in the page, machine by machine or as a file
- refactor: one page for what machines should be, one for making it so
- fix: say once what blocks every playbook, instead of thirteen times
- doc: iterating from a source checkout on a node, and its three gaps
- doc: state which gap matters instead of teasing it
- fix: a run that never started is a failure, and it says why
- fix: netaddr belongs in requirements.txt, not in two Dockerfile stages
- fix: static assets revalidate, so an upgraded node stops serving old code
- feat: show where a run spent its time, and stop asking for a typed name
- feat: name a task the way Ansible names it, and show what a debug printed
- fix: a debug task is ansible.builtin.debug, not debug
- feat: a run records the collection it ran, branch included
- fix: jmespath belongs in requirements.txt, like netaddr before it
- fix: two of the previews on offer could only crash
- feat: say which machine leaves the cluster, from a list
- fix: relaunch asked for a typed name, and dropped what the run was given
- feat: the image carries the branch the catalogue needs
- feat: every push to main builds and publishes the image
- docs: check 13 passed on elabo1
- fix: the Apply list never said which playbook a row runs
- ci: the actions were being forced onto Node 24
- fix: the image had no rsync, so synchronize failed on every host
- fix: rsync was given the wrong key, and waited for a password
- docs: name the task that forgets use_ssh_args, not every role
- docs: the task carries use_ssh_args upstream now
- feat: carry the files the inventory names, and mount them for a run
- fix: say which machines a run plays, on the card that launches it
- fix: the host table said failed=1 under a recap saying failed=0
- feat: open a terminal on this machine, from the node view
- docs: CLAUDE.md points at AGENTS.md
- fix: the console asked for a terminal the key was not allowed
- feat: the inventory tab is an editor over the folder
- feat: the system panel is one playbook and a picker
- feat: the playbook list is the collection, read
- feat: the five prerequisites playbooks are reviewed entries
- feat: filter the prerequisites by distribution, and fit three pages on a screen
- fix: give the node page's width to the disks, cap the network table
- fix: shorten the run detail card by a tenth
- docs: show the four pages in the README
- fix: bind the listen socket to the administration address
- fix: keep the waiting cursor for the buttons that are waiting
- fix: the seed inventory names the administration account
- fix: show the command line of a run while it is going
- fix: declare the dark canvas before the stylesheet is fetched
- fix: read every reboot switch, and decline the reboot by default here
- fix: the network entry accepts the reboot switch it offers
- fix: carry the styles in the document instead of fetching them
- docs: record D23, how a playbook update reaches a running node
- feat: run the site's collection when the node carries one
- feat: install a collection on the node, without an image
- feat: say which version of this service the inventory asks for
- fix: read cluster membership from the authkey, not from corosync.conf

## 0.1.0 - 2026-08-11

- doc: specify seapath-webui, a node local UI over the Ansible logic
- feat: M0, skeleton, authentication and the read only node view
