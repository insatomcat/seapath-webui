<!--
Copyright (C) 2026, RTE (http://www.rte-france.com)
SPDX-License-Identifier: CC-BY-4.0
-->

# Working agreement for seapath-webui

Read [SPEC.md](SPEC.md) first, then [docs/inventory.md](docs/inventory.md). This
file is only about how to work here.

## The rule that overrides everything

**This service never configures a machine directly.** It writes two things: the
inventory repository, and the trust material, meaning its own keys and
certificates under `/etc/seapath/webui/` plus the `authorized_keys` of the
`ansible` account. Everything else on a host is changed by an Ansible run,
through the upstream roles, unchanged.

There is exactly one exception on a SEAPATH machine, and it is bounded: at
first boot the service appends its own key to the `ansible` account's
`authorized_keys`, provisioning the trust it needs to reach even its own
machine. Without it nothing can converge at all, not even a standalone node.
Append, never rewrite: that file arrives from the ISO carrying the site key,
and clobbering it locks out any conventional Ansible control machine. Do not grow this exception. Anything else
that tempts you to write to a host is a variable in the inventory and a
playbook.

The second one sits outside SEAPATH altogether and is bounded the same way:
the cluster members' backup keys are appended to the `authorized_keys` of the
account on the backup server, with that account's password typed once by an
operator, after the server's host key was confirmed. No playbook reaches that
server, since it is not in the inventory, and it is trust material. Append,
never rewrite, and nothing else on that server. D57 records it.

The link probe of the cluster wizard changes the state of a machine's ports
through no upstream role, and it is bounded the same way. It is a generated
play behind a confirmation naming the machines and the ports. It brings up the
listed ports that are down, with no master and no address, sends three
Ethernet frames of ethertype `0x88B5` on each of those and on no other, listens
on the listed ports, and brings them back down in an `always` block. No file is
written on the machine and no other property of a link changes. Do not grow it
into configuring a port: that is `network_systemdnetworkd` reading the
inventory. D83 records it.

If you find yourself writing `/etc/corosync/corosync.conf`, calling
`corosync-keygen`, running `cephadm`, or restarting a host service from Python,
stop. The answer is a variable in the inventory and a playbook. That is not a
stylistic preference: it is the property that makes SEAPATH infrastructure as
code, and it is why the roles you would be duplicating are the ones the CI
tests.

An act made once rather than a state kept is still a run of an upstream role
or script, but its values are given to that run and recorded with it rather
than committed as desired state: a backup, a restore, a new partition. An
inventory entry for something that is never applied again only describes the
machine, and drifts from it. D53 and D58 record the two cases.

## Consequences to keep in mind

- The target machines are live electrical substation hypervisors. An apply can
  restart services under running VMs. Confirmations name the impacted machines.
- Latency is the product. `isolcpus` and the tuning variables are edited in the
  inventory like any other, and the ceremony sits where a machine actually
  changes: the apply confirmation names the disruption and the machines. The
  service itself stays on housekeeping CPUs.
- The inventory is the audit trail. Every commit carries the authenticated user
  and a generated message. Never write to the repository outside the commit
  path.
- Never log a secret. The corosync authkey is handled entirely by the role over
  the SSH mesh and must never pass through this service.

## Stack and layout

Python 3.11, FastAPI, uvicorn, Jinja2 templates, vanilla JS, `ansible-runner`.
No Node build step in production, same as `rtperfui` and `claudewebui`.

```
app/
  __main__.py        entry point: TLS material, console banner, then uvicorn
  main.py            app factory, router mounting, lifespan
  core/              settings, logging, errors, auth, sessions, security, tls
  hosts/             the host adapters and their fakes
  cluster/           what the other machines publish: the exporter fan-out and
                     its parsers, for the CPU pool, the tuning, the systemd
                     units, Pacemaker, Ceph, and what machines, guests and
                     containers consume
  console/           the shell this node serves over its own SSH path
  inventory/         git repository, schema, validation, discovery, forms
  trust/             SSH key provisioning, the site key, host keys, revocation
  runs/              ansible-runner driver, event stream, artefacts
  services/          node.py, realtime.py, cluster.py, storage.py, vms.py,
                     containers.py, backup.py, software.py, usage.py
  api/v1/            routers, one module per resource
  ui/                Jinja templates and static assets
packaging/           the PAM service file the image ships
tools/               release, which cuts a version, and the lint of the page scripts
tests/               pytest, fakes, fixtures
Dockerfile
seapath-webui.container
requirements.txt
```

Host access is confined to two adapters, both under `app/hosts/`: an SSH and
`ansible-runner` adapter for everything that changes a machine, and a read only
adapter describing what the machine **is**, which is what the seed inventory is
written from and what the node view reports. `app/hosts/remote.py` is the
second one reaching a machine that is not this one: one `ssh`, one command, its
output, for the readings no exporter can answer, which are what a backup
server holds and what a machine is before it joins a cluster. It connects as a
run connects and reads only. See D54 and D82. `app/hosts/survey.py` is that
second reading: its output is written back into a tree and read by the same
reader, so another machine is parsed by the code that parses this one.
`app/hosts/neighbours.py` finds those machines by the port this service
answers on, and never by SSH.

What a machine is *doing* is not read here at all: every node runs
`prometheus-node-exporter`, and D13 in [decisions.md](docs/decisions.md)
records why that boundary is worth defending. Every adapter has a fake
implementation, and the whole test suite runs against the fakes, on a laptop,
with no cluster and no libvirt.

Two rules keep that promise true rather than aspirational. The read only
adapter takes its filesystem root as a parameter, so its parsers are exercised
against a recorded `/proc` and `/sys` tree rather than the developer's machine.
And it never shells out directly: commands go through an injected runner, which
keeps the list of commands the service may run short and reviewable in one
place, and lets a test replay recorded output.

## Style

- English for code, comments, docs, commit messages and UI strings.
- **Never use the em-dash character.** Use a hyphen, a colon, parentheses, or
  two sentences.
- SPDX headers everywhere: `Apache-2.0` for code, `CC-BY-4.0` for docs.
- Comments explain why, not what. No TODO owners, no reference to uncommitted
  work, no hint that an AI wrote the code.
- `black` and `ruff` defaults, type hints on public functions, checked by
  `mypy`.

## Tests

- Inventory: golden file tests on the generated YAML for the reference
  topologies, and a test asserting `ansible-inventory --list` parses it. The
  generated inventory must be equivalent to the hand written example, because
  that equivalence is the product claim.
- Validation: one test per rule, both the accepting and the refusing case.
- Trust: the generated `authorized_keys` line byte for byte, and revocation
  removing exactly the intended keys. One test must start from an
  `authorized_keys` containing the ISO's site key and assert it is still there,
  untouched, after provisioning and after revocation. Fingerprint mismatch,
  expired and replayed tokens join them with the exchange of
  `docs/cluster-join.md`, once it is built.
- Runs: the exact `ansible-runner` invocation for each exposed playbook, and the
  mapping from Ansible events to the progress model, including a run that is
  interrupted without a final status.
- Backup: the exact argument list each `backup_restore` script is called with,
  since that list is the whole of what reaches a machine, and the refusals
  around the two staging directories, since `backup_full.sh` empties one of
  them with `rm -rf` and checks nothing itself.
- Page scripts: `tests/pages`, run by Node in jsdom against the documents this
  service renders, through `tests/test_page_scripts.py`. `npm ci` in
  `tests/pages` once, or they are skipped. The node answers when the test says
  so, because what breaks there is order: an answer that comes back for the
  guest opened before, a reading that fails, a connection that drops.

While iterating on a change, run the test files that cover it
(`pytest tests/test_vms.py`). Run the whole suite once, when the change is
done and before committing, rather than after every edit. It runs in parallel
by default; `-n0` runs it serially.

## Screenshots

The README images under `img/` are shot against a live deployment. When a UI
change makes one stale, redo it with the recipe in
[docs/screenshots.md](docs/screenshots.md): the frame every image shares, the
per-view capture the Real time page needs, and the file numbering. The
credentials are supplied out of band and never committed.

## Definition of done for a milestone

1. Endpoints implemented and documented in `docs/api.md`, visible in OpenAPI.
2. UI screens usable without reading the API docs, failure paths included.
3. `pytest` green against the fakes.
4. Manual validation on a real machine written up in `docs/validation.md`.
5. **The acceptance criterion that matters**: export the inventory the UI
   produced, run the same playbooks from a conventional Ansible control machine,
   and observe no change. If that passes, infrastructure as code survived. If it
   does not, something in the service configured a machine behind Ansible's
   back, and that is a bug of the highest severity here.

## Do not

- Do not reimplement a role, a template, or `vm_manager` logic.
- Do not add a database. The inventory is git, the cluster state is corosync,
  Pacemaker and Ceph, and the run history is files.
- Do not request `--privileged`, the podman socket, or `--pid=host` in the
  quadlet. Needing one of those means the design was violated somewhere above.
