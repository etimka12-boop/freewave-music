import asyncio
import time
import unittest

from bot.connect_hub import ConnectHub, DEVICE_TTL_SEC


class TestConnectHub(unittest.IsolatedAsyncioTestCase):
    async def test_register_list_and_user_isolation(self):
        hub = ConnectHub()
        hub.register(101, device_id="pc-1", name="Desktop-PC", platform="windows", can_receive=True, state={
            "track": {"title": "Test", "artist": "Artist", "fingerprint": "fp1"},
            "is_playing": True,
            "position": 12.5,
            "duration": 180.0,
            "volume": 0.7,
        })
        ver, devs = hub.list_devices(101)
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["name"], "Desktop-PC")
        self.assertTrue(devs[0]["state"]["is_playing"])
        # Other user must not see user 101's devices
        _, other = hub.list_devices(202)
        self.assertEqual(other, [])

    async def test_long_poll_immediate_wakeup_on_command(self):
        hub = ConnectHub()
        hub.register(101, device_id="pc-1", name="Desktop-PC", platform="windows", can_receive=True)

        async def sender():
            await asyncio.sleep(0.05)
            return hub.send_command(
                101,
                target_device_id="pc-1",
                action="transfer",
                payload={"position": 42.0, "is_playing": True, "queue": [{"title": "A", "artist": "B"}]},
                from_device="iPhone",
            )

        t0 = time.monotonic()
        poll_task = asyncio.create_task(hub.poll_commands(101, "pc-1", timeout=5.0))
        cmd = await sender()
        cmds = await poll_task
        elapsed = time.monotonic() - t0

        self.assertIsNotNone(cmd)
        self.assertEqual(len(cmds), 1)
        self.assertEqual(cmds[0]["action"], "transfer")
        self.assertEqual(cmds[0]["payload"]["position"], 42.0)
        self.assertLess(elapsed, 1.0)

    async def test_offline_and_unregister(self):
        hub = ConnectHub()
        hub.register(101, device_id="pc-1", name="Desktop-PC", platform="windows", can_receive=True)
        hub.unregister(101, "pc-1")
        res = hub.send_command(101, target_device_id="pc-1", action="play")
        self.assertIsNone(res)

        hub.register(101, device_id="pc-2", name="old-pc", platform="windows", can_receive=True)
        hub._users[101].devices["pc-2"].last_seen -= (DEVICE_TTL_SEC + 5.0)
        res2 = hub.send_command(101, target_device_id="pc-2", action="play")
        self.assertIsNone(res2)

    async def test_wait_devices_wakes_on_state_update(self):
        hub = ConnectHub()
        ver1, _ = hub.register(101, device_id="pc-1", name="Desktop-PC", platform="windows", can_receive=True)

        async def updater():
            await asyncio.sleep(0.05)
            hub.register(101, device_id="pc-1", name="Desktop-PC", platform="windows", can_receive=True, state={
                "is_playing": True, "position": 3.0, "duration": 100.0
            })

        t0 = time.monotonic()
        waiter = asyncio.create_task(hub.wait_devices(101, wait_version=ver1, timeout=5.0))
        await updater()
        ver2, devs = await waiter
        self.assertGreater(ver2, ver1)
        self.assertTrue(devs[0]["state"]["is_playing"])
        self.assertLess(time.monotonic() - t0, 1.0)


if __name__ == "__main__":
    unittest.main()
