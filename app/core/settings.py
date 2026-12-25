# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Runtime settings, read from the environment.

Every path is configurable because the test suite must run on a laptop with no
SEAPATH machine anywhere: `host_root` in particular lets the read only adapter
be pointed at a recorded `/proc` and `/sys` tree instead of the real one.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SEAPATH_WEBUI_",
        env_file=None,
        extra="ignore",
    )

    # Listen socket. `auto` binds the address of the interface carrying the
    # default route, which is the administration address the inventory calls
    # `ip_addr`. A substation hypervisor also sits on the networks that carry
    # sampled values and the storage traffic, and this UI has no business
    # answering on those, so the wildcard is never the default: a fresh ISO
    # resolves the address at start, and the Ansible role substitutes the one
    # the inventory holds once it exists.
    bind_address: str = "auto"
    port: int = 8006

    # Service state. This directory and the inventory repository are the only
    # two places on the host the service ever writes, plus the `authorized_keys`
    # of the `ansible` account from M1 on.
    state_dir: Path = Path("/etc/seapath/webui")

    # Root of the host filesystem as seen from this process. Always "/" in the
    # container, a fixture tree in the tests.
    host_root: Path = Path("/")
    # Where the host's whole /etc is readable. The quadlet mounts it there for
    # PAM, and the real time reading takes the tuned profile out of the same
    # mount rather than asking for one of its own. A source checkout and the
    # tests point it at their own tree.
    host_etc_root: Path = Path("/run/host/etc")
    # Where every SEAPATH node serves its metrics. `deploy_prometheus_exporters`
    # puts node_exporter here and PROMETHEUS.md tells a site to scrape it, so
    # the CPU pool is read from the port a cluster already has open rather than
    # from a new one.
    node_exporter_port: int = 9100
    # Where `deploy_prometheus_exporters` puts libvirt-exporter, on every
    # machine of the `hypervisors` group. It is what knows about a guest
    # Pacemaker does not: one on a standalone machine, and one running on a
    # cluster member that no inventory declares.
    libvirt_exporter_port: int = 9177
    # Where `configure_ha` puts ha_cluster_exporter, which is what publishes
    # the state of Pacemaker and Corosync. Same reasoning as above: the port a
    # cluster already has open, asked rather than duplicated.
    ha_cluster_exporter_port: int = 9664
    # Where `deploy_prometheus_exporters` puts prometheus-podman-exporter, on
    # the same `hypervisors` group as libvirt-exporter. What each container
    # consumes, read by the Usage page beside what each guest does.
    podman_exporter_port: int = 9882
    # The Usage page's readings, taken by this service rather than by the
    # browser, so a tab switched away and back finds the minutes it missed.
    # Every `usage_period_seconds`, kept for `usage_window_seconds`, and only
    # while a signed in request arrived in the last `usage_idle_seconds`: a
    # service nobody is using scrapes nothing. See D67.
    usage_period_seconds: float = 5.0
    usage_window_seconds: float = 300.0
    usage_idle_seconds: float = 900.0
    # How long the registry is given to answer when the Deployment page asks
    # which versions of this service exist. Short on purpose: a substation
    # hypervisor may have no route to a registry at all, and the operator
    # asking the question is watching a button.
    registry_timeout: float = 5.0

    # Where the Ceph manager's own Prometheus module listens. Not a SEAPATH
    # choice: it is the module's default, and only the active manager serves
    # it, so every machine is asked and the one that answers is the manager.
    ceph_exporter_port: int = 9283
    # Where `deploy_metrics_proxy` serves all of the above, each on its own
    # path and over TLS, on the machines that carry
    # `deploy_metrics_proxy_enabled`. Those machines answer on nothing else:
    # the role moves their exporters to the loopback, which is the whole point
    # of deploying it.
    metrics_proxy_port: int = 9464
    # The CA every metrics proxy certificate is verified against, for a site
    # that issues them. Left unset, each machine's certificate is read once over
    # the SSH connection a run already makes and pinned under `state_dir`,
    # which is the model the SSH host keys themselves use.
    metrics_proxy_ca_file: Path | None = None

    # How long one scrape of an exporter answers the panels that ask for it.
    # Drawing one page asks several endpoints and several of them ask the same
    # exporter, and a scrape is work for the machine being scraped: node_exporter
    # reads /proc, /sys and every filesystem it can see, on a hypervisor whose
    # CPUs belong to its guests. So one scrape serves the page, and coming back
    # to a page just left costs the cluster nothing.
    #
    # It never stands between an operator and a machine: the reread control and
    # the timer behind it send `fresh=1`, which empties the window first. Set it
    # to 0 to turn it off entirely, which costs a page one scrape per panel.
    # See D45.
    scrape_window_seconds: float = 3.0

    # The inventory repository, separate from the service state so it can be
    # backed up, cloned and exported on its own. A folder rather than a file:
    # it holds `inventory.yaml` and the files that inventory names, which the
    # `upload_extra_files`, `iptables`, `syslog_ng_client` and VM roles all
    # take as ordinary variables.
    inventory_dir: Path = Path("/etc/seapath/inventory")
    # The large files the inventory names, kept out of git. A qcow2 in a
    # repository stays in its history forever, one copy per upload, and takes
    # the export and the clone with it. A run overlays this store under the
    # same root as the repository, so a path resolves the same either way.
    artefacts_dir: Path = Path("/var/lib/seapath-webui/artefacts")
    # Above this, a file is refused by the versioned folder and pointed at the
    # artefacts. Four megabytes takes every configuration file the roles read,
    # and no disk image.
    max_inventory_file_bytes: int = 4 * 1024 * 1024
    # Run artefacts, written as a run progresses.
    runs_dir: Path = Path("/var/lib/seapath-webui/runs")
    # How many runs the node keeps, the newest; older ones are deleted when a
    # run is created and at every start. 0 keeps every one. Three hundred is
    # the history the Software page reads to find each machine's last update,
    # so fewer would empty columns of that page sooner. See D75.
    runs_kept: int = 300
    # Container deliveries between their upload and their installation. On the
    # filesystem of the artefacts, so an image archive moves there by a rename.
    imports_dir: Path = Path("/var/lib/seapath-webui/imports")
    # Where the image installed the seapath.ansible collection, and what a
    # source checkout is pointed at.
    collections_path: Path = Path("/opt/ansible/collections")
    # The site's own collection, under the state volume the quadlet already
    # mounts, so a corrected playbook reaches a node without an image build.
    # It wins whole over the one the image ships, and the two are never
    # stacked: a run records one fingerprint, and a tree assembled from two
    # installs is one no CI has executed. Empty on a node nobody has updated,
    # which is the ordinary case. See D23 in docs/decisions.md.
    site_collections_dir: Path = Path("/var/lib/seapath-webui/collections")
    # The host's sshd configuration, read only, for its public host keys.
    ssh_config_dir: Path = Path("/etc/ssh")
    # The ssh client configuration this service writes for its own runs, so
    # that the ssh commands a role spawns itself are given the same keys as the
    # connection. Root's, and by its absolute path: ssh resolves `~/.ssh/config`
    # through the password database, not through HOME. Inside the container
    # this is the image's own /root, never a path on the host.
    client_ssh_config_file: Path = Path("/root/.ssh/config")

    # The account every Ansible connection targets, including the connection to
    # this very machine. It must match `ansible_user` in the inventory, and the
    # reference inventories say `ansible`. The service never creates it.
    ansible_user: str = "ansible"
    # Looked up with `getent` by the Ansible role and templated into the
    # quadlet, never hardcoded to /home/ansible on a real deployment.
    ansible_ssh_dir: Path = Path("/home/ansible/.ssh")

    # Unix groups granting each role. An account in none of them, and not root,
    # is authenticated but has no access at all.
    admin_group: str = "seapath-admin"
    operator_group: str = "seapath-operator"
    viewer_group: str = "seapath-viewer"

    # PAM service file shipped in the image, so the stack the service
    # authenticates against does not depend on what the host happens to install.
    pam_service: str = "seapath-webui"

    # Extra subject alternative names for the self signed certificate, comma
    # separated. The Ansible role fills this with `ip_addr` and, in a cluster,
    # `cluster_ip_addr`, because the inventory is where those addresses live.
    # It only affects how loudly the browser complains: what the operator
    # verifies, and what the trust exchange pins, is the fingerprint.
    tls_additional_sans: str = ""

    # The console. A terminal in the browser, on the machine this service runs
    # on, over the same ssh path a run uses. A site that wants no shell served
    # from here turns this off, which takes the endpoint away along with the
    # button.
    console_enabled: bool = True
    # The loopback rather than the administration address: the quadlet puts
    # this container in the host network namespace, so 127.0.0.1 is the host's
    # sshd; the self trust names the loopback in its `from=` clause; and
    # `known_hosts` records it at every start. An address change therefore
    # cannot break the console.
    console_target: str = "127.0.0.1"
    # Who may open one. The console reaches the `ansible` account, which may run
    # `/bin/sh` as root with no password, so `sudo sh` makes it root on this
    # machine whatever role opened it.
    # `admin` is therefore the only default that hands out access the role
    # already commands: an admin launches runs, so `ansible-playbook` already
    # runs as that account, with that sudo, on every machine of the inventory.
    #
    # A viewer's whole surface is GET requests and an operator's adds exactly
    # one thing, cancelling a run. For either of them a shell here would be a
    # rise from what they can do to root on a live hypervisor, which is not a
    # default this service gets to pick on a site's behalf. Lower it knowingly
    # or leave it alone.
    console_min_role: str = "admin"
    # Concurrent consoles. Enough for two operators and a forgotten tab, few
    # enough that a page reloading in a loop cannot exhaust the node's sshd.
    console_max_sessions: int = 4
    # A console with nobody typing into it is closed. 0 disables the timeout,
    # which is a decision a site can make and this service will not make for it.
    console_idle_timeout_seconds: int = 900

    # The cluster's journal, read over the same ssh a run takes. See D63.
    # A viewer by default, because it is a reading and because the page it
    # feeds answers the question an operator came here with. A journal
    # nonetheless carries command lines, the accounts that ran them and
    # whatever a service chose to print, so a site that treats it as more than
    # a reading raises this.
    logs_min_role: str = "viewer"
    # What one machine is given to answer its part of a reading. Shorter than
    # the ten seconds a reading an operator waits on alone is given: this one
    # fans out, and a machine that has gone away costs this much before the
    # ones that answered can be drawn.
    logs_connect_timeout_seconds: int = 5
    logs_timeout_seconds: float = 20.0

    # D6: the ISO must produce a machine reachable from a browser with no prior
    # Ansible run, so root is accepted as an administrator. Sites that harden
    # further can turn this off once another account exists.
    allow_root_login: bool = True

    session_ttl_seconds: int = 8 * 3600
    session_cookie_name: str = "seapath_session"
    csrf_cookie_name: str = "seapath_csrf"
    csrf_header_name: str = "X-CSRF-Token"

    log_level: str = "INFO"

    # Baked into the image at build time by the Dockerfile. Which playbooks
    # exist and what they do is a property of this version, so a run is only
    # reproducible when it is recorded next to the inventory commit.
    collection_version: str = "unknown"
    # Which `seapath_webui` role wrote the unit this service was started from,
    # as the signature the role puts there. Empty on a unit the ISO dropped, on
    # one written by hand, and on one an older role wrote.
    unit_role: str = ""

    # Development switch: serve the node view from the fake adapter so the UI
    # can be worked on without a SEAPATH machine. Never set on a real node, and
    # the service says so loudly at startup.
    use_fakes: bool = False

    @property
    def pki_dir(self) -> Path:
        return self.state_dir / "pki"

    @property
    def tls_cert_file(self) -> Path:
        return self.pki_dir / "server.crt"

    @property
    def tls_key_file(self) -> Path:
        return self.pki_dir / "server.key"

    @property
    def metrics_proxy_cert_dir(self) -> Path:
        """Where each machine's pinned metrics proxy certificate is kept."""
        return self.state_dir / "metrics-proxy-certs"

    @property
    def session_secret_file(self) -> Path:
        return self.state_dir / "session.secret"

    @property
    def ssh_dir(self) -> Path:
        return self.state_dir / "ssh"

    @property
    def authorized_keys_file(self) -> Path:
        return self.ansible_ssh_dir / "authorized_keys"

    @property
    def self_private_key_file(self) -> Path:
        return self.ssh_dir / "id_ed25519_self"

    @property
    def known_hosts_file(self) -> Path:
        return self.ssh_dir / "known_hosts"

    @property
    def site_private_key_file(self) -> Path:
        """The key an operator uploaded so this node can reach the others."""
        return self.ssh_dir / "id_site"


@lru_cache
def get_settings() -> Settings:
    return Settings()
