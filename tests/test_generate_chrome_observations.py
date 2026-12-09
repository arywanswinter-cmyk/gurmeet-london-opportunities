import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.generate_chrome_observations import generate_template
from tests.refresh_chrome_evidence import refresh_evidence


class TestGenerateChromeObservations(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.report = Path(directory.name) / 'suite-report.json'
        self.output = Path(directory.name) / 'observations.json'
        self.jobs = {
            f'test-{number:02}': {
                'id': f'test-{number:02}',
                'apply_url': f'https://employer.example/vacancy/{number}',
                'org': 'Example Employer',
                'title': f'Officer {number}',
            }
            for number in range(1, 6)
        }
        jobs = patch(
            'tests.generate_chrome_observations.load_jobs_from_index',
            return_value=list(self.jobs.values()),
        )
        jobs.start()
        self.addCleanup(jobs.stop)

    def row(self, listing_id, outcome, **fields):
        return {'id': listing_id, 'url': self.jobs[listing_id]['apply_url'], 'outcome': outcome, **fields}

    def write_report(self, links):
        records = [{'vacancy_link_audit': {'links': links}}]
        self.report.write_text(json.dumps({'tiers': {'tier_1': {'records': records}}}), encoding='utf-8')

    def read_template(self):
        return json.loads(self.output.read_text(encoding='utf-8'))

    def test_template_keeps_links_without_live_verification_and_leaves_evidence_blank(self):
        earlier_evidence = {
            'observed_at': '2026-12-09T11:45:18Z',
            'closes_at': '2026-12-31T17:00:00Z',
            'application_button': 'Apply Now',
            'outcome': 'live',
        }
        self.write_report([
            self.row('test-01', 'unverified'),
            self.row('test-02', 'manual_open', manual_chrome=earlier_evidence),
            self.row('test-03', 'http_open'),
            self.row('test-04', 'browser_open'),
            self.row('test-05', 'broken'),
        ])

        self.assertEqual(generate_template(self.report, self.output), 2)
        self.assertEqual(self.read_template(), {
            listing_id: {
                'url': self.jobs[listing_id]['apply_url'],
                'employer': self.jobs[listing_id]['org'],
                'title': self.jobs[listing_id]['title'],
                'observed_at': '',
                'closes_at': '',
                'application_button': '',
                'outcome': '',
            }
            for listing_id in ('test-01', 'test-02')
        })

    def test_report_with_no_manual_candidates_generates_an_empty_object(self):
        self.write_report([self.row('test-01', 'browser_open')])

        self.assertEqual(generate_template(self.report, self.output), 0)
        self.assertEqual(self.read_template(), {})

    def test_missing_or_malformed_vacancy_audit_is_rejected(self):
        for report in ('{"tiers":', '{"tiers":{"tier_1":{"records":[{"status":"SKIP"}]}}}', '{}'):
            with self.subTest(report=report):
                self.report.write_text(report, encoding='utf-8')
                with self.assertRaises(ValueError):
                    generate_template(self.report, self.output)
                self.assertFalse(self.output.exists())

    def test_a_changed_url_rejects_the_report_before_creating_a_template(self):
        self.write_report([
            self.row('test-01', 'unverified'),
            self.row('test-02', 'manual_open', url='https://employer.example/old-vacancy'),
        ])

        with self.assertRaises(ValueError):
            generate_template(self.report, self.output)
        self.assertFalse(self.output.exists())

    def test_existing_observations_are_never_overwritten(self):
        self.write_report([self.row('test-01', 'unverified')])
        self.output.write_text('{"finished": true}\n', encoding='utf-8')
        previous = self.output.read_bytes()

        with self.assertRaises(FileExistsError):
            generate_template(self.report, self.output)
        self.assertEqual(self.output.read_bytes(), previous)

    def test_unfilled_template_cannot_refresh_evidence(self):
        self.write_report([self.row('test-01', 'unverified')])
        generate_template(self.report, self.output)
        evidence = self.output.with_name('chrome_vacancy_evidence.json')
        evidence.write_text('{}\n', encoding='utf-8')
        previous = evidence.read_bytes()

        with patch(
            'tests.refresh_chrome_evidence.load_jobs_from_index',
            return_value=list(self.jobs.values()),
        ), self.assertRaises(ValueError):
            refresh_evidence(self.output, evidence)

        self.assertEqual(evidence.read_bytes(), previous)


if __name__ == '__main__':
    unittest.main()
