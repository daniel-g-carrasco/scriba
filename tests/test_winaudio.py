"""Windows' sound devices as app/winaudio.py reads them, on the machine the
tests run on: read only, no stream opened, whatever devices are there."""

import unittest
import uuid

import _setup


@unittest.skipUnless(_setup.WINDOWS, "Windows only")
class BluetoothContainersTest(unittest.TestCase):
    def test_the_bluetooth_containers_read_as_guids_and_endpoints_carry_the_sign(self):
        from scriba.app import winaudio
        from scriba.core import devices
        found = winaudio.bluetooth_containers()
        for container in found:
            self.assertEqual(str(uuid.UUID(container)), container)
            self.assertNotIn(container, devices.NO_CONTAINER)
        for device in winaudio.endpoints(sessions=False):
            self.assertIsInstance(device.bluetooth, bool)


if __name__ == "__main__":
    unittest.main()
