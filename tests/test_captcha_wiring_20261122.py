import unittest
from types import SimpleNamespace
from qqreader.config.model import AppConfig, MachineConfig, CaptchaConfig
from qqreader.captcha.guard import ManualCaptchaGuard, VerifyingCaptchaGuard
from qqreader.tasks.defaults import build_default_registry

class RegistryGuards(unittest.TestCase):
    def registry(self, solver, guard=None):
        config = AppConfig(machine=MachineConfig(adb_path="offline", adb_address="offline"), captcha=CaptchaConfig(solver=solver))
        return build_default_registry(SimpleNamespace(), SimpleNamespace(), config=config, captcha_guard=guard)

    def test_slide_builds_verifying_guard(self):
        self.assertTrue(all(isinstance(d.captcha_guard, VerifyingCaptchaGuard) for d in self.registry("slide")))

    def test_manual_stays_manual(self):
        self.assertTrue(all(isinstance(d.captcha_guard, ManualCaptchaGuard) for d in self.registry("manual")))

    def test_injected_guard_is_preserved(self):
        guard = ManualCaptchaGuard()
        self.assertTrue(all(d.captcha_guard is guard for d in self.registry("slide", guard)))
