import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.run_chrome_review import run_review


class TestRunChromeReview(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        self.source = folder / 'observations.json'
        self.evidence = folder / 'chrome_vacancy_evidence.json'
        self.output = folder / 'review'
        self.job = {
            'id': 'test-01',
            'apply_url': 'https://employer.example/vacancy',
            'org': 'Example Employer',
            'title': 'Project Officer',
        }
        self.observation = {
            'url': self.job['apply_url'],
            'observed_at': (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
            'outcome': 'inconclusive',
        }
        self.source.write_text(json.dumps({self.job['id']: self.observation}), encoding='utf-8')
        self.evidence.write_text('{}\n', encoding='utf-8')
        evidence_path = patch('tests.run_chrome_review.MANUAL_CHROME_EVIDENCE_PATH', self.evidence)
        evidence_path.start()
        self.addCleanup(evidence_path.stop)
        for module in ('tests.refresh_chrome_evidence', 'tests.generate_chrome_observations'):
            catalog = patch(f'{module}.load_jobs_from_index', return_value=[self.job])
            catalog.start()
            self.addCleanup(catalog.stop)

    def suite_writes_report(self, exit_code, outcome):
        def run(command, **kwargs):
            report = {
                'tiers': {'tier_1': {'records': [{'vacancy_link_audit': {'links': [{
                    'id': self.job['id'], 'url': self.job['apply_url'], 'outcome': outcome,
                }]}}]}},
            }
            Path(command[-1]).write_text(json.dumps(report), encoding='utf-8')
            return subprocess.CompletedProcess(command, exit_code)

        return run

    def test_inconclusive_suite_generates_a_blank_checklist_and_returns_two(self):
        original_source = self.source.read_bytes()
        write_report = self.suite_writes_report(2, 'unverified')

        def run(command, *, env, check, **kwargs):
            self.assertEqual(json.loads(self.evidence.read_text()), {self.job['id']: self.observation})
            self.assertEqual(command[:-1], [
                sys.executable, '-u', '-m', 'tests.run_tests', '--regular-chrome', '--json-report',
            ])
            self.assertEqual(Path(command[-1]).resolve(), (self.output / 'suite-report.json').resolve())
            self.assertFalse(check)
            self.assertNotIn('SKIP_NETWORK', env)
            return write_report(command)

        with patch.dict(os.environ, {'SKIP_NETWORK': 'true'}), \
             patch('tests.run_chrome_review.subprocess.run', side_effect=run) as suite:
            self.assertEqual(run_review(self.source, self.output), 2)
            self.assertEqual(os.environ['SKIP_NETWORK'], 'true')

        suite.assert_called_once()
        template = json.loads((self.output / 'next-observations.json').read_text())
        self.assertEqual(template, {self.job['id']: {
            'url': self.job['apply_url'],
            'employer': self.job['org'],
            'title': self.job['title'],
            'observed_at': '',
            'closes_at': '',
            'application_button': '',
            'outcome': '',
        }})
        self.assertEqual(self.source.read_bytes(), original_source)

    def test_passing_and_failed_suites_preserve_their_exit_codes(self):
        for exit_code, outcome in ((0, 'browser_open'), (1, 'broken')):
            with self.subTest(exit_code=exit_code):
                output = self.output.with_name(f'review-{exit_code}')
                with patch('tests.run_chrome_review.subprocess.run',
                           side_effect=self.suite_writes_report(exit_code, outcome)):
                    self.assertEqual(run_review(self.source, output), exit_code)
                self.assertEqual(json.loads((output / 'next-observations.json').read_text()), {})

    def test_empty_checklist_is_a_no_op_import_and_still_runs_the_suite(self):
        self.source.write_text('{}\n', encoding='utf-8')
        self.evidence.write_text(json.dumps({self.job['id']: self.observation}), encoding='utf-8')
        original_evidence = self.evidence.read_bytes()
        with patch('tests.run_chrome_review.subprocess.run',
                   side_effect=self.suite_writes_report(0, 'browser_open')) as suite:
            self.assertEqual(run_review(self.source, self.output), 0)

        suite.assert_called_once()
        self.assertEqual(self.evidence.read_bytes(), original_evidence)
        self.assertEqual(json.loads((self.output / 'next-observations.json').read_text()), {})

    def test_missing_report_does_not_generate_a_checklist(self):
        with patch('tests.run_chrome_review.subprocess.run',
                   return_value=subprocess.CompletedProcess([], 1)), \
             patch('tests.run_chrome_review.generate_template') as generate, \
             self.assertRaises(ValueError):
            run_review(self.source, self.output)

        generate.assert_not_called()
        self.assertFalse((self.output / 'next-observations.json').exists())

    def test_invalid_import_does_not_run_the_suite_or_leave_an_output_directory(self):
        blank = {
            'url': self.job['apply_url'],
            'employer': self.job['org'],
            'title': self.job['title'],
            'observed_at': '',
            'closes_at': '',
            'application_button': '',
            'outcome': '',
        }
        self.source.write_text(json.dumps({self.job['id']: blank}), encoding='utf-8')
        original_evidence = self.evidence.read_bytes()
        with patch('tests.run_chrome_review.subprocess.run') as suite, \
             patch('tests.run_chrome_review.generate_template') as generate, \
             self.assertRaises(ValueError):
            run_review(self.source, self.output)

        suite.assert_not_called()
        generate.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.evidence.read_bytes(), original_evidence)

    def test_existing_directory_is_rejected_before_importing_or_using_its_report(self):
        self.output.mkdir()
        report = self.output / 'suite-report.json'
        report.write_text('{}\n', encoding='utf-8')
        with patch('tests.run_chrome_review.refresh_evidence') as refresh, \
             patch('tests.run_chrome_review.subprocess.run') as suite, \
             self.assertRaises(FileExistsError):
            run_review(self.source, self.output)

        refresh.assert_not_called()
        suite.assert_not_called()
        self.assertEqual(report.read_bytes(), b'{}\n')


if __name__ == '__main__':
    unittest.main()
