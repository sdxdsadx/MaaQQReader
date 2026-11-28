import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.daily_all import bind_mumu_device


class DailyDeviceBindingTests(unittest.TestCase):
    def test_current_instance_port_reaches_all_child_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'vms/MuMuPlayer-12.0-4/configs/vm_config.json'
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({'vm': {'nat': {'port_forward': {'adb': {'host_port': '16512'}}}}}))
            machine = SimpleNamespace(emulator_path=str(root/'nx_main/MuMuManager.exe'),
                                      emulator_vm_index=4, adb_path='adb', adb_address='127.0.0.1:16513')
            with patch.dict(os.environ, {}, clear=True), patch('qqreader.maa.adb.run_adb',
                return_value=SimpleNamespace(returncode=0, stdout='1')):
                self.assertEqual(bind_mumu_device(machine), '127.0.0.1:16512')
                self.assertEqual(os.environ['QQREADER_ADB_ADDRESS'], '127.0.0.1:16512')
                machine.emulator_vm_index=5
                self.assertEqual(bind_mumu_device(machine), '')

    def test_offline_device_cannot_replace_the_configured_address(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            config=root/'vms/MuMuPlayer-12.0-4/configs/vm_config.json'
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({'vm': {'nat': {'port_forward': {'adb': {'host_port': '16512'}}}}}))
            machine=SimpleNamespace(emulator_path=str(root/'nx_main/MuMuManager.exe'), emulator_vm_index=4, adb_path='adb')
            with patch.dict(os.environ, {}, clear=True), patch('qqreader.maa.adb.run_adb', return_value=None):
                self.assertEqual(bind_mumu_device(machine), '')
                self.assertNotIn('QQREADER_ADB_ADDRESS', os.environ)
