"""Unit tests for SmartKonnect for Linux core modules."""

import asyncio
import tempfile
import unittest

from smartkonnect_linux.crosscontrol import CrossControlRouter
from smartkonnect_linux.discovery import classify_device
from smartkonnect_linux.drivers import check_all_drivers
from smartkonnect_linux.fileshare import FileShareVault
from smartkonnect_linux.models import DeviceInfo, DeviceType, EdgePosition, TopologyConfig


class TestSmartKonnectCore(unittest.TestCase):
    def test_device_classification(self):
        self.assertEqual(classify_device("motorola edge 50", "Motorola"), DeviceType.PHONE_MOTOROLA)
        self.assertEqual(classify_device("Lenovo Tab P12", "Lenovo"), DeviceType.TABLET_LENOVO)

    def test_multi_device_cross_control_phone_pc_tablet(self):
        phone = DeviceInfo(
            device_id="moto-1",
            name="Motorola Edge",
            device_type=DeviceType.PHONE_MOTOROLA,
            screen_width=1080,
            screen_height=2400,
            edge=EdgePosition.LEFT,
            connected=True,
        )
        tablet = DeviceInfo(
            device_id="lenovo-1",
            name="Lenovo Tab",
            device_type=DeviceType.TABLET_LENOVO,
            screen_width=2560,
            screen_height=1600,
            edge=EdgePosition.RIGHT,
            connected=True,
        )
        devices = {phone.device_id: phone, tablet.device_id: tablet}
        topo = TopologyConfig(pc_width=1920, pc_height=1080)
        topo.assign_edge(EdgePosition.LEFT, phone.device_id)
        topo.assign_edge(EdgePosition.RIGHT, tablet.device_id)

        sent_events = []

        async def fake_ws(dev_id, payload):
            sent_events.append((dev_id, payload))
            return True

        router = CrossControlRouter(topo, devices, ws_sender=fake_ws)

        async def scenario():
            # Start on PC center (960, 540), move left past 0 -> enters Motorola Phone
            target = await router.process_relative_motion(-1000, 0)
            self.assertEqual(target, "moto-1")

            # Move inside phone
            await router.process_relative_motion(-50, 20)
            self.assertEqual(sent_events[-1][0], "moto-1")

            # Move right past phone's right edge (1080) -> returns to Pop!_OS
            target = await router.process_relative_motion(200, 0)
            self.assertEqual(target, "pc")

            # Move right across Pop!_OS past 1920 -> enters Lenovo Tablet
            target = await router.process_relative_motion(2000, 0)
            self.assertEqual(target, "lenovo-1")

        asyncio.run(scenario())

    def test_vault_save_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = FileShareVault(vault_dir=tmp)
            rec = vault.save_incoming_bytes("hello.txt", b"popos-smartconnect", "Motorola Edge")
            self.assertEqual(rec.filename, "hello.txt")
            files = vault.list_vault_files()
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0]["name"], "hello.txt")

    def test_driver_checks_return_all_subsystems(self):
        checks = check_all_drivers()
        names = {c.name for c in checks}
        self.assertIn("Virtual Camera", names)
        self.assertIn("Cross Control HID", names)
        self.assertIn("Screen & App Stream", names)
        self.assertIn("Vault Virtual Drive", names)


if __name__ == "__main__":
    unittest.main()
