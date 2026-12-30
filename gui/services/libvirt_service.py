import xml.etree.ElementTree as ET

import libvirt

from gui.constants import LIBVIRT_URI, STATE_NAMES


# libvirt prints every error to stderr by default, on top of raising it.
# Errors still surface as exceptions (shown in the status bar); this only
# stops a dead connection from flooding the terminal on every refresh.
libvirt.registerErrorHandler(lambda _ctx, _err: None, None)


class LibvirtService:
    def __init__(self):
        self._conn = None

    def connect(self):
        # The connection is cached for the GUI's lifetime, but the daemon can
        # go away under it (libvirtd/virtqemud restart or upgrade), leaving a
        # closed socket that fails every call. Reopen it when that happens.
        if self._conn is not None and not self._is_alive(self._conn):
            self._drop()
        if self._conn is None:
            self._conn = libvirt.open(LIBVIRT_URI)
        return self._conn

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except libvirt.libvirtError:
                pass
            self._conn = None

    @staticmethod
    def _is_alive(conn):
        try:
            return conn.isAlive() == 1
        except libvirt.libvirtError:
            return False

    def _drop(self):
        self.close()

    def list_vms(self):
        try:
            return self._list_vms()
        except libvirt.libvirtError:
            self._drop()
            return self._list_vms()

    def _list_vms(self):
        conn = self.connect()
        vms = []
        for dom in conn.listAllDomains():
            info = dom.info()
            state_num = info[0]
            vms.append({
                'name': dom.name(),
                'state': STATE_NAMES.get(state_num, 'unknown'),
                'memory': info[2] // 1024,  # KiB -> MiB
                'vcpus': info[3],
                'ip': self._get_ip(dom) if state_num == 1 else '',
                'network': self._get_network(dom),
            })
        vms.sort(key=lambda v: v['name'])
        return vms

    def start_vm(self, name):
        conn = self.connect()
        dom = conn.lookupByName(name)
        dom.create()

    def stop_vm(self, name):
        conn = self.connect()
        dom = conn.lookupByName(name)
        dom.shutdown()

    def get_vm_shares(self, name):
        conn = self.connect()
        dom = conn.lookupByName(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        return self._parse_shares(xml_str)

    def get_vm_usb_devices(self, name):
        conn = self.connect()
        dom = conn.lookupByName(name)
        xml_str = dom.XMLDesc(0)
        return self._parse_usb_devices(xml_str)

    def detach_share(self, vm_name, share_xml):
        conn = self.connect()
        dom = conn.lookupByName(vm_name)
        dom.detachDeviceFlags(share_xml, libvirt.VIR_DOMAIN_AFFECT_CONFIG)

    def detach_usb_device(self, vm_name, device_xml):
        conn = self.connect()
        dom = conn.lookupByName(vm_name)
        dom.detachDeviceFlags(device_xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)

    def attach_usb_device(self, vm_name, device_xml):
        conn = self.connect()
        dom = conn.lookupByName(vm_name)
        dom.attachDeviceFlags(device_xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)

    def get_vm_state(self, name):
        conn = self.connect()
        dom = conn.lookupByName(name)
        info = dom.info()
        return STATE_NAMES.get(info[0], 'unknown')

    def _get_attachment(self, dom):
        """(iface_type, source_name, mac) for the domain's first interface."""
        try:
            root = ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
            iface = root.find(".//devices/interface")
            if iface is None:
                return ('', '', '')
            iface_type = iface.get('type', '')
            source = iface.find('source')
            name = ''
            if source is not None:
                name = (
                    source.get('network')
                    or source.get('bridge')
                    or source.get('dev')
                    or ''
                )
            mac_elem = iface.find('mac')
            mac = mac_elem.get('address', '').lower() if mac_elem is not None else ''
            return (iface_type, name, mac)
        except Exception:
            return ('', '', '')

    def _get_network(self, dom):
        """Interface attachment as 'network/default' or 'bridge/br0'."""
        iface_type, name, _mac = self._get_attachment(dom)
        if not iface_type:
            return ''
        return f"{iface_type}/{name}" if name else iface_type

    def _get_ip(self, dom):
        try:
            iface_type, net_name, mac = self._get_attachment(dom)
            if not mac:
                return ''

            # Only the network this VM is currently attached to -- a
            # NAT-style network's dnsmasq lease file keeps stale entries for
            # MACs that have since moved to a different network (e.g. a VM
            # switched from 'default' to 'bridged'), so scanning every active
            # network can return an address the VM no longer has.
            if iface_type == 'network' and net_name:
                conn = self.connect()
                try:
                    net = conn.networkLookupByName(net_name)
                    for lease in net.DHCPLeases():
                        if lease.get('mac', '').lower() == mac:
                            return lease.get('ipaddr', '')

                    net_xml = ET.fromstring(net.XMLDesc())
                    for host in net_xml.findall(".//dhcp/host"):
                        if host.get('mac', '').lower() == mac:
                            return host.get('ip', '')
                except libvirt.libvirtError:
                    pass

            # Bridged VMs have no libvirt lease: ask the guest agent, then the
            # host ARP cache, then any lease libvirt happens to know about.
            for source in (
                libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT,
                libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_ARP,
                libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE,
            ):
                try:
                    ifaces = dom.interfaceAddresses(source)
                except libvirt.libvirtError:
                    continue
                for iface_info in ifaces.values():
                    for addr in iface_info.get('addrs', []):
                        ip = addr.get('addr', '')
                        if addr.get('type') != 0 or not ip:  # IPv4 only
                            continue
                        if ip.startswith('127.') or ip.startswith('169.254.'):
                            continue
                        return ip
        except Exception:
            pass
        return ''

    def _parse_shares(self, xml_str):
        shares = []
        root = ET.fromstring(xml_str)
        for fs in root.findall(".//filesystem"):
            source = fs.find("source")
            target = fs.find("target")
            driver = fs.find("driver")
            if source is not None and target is not None:
                host_dir = source.get('dir', '')
                mount_tag = target.get('dir', '')
                fs_type = 'virtiofs' if (
                    driver is not None and driver.get('type') == 'virtiofs'
                ) else '9p'
                shares.append({
                    'host_dir': host_dir,
                    'mount_tag': mount_tag,
                    'fs_type': fs_type,
                })
        return shares

    def _parse_usb_devices(self, xml_str):
        devices = []
        root = ET.fromstring(xml_str)
        for hostdev in root.findall(".//hostdev[@type='usb']"):
            source = hostdev.find("source")
            if source is None:
                continue
            vendor_elem = source.find("vendor")
            product_elem = source.find("product")
            address_elem = source.find("address")

            device = {}
            if vendor_elem is not None and product_elem is not None:
                device['vendor_id'] = vendor_elem.get('id', '').replace('0x', '')
                device['product_id'] = product_elem.get('id', '').replace('0x', '')
                device['addressing'] = 'vendor'
            elif address_elem is not None:
                device['bus'] = address_elem.get('bus', '')
                device['device'] = address_elem.get('device', '')
                device['addressing'] = 'address'
            else:
                continue
            devices.append(device)
        return devices

    def find_and_detach_usb(self, vm_name, vendor_id, product_id,
                            bus=None, device=None):
        """Find a USB device in a VM and detach it.

        When the host bus/device is given, the hostdev with exactly that
        address is detached; vendor:product is only used for hostdevs that are
        addressed by vendor:product (which implies the ID is unique). Without
        this, removing one of several identical devices (e.g. five Picos)
        detached whichever came first in the XML. Returns True if detached.
        """
        conn = self.connect()
        dom = conn.lookupByName(vm_name)
        info = dom.info()
        is_running = info[0] == 1
        detached = False

        # Try running config first
        if is_running:
            xml_str = dom.XMLDesc(0)
            hostdev_xml = self._find_usb_hostdev_xml(
                xml_str, vendor_id, product_id, bus, device
            )
            if hostdev_xml:
                try:
                    dom.detachDeviceFlags(
                        hostdev_xml, libvirt.VIR_DOMAIN_AFFECT_LIVE
                    )
                    detached = True
                except libvirt.libvirtError:
                    pass

        # Also try persistent config (may differ from running)
        inactive_xml = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        hostdev_xml = self._find_usb_hostdev_xml(
            inactive_xml, vendor_id, product_id, bus, device
        )
        if hostdev_xml:
            try:
                dom.detachDeviceFlags(
                    hostdev_xml, libvirt.VIR_DOMAIN_AFFECT_CONFIG
                )
                detached = True
            except libvirt.libvirtError:
                pass

        return detached

    def _find_usb_hostdev_xml(self, domain_xml, vendor_id, product_id,
                              bus=None, device=None):
        """Find the hostdev element for a USB device in domain XML.

        With bus/device: an address-addressed hostdev must match that exact
        address. Without them, an address-addressed hostdev matches when the
        host device at that address has the vendor:product. Vendor-addressed
        hostdevs match on vendor:product either way.
        """
        import subprocess

        def _int(v):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        want_addr = None
        if _int(bus) is not None and _int(device) is not None:
            want_addr = (_int(bus), _int(device))

        root = ET.fromstring(domain_xml)
        vid = vendor_id.lower().replace('0x', '')
        pid = product_id.lower().replace('0x', '')

        for hostdev in root.findall(".//hostdev[@type='usb']"):
            source = hostdev.find("source")
            if source is None:
                continue

            vendor_elem = source.find("vendor")
            product_elem = source.find("product")
            address_elem = source.find("address")

            if vendor_elem is not None and product_elem is not None:
                dev_vid = vendor_elem.get('id', '').replace('0x', '').lower()
                dev_pid = product_elem.get('id', '').replace('0x', '').lower()
                if dev_vid == vid and dev_pid == pid:
                    return ET.tostring(hostdev, encoding='unicode')
                continue

            if address_elem is None:
                continue
            addr = (_int(address_elem.get('bus')),
                    _int(address_elem.get('device')))
            if None in addr:
                continue

            if want_addr is not None:
                if addr == want_addr:
                    return ET.tostring(hostdev, encoding='unicode')
                continue

            try:
                result = subprocess.run(
                    ['lsusb', '-s', f'{addr[0]:03d}:{addr[1]:03d}'],
                    capture_output=True, text=True, timeout=5
                )
                if result.returncode == 0 and \
                        f'{vid}:{pid}' in result.stdout.lower():
                    return ET.tostring(hostdev, encoding='unicode')
            except Exception:
                pass
        return None

    def get_share_xml_block(self, vm_name, host_dir):
        conn = self.connect()
        dom = conn.lookupByName(vm_name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        for fs in root.findall(".//filesystem"):
            source = fs.find("source")
            if source is not None and source.get('dir') == host_dir:
                return ET.tostring(fs, encoding='unicode')
        return None
