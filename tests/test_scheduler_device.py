import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts.daily_all import inherit_scheduler_device
from scripts.daily_all import main
from qqreader.config import load_config


class SchedulerDeviceTests(unittest.TestCase):
    def test_offline_instance_stops_before_starting_any_task(self):
        config = SimpleNamespace(machine=SimpleNamespace(emulator_path='MuMuManager.exe'))
        with patch('sys.argv', ['daily_all.py']), patch('qqreader.config.load_config', return_value=config), \
             patch('scripts.daily_all.bind_mumu_device', return_value=''), \
             patch('scripts.daily_all.run') as run:
            self.assertEqual(main(), 12)
            run.assert_not_called()

    def test_resolved_endpoint_replaces_stale_file_for_all_child_tasks(self):
        with patch.dict(os.environ, {'ANDROID_SERIAL': '127.0.0.1:16512',
                                     'ANDROID_ADB_SERVER_PORT': '5038'}, clear=True):
            inherit_scheduler_device()
            config = load_config('configs/qqreader.local.json')
            self.assertEqual(config.machine.adb_address, '127.0.0.1:16512')
            self.assertEqual(os.environ['QQREADER_ADB_ADDRESS'], '127.0.0.1:16512')
            self.assertEqual(os.environ['ANDROID_ADB_SERVER_PORT'], '5038')

    def test_standalone_run_preserves_explicit_config_override(self):
        with patch.dict(os.environ, {'QQREADER_ADB_ADDRESS': '127.0.0.1:12345'}, clear=True):
            inherit_scheduler_device()
            self.assertEqual(load_config('configs/qqreader.local.json').machine.adb_address,
                             '127.0.0.1:12345')
