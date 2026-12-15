import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from collector import Collector


class CollectorTests(unittest.TestCase):
    def test_retry_recovery_and_exhaustion(self):
        with tempfile.TemporaryDirectory() as output:
            collector = Collector(output)
            with patch.object(collector, 'request_once', side_effect=[requests.Timeout('slow'), (None, b'ok')]) as request, patch('collector.time.sleep'):
                self.assertEqual(collector.request('https://example.org'), (None, b'ok'))
                self.assertEqual(request.call_count, 2)
            with patch.object(collector, 'request_once', side_effect=requests.Timeout('slow')) as request, patch('collector.time.sleep'):
                with self.assertRaises(requests.Timeout):
                    collector.request('https://example.org')
                self.assertEqual(request.call_count, 3)

    def test_no_retry_for_forbidden_and_long_retry_after(self):
        for status, headers in [(403, {}), (429, {'Retry-After': '120'})]:
            with tempfile.TemporaryDirectory() as output:
                collector = Collector(output)
                response = requests.Response()
                response.status_code = status
                response.headers.update(headers)
                error = requests.HTTPError('blocked', response=response)
                with patch.object(collector, 'request_once', side_effect=error) as request, patch('collector.time.sleep') as sleep:
                    with self.assertRaises(requests.HTTPError):
                        collector.request('https://example.org')
                    self.assertEqual(request.call_count, 1)
                    sleep.assert_not_called()

    def test_only_conditional_request_can_return_not_modified(self):
        with tempfile.TemporaryDirectory() as output:
            collector = Collector(output)
            response = Mock(status_code=304)
            with patch.object(collector.session, 'get', return_value=response), patch('collector.time.sleep'):
                self.assertEqual(collector.request_once('https://example.org', {"If-None-Match": '"pdf"'}),
                                 (response, b""))
                with self.assertRaises(ValueError):
                    collector.request_once('https://example.org')
            response.iter_content.assert_not_called()


if __name__ == "__main__":
    unittest.main()
