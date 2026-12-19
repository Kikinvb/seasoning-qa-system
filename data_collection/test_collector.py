import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from collector import Collector, LAWS_REVIEW_NOTE, normalize_review, recent_pages, snapshot_parts, write_records


class CollectorTests(unittest.TestCase):
    def test_review_normalization_moves_only_the_general_note(self):
        anomaly = "列表与详情的状态标注不一致，待核对"
        row = {"review_reason": f"{anomaly}；{LAWS_REVIEW_NOTE}", "review_note": LAWS_REVIEW_NOTE}
        revised = normalize_review(row, LAWS_REVIEW_NOTE)
        self.assertEqual(revised, {"review_reason": anomaly, "review_note": LAWS_REVIEW_NOTE})
        self.assertEqual(normalize_review(revised, LAWS_REVIEW_NOTE), revised)
        self.assertEqual(normalize_review({"review_reason": LAWS_REVIEW_NOTE}, LAWS_REVIEW_NOTE)["review_reason"], "")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "foodmate-laws-seasoning"
            write_records(output, ("doc_id", "review_reason"), [
                {"doc_id": "a", "review_reason": LAWS_REVIEW_NOTE}, {"doc_id": "a", "review_reason": anomaly},
            ])
            with (output / "records.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([row["review_note"] for row in rows], [LAWS_REVIEW_NOTE] * 2)
            self.assertEqual([row["review_reason"] for row in rows], ["", anomaly])

    def test_snapshot_parts_maintain_document_boundaries_and_delta_order(self):
        fields = ("doc_id", "content")
        rows = [{"doc_id": "a", "content": "1" * 20}, {"doc_id": "b", "content": "2" * 20},
                {"doc_id": "a", "content": "3" * 20}]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            manifest = output / snapshot_parts(output, fields, rows, limit=70)
            parts = json.loads(manifest.read_text(encoding="utf-8"))["files"]
            self.assertEqual(len(parts), 2)
            with (manifest.parent / parts[0]["name"]).open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual([row["doc_id"] for row in csv.DictReader(stream)], ["a", "a"])
            with self.assertRaisesRegex(ValueError, "文档 a"):
                snapshot_parts(output, fields, rows, limit=50)
            first = output / write_records(output, fields, rows)
            added = {"doc_id": "c", "content": "new"}
            delta = output / write_records(output, fields, rows + [added], incremental=True)
            summary = json.loads(delta.read_text(encoding="utf-8"))
            self.assertEqual(summary["previous_batch"], json.loads(first.read_text(encoding="utf-8"))["batch_id"])
            self.assertEqual((summary["mode"], summary["documents"], summary["rows"]), ("delta", 1, 1))
            self.assertIsNone(write_records(output, fields, rows + [added], incremental=True))

    def test_recent_pages_scans_past_a_pinned_page_and_honors_limit(self):
        records = {"1": ["old"], "2": ["new"], "3": ["old"], "4": ["old"]}
        def load(url, _first):
            return {"records": [{"url": link} for link in records[url]], "next_url": str(int(url) + 1)}

        self.assertEqual(len(list(recent_pages("1", load, {"old"}, "url", 5))), 4)
        with self.assertRaisesRegex(ValueError, "重叠"):
            list(recent_pages("1", load, {"old"}, "url", 3))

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
