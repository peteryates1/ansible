import os
import re
import subprocess

from gui.constants import UDEV_RULES_DIR, UDEV_RULE_PREFIX


class USBDevice:
    def __init__(self, bus, device, vendor_id, product_id,
                 manufacturer='', product='', serial=''):
        self.bus = bus
        self.device = device
        self.vendor_id = vendor_id
        self.product_id = product_id
        self.manufacturer = manufacturer
        self.product = product
        self.serial = serial
        self.port = ''            # sysfs port path, e.g. "1-2.1.3"
        self.assigned_vm = ''
        self.assignment_mode = ''   # 'auto', 'live', or ''
        self.assignment_port = ''   # port path used to match auto rule
        # For auto assignments to a running VM: whether the device is really
        # in the VM. False means the rule exists but the attach failed (for
        # example "No free USB ports"). None when it cannot be known.
        self.attached = None

    @property
    def usb_id(self):
        return f"{self.vendor_id}:{self.product_id}"

    @property
    def display_name(self):
        parts = []
        if self.manufacturer and self.manufacturer != '-':
            parts.append(self.manufacturer)
        if self.product and self.product != '-':
            parts.append(self.product)
        return ' '.join(parts) or 'USB Device'

    # Set by USBService after listing all devices
    has_duplicate_id = False


class USBService:
    def __init__(self, libvirt_service):
        self._libvirt = libvirt_service

    def list_host_devices(self):
        devices = []
        try:
            result = subprocess.run(
                ['lsusb'], capture_output=True, text=True, timeout=10
            )
            if result.returncode != 0:
                return devices
        except Exception:
            return devices

        for line in result.stdout.strip().splitlines():
            if not line.strip():
                continue
            # Bus 001 Device 003: ID 2e8a:000a ...
            m = re.match(
                r'Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+'
                r'([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s*(.*)',
                line
            )
            if not m:
                continue
            bus, device_num, vendor, product, desc = m.groups()
            dev = USBDevice(bus, device_num, vendor.lower(), product.lower())

            # Get detailed info
            dev_path = f"/dev/bus/usb/{bus}/{device_num}"
            self._enrich_device(dev, dev_path)
            devices.append(dev)

        # Mark devices with duplicate vendor:product IDs
        id_counts = {}
        for dev in devices:
            id_counts[dev.usb_id] = id_counts.get(dev.usb_id, 0) + 1
        for dev in devices:
            dev.has_duplicate_id = id_counts[dev.usb_id] > 1

        # Get assignments
        auto_rules = self._parse_auto_rules()
        live_assignments, live_by_address, running_attached = (
            self._get_live_assignments()
        )

        for dev in devices:
            # Check auto rules first
            rule_key = (dev.vendor_id, dev.product_id, dev.serial)
            rule_key_port = (dev.vendor_id, dev.product_id, f'port:{dev.port}') if dev.port else None
            rule_key_no_serial = (dev.vendor_id, dev.product_id, '')
            if rule_key in auto_rules:
                dev.assigned_vm = auto_rules[rule_key]
                dev.assignment_mode = 'auto'
            elif rule_key_port and rule_key_port in auto_rules:
                dev.assigned_vm = auto_rules[rule_key_port]
                dev.assignment_mode = 'auto'
                dev.assignment_port = dev.port
            elif rule_key_no_serial in auto_rules:
                dev.assigned_vm = auto_rules[rule_key_no_serial]
                dev.assignment_mode = 'auto'
            # Check live assignments
            elif (dev.vendor_id, dev.product_id) in live_assignments:
                dev.assigned_vm = live_assignments[
                    (dev.vendor_id, dev.product_id)
                ]
                dev.assignment_mode = 'live'
            elif self._address_key(dev) in live_by_address:
                dev.assigned_vm = live_by_address[self._address_key(dev)]
                dev.assignment_mode = 'live'

            if dev.assignment_mode == 'auto' and dev.assigned_vm in running_attached:
                ids, addresses = running_attached[dev.assigned_vm]
                dev.attached = (
                    (dev.vendor_id, dev.product_id) in ids
                    or self._address_key(dev) in addresses
                )

        return devices

    @staticmethod
    def _address_key(dev):
        try:
            return (int(dev.bus), int(dev.device))
        except (TypeError, ValueError):
            return None

    def _enrich_device(self, dev, dev_path):
        # Get manufacturer/product from lsusb -D
        try:
            result = subprocess.run(
                ['lsusb', '-D', dev_path],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    stripped = line.strip()
                    if stripped.startswith('iManufacturer'):
                        parts = stripped.split(None, 2)
                        if len(parts) >= 3:
                            dev.manufacturer = parts[2]
                    elif stripped.startswith('iProduct'):
                        parts = stripped.split(None, 2)
                        if len(parts) >= 3:
                            dev.product = parts[2]
        except Exception:
            pass

        # Get serial and sysfs port path from udevadm
        try:
            result = subprocess.run(
                ['udevadm', 'info', '--query=property', '--name', dev_path],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if line.startswith('ID_SERIAL_SHORT='):
                        dev.serial = line.split('=', 1)[1].strip()
                    elif line.startswith('DEVPATH='):
                        # DEVPATH=/devices/.../usb1/1-2/1-2.1.3 → port = "1-2.1.3"
                        devpath = line.split('=', 1)[1].strip()
                        dev.port = devpath.rstrip('/').rsplit('/', 1)[-1]
        except Exception:
            pass

    def _parse_auto_rules(self):
        rules = {}
        if not os.path.isdir(UDEV_RULES_DIR):
            return rules
        for fname in os.listdir(UDEV_RULES_DIR):
            if not fname.startswith(UDEV_RULE_PREFIX) or not fname.endswith('.rules'):
                continue
            # 90-vm-usb-<vm>-<vvvvpppp>[-port-<port_safe>|-<serial>].rules
            base = fname[:-len('.rules')]
            suffix = base[len(UDEV_RULE_PREFIX):]

            # Port-based: <vm>-<8hex>-port-<port_safe>
            m = re.match(r'^(.*)-([0-9a-f]{8})-port-(.+)$', suffix)
            if m:
                vm_name = m.group(1)
                devid = m.group(2)
                port = m.group(3).replace('_', '.')
                vendor = devid[:4]
                product = devid[4:]
                rules[(vendor, product, f'port:{port}')] = vm_name
                continue

            # Serial-based: <vm>-<8hex>-<serial>
            m = re.match(r'^(.*)-([0-9a-f]{8})-(.+)$', suffix)
            if m:
                vm_name = m.group(1)
                devid = m.group(2)
                serial = m.group(3)
                vendor = devid[:4]
                product = devid[4:]
                rules[(vendor, product, serial)] = vm_name
                continue

            # Without serial: <vm>-<8hex>
            m = re.match(r'^(.*)-([0-9a-f]{8})$', suffix)
            if m:
                vm_name = m.group(1)
                devid = m.group(2)
                vendor = devid[:4]
                product = devid[4:]
                rules[(vendor, product, '')] = vm_name
        return rules

    def _get_live_assignments(self):
        """USB devices in running VMs.

        Returns (by vendor:product, by (bus, device), per-VM attached sets).
        Devices passed through by bus:device (duplicate IDs, serial- or
        port-matched) only appear in the second map.
        """
        assignments = {}
        by_address = {}
        attached = {}
        try:
            vms = self._libvirt.list_vms()
            for vm in vms:
                if vm['state'] != 'running':
                    continue
                try:
                    usb_devs = self._libvirt.get_vm_usb_devices(vm['name'])
                except Exception:
                    continue
                ids, addresses = set(), set()
                for dev in usb_devs:
                    if dev.get('addressing') == 'vendor':
                        key = (dev['vendor_id'], dev['product_id'])
                        assignments[key] = vm['name']
                        ids.add(key)
                    elif dev.get('addressing') == 'address':
                        try:
                            key = (int(dev['bus']), int(dev['device']))
                        except (KeyError, ValueError):
                            continue
                        by_address[key] = vm['name']
                        addresses.add(key)
                attached[vm['name']] = (ids, addresses)
        except Exception:
            pass
        return assignments, by_address, attached
