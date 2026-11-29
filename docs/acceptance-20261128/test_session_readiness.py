import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch


script = Path(__file__).resolve().parents[2] / 'scripts' / 'validate_opencode_project.py'
wait_for_session = runpy.run_path(str(script))['wait_for_session']


class SessionReadinessTest(unittest.TestCase):
    def test_sharing_violation_before_the_first_read(self):
        path, child = Mock(), Mock()
        child.poll.return_value = None
        path.read_text.side_effect = [FileNotFoundError(), PermissionError(), '{"authority":"localhost"}']
        with patch('time.sleep'), patch('time.monotonic', return_value=1):
            self.assertEqual(wait_for_session(path, child, 2), {'authority': 'localhost'})
        self.assertEqual(path.read_text.call_count, 3)

    def test_timeout_preserves_the_read_error(self):
        path, child = Mock(), Mock()
        child.poll.return_value = None
        path.read_text.side_effect = PermissionError('sharing violation')
        with self.assertRaisesRegex(RuntimeError, 'sharing violation') as raised:
            wait_for_session(path, child, 0)
        self.assertIsInstance(raised.exception.__cause__, PermissionError)

    def test_exited_child_and_malformed_data_fail_immediately(self):
        path, child = Mock(), Mock()
        child.poll.return_value = 3
        with self.assertRaisesRegex(RuntimeError, 'code 3'):
            wait_for_session(path, child, 0)
        path.read_text.assert_not_called()
        child.poll.return_value = None
        path.read_text.return_value = 'invalid'
        with self.assertRaises(json.JSONDecodeError):
            wait_for_session(path, child, 0)
