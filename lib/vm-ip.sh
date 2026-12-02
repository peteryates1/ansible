# Shared VM IP discovery, sourced by the ./vm wrapper and by playbooks.
#
#   . lib/vm-ip.sh
#   ip="$(vm_ip_lookup <vm_name> [mac])"
#
# Works for both network modes:
#   default (NAT) - libvirt dnsmasq lease, then the static reservation in the
#                   network XML, scoped to the network the VM is actually
#                   attached to right now
#   bridged       - qemu-guest-agent, then the host ARP cache
#
# Only the VM's *current* libvirt network is consulted for leases/reservations
# -- not every active network -- because dnsmasq lease files are not cleared
# when a VM moves off a network (e.g. default -> bridged), so a stale lease
# for the same MAC can otherwise shadow the real, current address.
#
# Prints the address on stdout, or nothing when it cannot be determined. Every
# probe is failure-tolerant so the function is safe under `set -euo pipefail`.

VIRSH="${VIRSH:-virsh -c qemu:///system}"

LIB_VM_IP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "${LIB_VM_IP_DIR}/vm-net.sh"

# Pick the first usable IPv4 address out of `virsh domifaddr` output, skipping
# loopback and link-local addresses.
vm_ip_from_domifaddr() {
    awk '
        $3 == "ipv4" {
            split($4, parts, "/")
            if (parts[1] !~ /^127\./ && parts[1] !~ /^169\.254\./) {
                print parts[1]
                exit
            }
        }
    ' || true
}

# Ping every address on a host bridge's subnet so the kernel's ARP cache
# learns them. A bridged VM gets its lease from the LAN's DHCP server, so the
# host never talks to it and `domifaddr --source arp` finds nothing until it
# does. Only for subnets of /22 or smaller (at most 1022 pings, ~1s).
vm_ip_arp_sweep() {
    local bridge="$1"
    local cidr hosts

    cidr="$(ip -4 -o addr show "$bridge" 2>/dev/null | awk '{ print $4; exit }' || true)"
    if [ -z "$cidr" ]; then
        return 0
    fi

    hosts="$(python3 -c '
import ipaddress, sys
net = ipaddress.ip_interface(sys.argv[1]).network
if net.prefixlen >= 22:
    print("\n".join(str(h) for h in net.hosts()))
' "$cidr" 2>/dev/null || true)"

    for host in $hosts; do
        ping -c 1 -W 1 -n -q "$host" >/dev/null 2>&1 &
    done
    wait
}

# Host bridge behind a libvirt network in forward mode='bridge', if it is one.
vm_ip_network_bridge() {
    local xml
    xml="$($VIRSH net-dumpxml "$1" 2>/dev/null || true)"
    if printf '%s\n' "$xml" | grep -q "<forward mode=.bridge."; then
        vm_net_xml_attr "$xml" "<bridge" "name"
    fi
}

vm_ip_lookup() {
    local vm_name="$1"
    local mac="${2:-}"
    local ip="" attachment iface_type net_name rest

    if [ -z "$vm_name" ]; then
        return 0
    fi

    attachment="$(vm_net_attachment "$vm_name")"
    iface_type="${attachment%%|*}"
    rest="${attachment#*|}"
    net_name="${rest%%|*}"

    if [ -z "$mac" ]; then
        mac="${rest#*|}"
        [ "$mac" = "-" ] && mac=""
    fi

    # Only the network this VM is currently attached to -- a NAT-style
    # network's dnsmasq lease file keeps entries for MACs that moved away.
    if [ -n "$mac" ] && [ "$iface_type" = "network" ] && [ "$net_name" != "-" ]; then
        ip="$($VIRSH net-dhcp-leases "$net_name" 2>/dev/null | awk -v mac="$mac" '
            BEGIN { IGNORECASE = 1 }
            $0 ~ mac {
                split($5, parts, "/")
                print parts[1]
                exit
            }
        ' || true)"

        if [ -z "$ip" ]; then
            ip="$($VIRSH net-dumpxml "$net_name" 2>/dev/null | awk -v mac="$mac" '
                BEGIN { IGNORECASE = 1 }
                $0 ~ mac && /ip=/ {
                    gsub(/.*ip=["\047]/, "")
                    gsub(/["\047].*/, "")
                    print
                    exit
                }
            ' || true)"
        fi
    fi

    # Bridged VMs (and anything else with no libvirt-managed lease): ask the
    # guest agent, then the host's ARP cache.
    if [ -z "$ip" ]; then
        ip="$($VIRSH domifaddr "$vm_name" --source agent 2>/dev/null | vm_ip_from_domifaddr || true)"
    fi

    if [ -z "$ip" ]; then
        ip="$($VIRSH domifaddr "$vm_name" --source arp 2>/dev/null | vm_ip_from_domifaddr || true)"
    fi

    if [ -z "$ip" ]; then
        ip="$($VIRSH domifaddr "$vm_name" 2>/dev/null | vm_ip_from_domifaddr || true)"
    fi

    # Bridged VM without a guest agent: fill the ARP cache, then look again.
    if [ -z "$ip" ]; then
        local bridge=""
        case "$iface_type" in
            bridge)  bridge="$net_name" ;;
            network) bridge="$(vm_ip_network_bridge "$net_name")" ;;
        esac
        if [ -n "$bridge" ] && [ "$bridge" != "-" ]; then
            vm_ip_arp_sweep "$bridge"
            ip="$($VIRSH domifaddr "$vm_name" --source arp 2>/dev/null | vm_ip_from_domifaddr || true)"
        fi
    fi

    echo "$ip"
}
