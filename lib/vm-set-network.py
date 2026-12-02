#!/usr/bin/env python3
"""Rewrite a VM's first network interface to a different attachment.

Usage:
    vm-set-network.py <domain-xml-file> <network|bridge> <source>

Edits the XML in place, changing only the interface's type and <source>
element. The MAC, model and PCI address are preserved so the guest sees the
same NIC in the same slot and keeps its interface name. Prints the previous
attachment as "<type>:<source>" on stdout.
"""

import sys
import xml.etree.ElementTree as ET

# Keep libvirt's own prefixes so the rewritten XML stays readable.
ET.register_namespace("libosinfo", "http://libosinfo.org/xmlns/libvirt/domain/1.0")
ET.register_namespace("qemu", "http://libvirt.org/schemas/domain/qemu/1.0")


def main():
    if len(sys.argv) != 4:
        print(__doc__.strip(), file=sys.stderr)
        return 2

    xml_path, iface_type, source = sys.argv[1:4]

    if iface_type not in ("network", "bridge"):
        print(f"Unsupported interface type: {iface_type}", file=sys.stderr)
        return 2

    tree = ET.parse(xml_path)
    devices = tree.getroot().find("devices")
    if devices is None:
        print("No <devices> element in domain XML", file=sys.stderr)
        return 1

    iface = devices.find("interface")
    if iface is None:
        print("VM has no network interface to change", file=sys.stderr)
        return 1

    old_type = iface.get("type", "")
    old_source = ""
    old = iface.find("source")
    if old is not None:
        old_source = old.get("network") or old.get("bridge") or ""
        iface.remove(old)

    iface.set("type", iface_type)
    # Keep <source> first among the children, matching libvirt's own layout.
    iface.insert(0, ET.Element("source", {iface_type: source}))

    tree.write(xml_path, encoding="unicode")
    print(f"{old_type}:{old_source}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
