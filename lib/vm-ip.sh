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

    echo "$ip"
}
