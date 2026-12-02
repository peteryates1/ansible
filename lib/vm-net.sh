# Shared helpers for reading a VM's network attachment from its domain XML.
#
#   . lib/vm-net.sh
#   vm_net_attachment <vm_name>   # prints "<type>|<source>|<mac>"
#
# Values are "-" when absent. Safe under `set -euo pipefail`.

VIRSH="${VIRSH:-virsh -c qemu:///system}"

# First <interface> element of a domain, as text.
vm_net_interface_block() {
    $VIRSH dumpxml --inactive "$1" 2>/dev/null | awk '
        /<interface/ { inside = 1 }
        inside { print }
        inside && /<\/interface>/ { exit }
    ' || true
}

# Value of an attribute on the first line of $1 holding both elem and attr.
vm_net_xml_attr() {
    printf '%s\n' "$1" | awk -v elem="$2" -v attr="$3" '
        index($0, elem) && index($0, attr "=") {
            gsub(".*" attr "=[\"\047]", "")
            gsub("[\"\047].*", "")
            print
            exit
        }
    ' || true
}

vm_net_attachment() {
    local vm_name="$1"
    local block iface_type source mac

    block="$(vm_net_interface_block "$vm_name")"

    iface_type="$(vm_net_xml_attr "$block" "<interface" "type")"
    mac="$(vm_net_xml_attr "$block" "<mac" "address")"

    case "$iface_type" in
        network) source="$(vm_net_xml_attr "$block" "<source" "network")" ;;
        bridge)  source="$(vm_net_xml_attr "$block" "<source" "bridge")" ;;
        direct)  source="$(vm_net_xml_attr "$block" "<source" "dev")" ;;
        *)       source="" ;;
    esac

    printf '%s|%s|%s\n' "${iface_type:--}" "${source:--}" "${mac:--}"
}
