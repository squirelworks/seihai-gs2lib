"""Deterministic cleanup controls, without a compiler or installed library."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'installed_driver', Path(__file__).with_name('check-installed-consumer.py'))
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


class TrackedTemporary:
    def __init__(self, root):
        self.root = root.resolve()
        self.inner = tempfile.TemporaryDirectory(prefix='owned-', dir=root)
        self.name = self.inner.name
        self.attempts = 0

    def cleanup(self):
        assert Path(self.name).resolve().is_relative_to(self.root)
        self.attempts += 1
        self.inner.cleanup()


class CleanupTests(unittest.TestCase):
    def setUp(self):
        outer = tempfile.TemporaryDirectory(prefix='gs2lib-cleanup-test-')
        self.addCleanup(outer.cleanup)
        self.root = Path(outer.name).resolve()
        self.cwd = Path.cwd()

    def tearDown(self):
        self.assertEqual(Path.cwd(), self.cwd)

    def temporary(self):
        temporary = TrackedTemporary(self.root)
        self.addCleanup(temporary.cleanup)
        return temporary

    def lock(self, temporary):
        directory = Path(temporary.name) / 'consumer-build'
        directory.mkdir()
        self.assertTrue(directory.resolve().is_relative_to(self.root))
        child = subprocess.Popen(
            [sys.executable, '-u', '-c',
             'import sys; print("ready", flush=True); sys.stdin.readline()'],
            cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(self.release, child)
        self.assertEqual(child.stdout.readline().strip(), 'ready')
        return child

    @staticmethod
    def release(child):
        if child.poll() is None:
            child.communicate(input='\n', timeout=10)
        if child.returncode != 0:
            raise AssertionError('Owned lock-holder did not exit successfully')

    def test_normal_cleanup_does_not_pause(self):
        temporary = self.temporary()
        with patch.object(driver.time, 'sleep') as pause:
            driver.cleanup_temporary(temporary)
        self.assertEqual(temporary.attempts, 1)
        pause.assert_not_called()
        self.assertFalse(Path(temporary.name).exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows directory sharing semantics')
    def test_real_lock_released_after_first_failure_recovers(self):
        temporary = self.temporary()
        child = self.lock(temporary)
        with patch.object(driver.time, 'sleep', side_effect=lambda _: self.release(child)) as pause:
            driver.cleanup_temporary(temporary)
        self.assertEqual(temporary.attempts, 2)
        pause.assert_called_once_with(0.1)
        self.assertFalse(Path(temporary.name).exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows directory sharing semantics')
    def test_real_persistent_lock_remains_a_terminal_failure(self):
        temporary = self.temporary()
        child = self.lock(temporary)
        try:
            with patch.object(driver.time, 'sleep') as pause:
                with self.assertRaises(PermissionError) as caught:
                    driver.cleanup_temporary(temporary)
            self.assertIn(caught.exception.winerror, (5, 32))
            self.assertEqual(temporary.attempts, 6)
            self.assertEqual(pause.call_count, 5)
            self.assertTrue(Path(temporary.name).exists())
        finally:
            self.release(child)

    def test_nonretryable_permission_error_is_immediate(self):
        error = PermissionError('authored nonretryable failure')
        error.winerror = 87
        temporary = unittest.mock.Mock()
        temporary.cleanup.side_effect = error
        with patch.object(driver.time, 'sleep') as pause:
            with self.assertRaises(PermissionError) as caught:
                driver.cleanup_temporary(temporary)
        self.assertIs(caught.exception, error)
        temporary.cleanup.assert_called_once_with()
        pause.assert_not_called()

    def test_primary_failure_propagates_when_cleanup_succeeds(self):
        temporary = self.temporary()
        primary = RuntimeError('authored build failure')
        with patch.object(driver.tempfile, 'TemporaryDirectory', return_value=temporary):
            with self.assertRaises(RuntimeError) as caught:
                with driver.staged_directory():
                    raise primary
        self.assertIs(caught.exception, primary)
        self.assertFalse(Path(temporary.name).exists())

    def test_primary_failure_is_retained_when_cleanup_also_fails(self):
        temporary = unittest.mock.Mock(name='owned temporary')
        error = PermissionError('authored persistent sharing failure')
        error.winerror = 32
        temporary.cleanup.side_effect = error
        primary = RuntimeError('authored build failure')
        with patch.object(driver.tempfile, 'TemporaryDirectory', return_value=temporary), \
                patch.object(driver.time, 'sleep'):
            with self.assertRaises(PermissionError) as caught:
                with driver.staged_directory():
                    raise primary
        self.assertIs(caught.exception, error)
        chain, current = set(), caught.exception
        while current is not None and id(current) not in chain:
            if current is primary:
                break
            chain.add(id(current))
            current = current.__context__
        self.assertIs(current, primary)
        self.assertEqual(temporary.cleanup.call_count, 6)


if __name__ == '__main__':
    unittest.main()
