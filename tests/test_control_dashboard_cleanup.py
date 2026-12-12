"""Regression checks for log lifetime and Windows browser-harness children."""
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

from tests.control_dashboard_live import process_logs, stop_test_process


class HarnessCleanupTests(unittest.TestCase):
    def exercise_logs(self, startup_failure):
        processes = []
        def run():
            with process_logs() as (temp, children):
                self.temp = Path(temp)
                for index in range(2):
                    log = self.temp / f'child-{index}.log'
                    with log.open('w') as stream:
                        process = subprocess.Popen([sys.executable, '-u', '-c',
                            "import time; print('ready', flush=True); time.sleep(120)"],
                            stdout=stream, stderr=subprocess.STDOUT)
                    processes.append(process)
                    children.callback(stop_test_process, process)
                    deadline = time.monotonic() + 10
                    while 'ready' not in log.read_text():
                        if process.poll() is not None or time.monotonic() > deadline:
                            self.fail('Log-writing child did not start')
                        time.sleep(.02)
                if startup_failure:
                    raise RuntimeError('simulated subscription failure')
        try:
            if startup_failure:
                with self.assertRaisesRegex(RuntimeError, 'subscription failure'):
                    run()
            else:
                run()
            self.assertTrue(all(process.poll() is not None for process in processes))
            self.assertFalse(self.temp.exists(), 'Logs must be removable after child shutdown')
        finally:
            # Keep this regression test from leaking children even if cleanup regresses.
            for process in processes:
                stop_test_process(process)

    def test_real_log_writers_are_reaped_before_normal_directory_removal(self):
        self.exercise_logs(startup_failure=False)

    def test_real_log_writers_are_reaped_before_directory_removal_on_startup_failure(self):
        self.exercise_logs(startup_failure=True)

    def test_windows_stops_launcher_tree_and_waits_before_returning(self):
        process = Mock(pid=1234)
        process.poll.return_value = None
        with patch('tests.control_dashboard_live.sys.platform', 'win32'), patch(
                'tests.control_dashboard_live.subprocess.run', return_value=Mock(returncode=0)) as run:
            stop_test_process(process)
        run.assert_called_once_with(['taskkill', '/PID', '1234', '/T', '/F'],
                                    capture_output=True, timeout=10)
        process.wait.assert_called_once_with(timeout=10)
        process.terminate.assert_not_called()

    def test_hung_child_is_killed_and_reaped_after_terminate_timeout(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired('child', 10), 0]
        with patch('tests.control_dashboard_live.sys.platform', 'linux'):
            stop_test_process(process)
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_count, 2)


if __name__ == '__main__':
    unittest.main()
