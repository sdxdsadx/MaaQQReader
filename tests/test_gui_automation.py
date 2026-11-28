import unittest
from types import SimpleNamespace
from unittest.mock import patch
from qqreader.gui.app import _build_parser, automation_exit_code, main
from qqreader.workflow import FlowRunState


class GuiAutomationTests(unittest.TestCase):
    def test_actual_terminal_results(self):
        for state, code in [(FlowRunState.SUCCEEDED, 0), (FlowRunState.COMPLETED_WITH_ERRORS, 1),
                            (FlowRunState.CANCELLED, 130), (FlowRunState.BLOCKED_BY_CAPTCHA, 21),
                            (FlowRunState.RUNNING, 1)]:
            with self.subTest(state=state):
                self.assertEqual(automation_exit_code(SimpleNamespace(state=state)), code)

    def test_window_open_without_run_cannot_mean_success(self):
        self.assertEqual(automation_exit_code(None), 1)

    def test_default_gui_start_does_not_execute_daily(self):
        args = _build_parser().parse_args([])
        self.assertFalse(args.run_daily)
        self.assertFalse(args.exit_after_run)

    def test_scheduler_requests_visible_execution(self):
        args = _build_parser().parse_args(['--run-daily', '--exit-after-run'])
        self.assertTrue(args.run_daily and args.exit_after_run)

    def test_closing_scheduled_gui_before_completion_is_cancelled(self):
        with patch('qqreader.gui.app.tk.Tk'), patch('qqreader.gui.app.QQReaderGui'):
            self.assertEqual(main(['--run-daily', '--exit-after-run']), 130)

    def test_scheduled_gui_returns_result_after_mainloop(self):
        with patch('qqreader.gui.app.tk.Tk') as tk, patch('qqreader.gui.app.QQReaderGui') as cls:
            tk.return_value.mainloop.side_effect = lambda: setattr(cls.return_value, '_automation_exit_code', 1)
            self.assertEqual(main(['--run-daily', '--exit-after-run']), 1)
