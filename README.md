# Ansible Libvirt VM Automation

This repository automates local KVM/libvirt VM workflows with Ansible and a `./vm` wrapper script.

It supports:
- Creating reusable Debian-based templates with security hardening.
- Creating VMs from templates for role types: `common`, `git`, `mate`, `jop-dev`.
- VM lifecycle operations (`start`, `stop`, `status`, `destroy`, `list`, `ip`, `ssh`).
- Bridged or NAT networking, switchable per VM.
- Sharing host directories into VMs via virtiofs/9p.
- USB device attach/detach and auto-passthrough (udev) for FPGA and serial workflows.
- Git mirror management for shared reference repos.
- Toolchain installers for SpinalHDL, Alchitry, Arrow USB Blaster, Claude Code, OpenCode, VS Code, and VSCodium.
- Automated post-creation setup for complex VM types (`jop-dev`).

## Repository layout

- `vm`: main CLI wrapper around Ansible playbooks.
- `inventory/hosts.yml`: shared defaults (VM storage paths, default `vm_user`, etc.).
- `playbooks/`: task entry points (create, template-create, usb-attach, install-quartus, ...).
- `roles/`: role-specific cloud-init customizations and defaults.
- `lib/`: shell and Python helpers shared by the wrapper and the playbooks.

## Prerequisites

Host requirements:
- Linux host with KVM/libvirt working (`virsh` against `qemu:///system`).
- Default libvirt network available (`default`).
- NetworkManager, if you want bridged networking (`./vm net bridge-create`).
- `sudo` access.

Tools expected by playbooks/scripts:
- `ansible-playbook`
- `virsh`, `virt-install`, `qemu-img`
- `genisoimage`
- `virt-sysprep`, `virt-customize`
- `ssh`
- `lsusb`, `udevadm` (for USB-related commands)

SSH prerequisites:
- A host authorized keys file is used when building templates.
- By default this is derived from your host user (`/home/<host_user>/.ssh/authorized_keys`), or you can override `ssh_authorized_keys_file`.

## One-time setup

From repo root:

```bash
ansible-playbook playbooks/setup-sudo.yml
```

Then refresh group membership (or log out/in):

```bash
newgrp libvirt
```

## Quick start

1. Create templates (recommended order):

```bash
./vm template create common      # Base hardened template (required first)
./vm template create git         # Git server VM
./vm template create mate        # MATE desktop + xrdp
./vm template create jop-dev     # MATE + FPGA dev tools (Quartus/Vivado/Eclipse launchers, sbt, udev rules)
```

2. Create VMs from templates:

```bash
./vm create git01 git
./vm create jop01 jop-dev            # Auto-runs setup (shares host dirs, installs blaster .so)
./vm create jop02 jop-dev 16384 8    # Override: 16G RAM, 8 vCPUs
```

3. Install Claude Code / OpenCode on any VM:

```bash
./vm install-claude jop01        # Creates claude user, installs Claude Code
./vm install-opencode jop01      # Creates opencode user, installs OpenCode
```

4. Check and connect:

```bash
./vm list
./vm status jop01
./vm ip jop01
./vm ssh jop01
./vm ssh jop01 claude -- claude --version
```

## Common commands

```bash
./vm help
./vm create <name> <type> [memory_mb] [vcpus] [--bridged|--nat]
./vm destroy <name>
./vm start <name>
./vm stop <name>
./vm status <name>
./vm ip <name>
./vm list
./vm ssh <name> [user]
./vm copy-key <src_vm> <dest_vm> [src_user] [dest_user]
```

Networking:

```bash
./vm net status                      # Bridge state, libvirt networks, per-VM attachment
./vm net bridge-create               # Create the host bridge over the wired uplink
./vm net bridge-create enp3s0        # Bridge a specific interface
./vm net bridge-destroy              # Remove the bridge, restore the original profile
./vm net set <name> bridged          # Move an existing VM onto the LAN
./vm net set <name> default          # Move it back to libvirt NAT
```

Template management:

```bash
./vm template create <type>      # Types: common, git, mate, jop-dev (auto-discovered from roles/)
./vm template list
./vm template destroy <type>
```

Sharing and setup:

```bash
./vm share-dir <vm> <host_dir> [mount_point]   # Share host dir into VM (read-only, virtiofs/9p)
./vm mount-shares <vm>                          # Restart VM and mount all attached shares
./vm setup <vm> <type>                          # Post-creation setup (types: jop-dev)
```

USB management:

```bash
./vm usb-list
./vm usb-serials
./vm usb-attach <vm> <usb_id> [usb_addr] [usb_name]
./vm usb-detach [vm] <usb_id> [usb_addr] [usb_name]
./vm usb-detach-all [vm]             # Detach all USB devices from VM (or all VMs)
./vm usb-cleanup <vm>                # Remove stale USB entries (unplugged devices)
./vm usb-auto <vm> <usb_id> [usb_name]  # Auto-passthrough USB device to VM (udev rule)
./vm usb-auto-remove <vm> <usb_id>      # Remove USB auto-passthrough
./vm usb-auto-list                       # List active auto-passthrough rules
./vm usb-watchers                        # List active unplug watchers
./vm usb-watchers clean                  # Kill all stale watchers
```

Git repos (shared read-only into VMs via `/srv/git`):

```bash
./vm mirror add <git-url>        # Clone repo to /srv/git (full working tree)
./vm mirror list
./vm mirror sync [repo]          # Pull updates
./vm mirror remove <repo>
```

In VMs, browse `/srv/git/<repo>` directly or `git clone /srv/git/<repo> ~/<repo>` to get a local copy to modify.

Toolchain installers:

```bash
./vm install-claude <vm> [user]       # Install Claude Code (default: creates claude user)
./vm install-opencode <vm> [user]    # Install OpenCode (default: creates opencode user)
./vm install-vscode <vm>             # Install Visual Studio Code
./vm install-codium <vm>             # Install VSCodium
./vm install-spinalhdl <vm> [user]   # Java/Scala/sbt (skips Java if already available)
./vm install-alchitry <vm> [user]    # Alchitry AU udev rules
./vm install-blaster <vm> [user]     # Arrow USB Blaster support (host .so + VM udev/config)
./vm resize-disk <vm> <size>         # Resize VM disk and grow guest filesystem
./vm set-passwd <vm> <user>          # Set login password (for xrdp)
```

## jop-dev template

The `jop-dev` template builds a MATE desktop VM for FPGA development. It bakes in:
- MATE desktop with custom panel layout (Quartus 18.1/25.1, Vivado 2025.2, Eclipse, VS Code, VSCodium, Chrome, Terminal, Caja)
- Claude Code and OpenCode (with claude/opencode users, SSH keypairs)
- openjdk-21-jdk-headless, scala, sbt
- Alchitry AU and USB-Blaster udev rules
- Arrow USB Blaster config, libpng12 (Quartus 18.1), legacy ncurses/tinfo symlinks (Vivado)
- Google Chrome, xrdp, locale support

After `./vm create jop01 jop-dev`, setup auto-runs to share host directories (batched with a single VM restart) and install the host-side Arrow Blaster `.so`. Memory and vCPUs can be overridden per-VM: `./vm create jop02 jop-dev 16384 8`.

Each VM gets a static DHCP reservation on create (removed on destroy) so IPs remain stable across restarts.

Prerequisites on host:
- `/opt/altera` (Quartus 18.1 and/or 25.1)
- `/opt/xilinx` (Vivado 2025.2)
- `/opt/eclipse` and `/opt/.p2` (Eclipse IDE)
- `/opt/jdk1.6.0_45`, `/opt/jdk1.8.0_202` (legacy JDKs for older tools)
- `/srv/git` (or use `./vm mirror add <url>` to create it)
- `/var/lib/libvirt/shared/libpng12-0_1.2.54-1ubuntu1.1_amd64.deb`
- `/var/lib/libvirt/shared/Arrow_USB_Programmer_2.5.1_linux64/`

## Networking

VMs attach to one of two networks:

| Mode | libvirt network | Address | Reachable from |
| --- | --- | --- | --- |
| `default` | `default` (NAT) | 192.168.122.0/24, libvirt dnsmasq | the host only |
| `bridged` | `bridged` (bridge `br0`) | the LAN's DHCP server | anything on the LAN |

NAT is the default. Bridged networking needs a host bridge first:

```bash
./vm net bridge-create
```

This creates `br0` with NetworkManager, enslaves the wired interface carrying the
default route, and moves that interface's IPv4 configuration and MAC onto the
bridge — so the host keeps its address. The original connection profile is kept
with autoconnect disabled, and `./vm net bridge-destroy` restores it. Wireless
interfaces cannot be bridged; pass a wired one explicitly if autodetection picks
the wrong link.

It then defines a libvirt network named `bridged` that forwards to `br0`, so
`virsh`, the GUI, and the playbooks all see bridged VMs the same way as NAT ones.

Create a VM on the bridge, or move an existing one:

```bash
./vm create jop03 jop-dev --bridged
./vm net set jop-claude bridged
```

`./vm net set` keeps the VM's MAC address and PCI slot, so the guest keeps its
interface name and just re-runs DHCP on the new segment. The VM is shut down for
the change and restarted afterwards; fstab-backed shares remount on boot. Before
switching it installs `qemu-guest-agent` in the guest and, for desktop roles,
allows RDP from the LAN subnet (the templates scope that rule to the libvirt NAT
subnet).

Bridged VMs have no libvirt DHCP lease, so their address is read from
`qemu-guest-agent` and, failing that, the host's ARP cache. `qemu-guest-agent`
is part of the hardened base template; VMs built before it was added get it from
`./vm net set`.

Things to know when bridging:

- The VM is exposed to the whole LAN. SSH stays key-only and `ufw` still denies
  everything else by default, but it is no longer behind libvirt's NAT.
- Static DHCP reservations are a libvirt-NAT feature. On the bridge, reserve the
  address on the router if you need it to be stable; the MAC does not change.
- If docker loads `br_netfilter` and leaves the iptables `FORWARD` policy at
  `DROP`, bridged frames can be dropped. `./vm net bridge-create` warns when it
  sees that, and `./vm net status` flags it.

## Configuration notes

- Memory and vCPU defaults are set per role in `roles/<type>/vars/main.yml` and can be overridden at create time.
- Global defaults live in `inventory/hosts.yml`, including `vm_network`,
  `host_bridge`, `libvirt_bridge_network`, and `bridge_uplink`.
- Template types are auto-discovered from subdirectories under `roles/`.
- Cloud-init guest user naming is defined in:
  - `roles/common/templates/user-data.yml.j2`
  - `roles/common/templates/instance-user-data.yml.j2`

If you want a different default guest login user, update those templates and rebuild templates.

## Running playbooks directly

You can call playbooks without `./vm` when needed:

```bash
ansible-playbook playbooks/create.yml -e vm_name=claude01 -e vm_role=claude
ansible-playbook playbooks/template-create.yml -e template_type=common
ansible-playbook playbooks/usb-attach.yml -e vm_name=claude01 -e usb_id=09fb:6001
ansible-playbook playbooks/share-dir.yml -e vm_name=jop01 -e host_dir=/opt/xilinx
ansible-playbook playbooks/share-dir.yml -e vm_name=jop01 -e host_dir=/opt/xilinx -e config_only=true
ansible-playbook playbooks/mount-shares.yml -e vm_name=jop01
ansible-playbook playbooks/net-bridge-create.yml
ansible-playbook playbooks/net-bridge-create.yml -e bridge_uplink=enp3s0
ansible-playbook playbooks/net-status.yml
ansible-playbook playbooks/vm-network.yml -e vm_name=jop-claude -e vm_network=bridged
ansible-playbook playbooks/create.yml -e vm_name=jop03 -e vm_role=jop-dev -e vm_network=bridged
```

