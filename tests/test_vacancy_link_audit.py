import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

from tests.vacancy_links import audit_vacancy_links, classify_browser, html_hint


class TestVacancyLinkAudit(unittest.TestCase):
    def setUp(self):
        self.job = {
            'id': 'test-01',
            'org': 'Example Employer',
            'title': 'Research Officer (HEO)',
            'apply_url': 'https://employer.example/vacancy/41',
        }

    def page(self, status=200, **fields):
        return {
            'status': status, 'url': self.job['apply_url'], 'title': 'Research Officer',
            'text': 'Research Officer\nApplications open.\nApply now',
            'content_type': 'text/html', 'error': None, **fields,
        }

    def manual_evidence(self, **fields):
        return {
            self.job['id']: {
                'url': self.job['apply_url'],
                'observed_at': '2026-12-09T11:30:00Z',
                'closes_at': '2026-12-09T17:00:00Z',
                'employer': self.job['org'],
                'title': 'Research Officer',
                'application_button': 'Apply Now',
                **fields,
            },
        }

    def audit_with_evidence(self, document, browser_pages=None, http_result=None):
        url = self.job['apply_url']
        browser_pages = browser_pages if browser_pages is not None else [self.page(403)]
        http_result = http_result if http_result is not None else (403, url, 'Forbidden')
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'chrome_vacancy_evidence.json'
            path.write_text(document, encoding='utf-8')
            with patch('tests.vacancy_links.MANUAL_CHROME_EVIDENCE_PATH', path), \
                 patch('tests.vacancy_links.datetime', wraps=datetime) as clock, \
                 patch('tests.vacancy_links.check_urls_concurrently', return_value={url: http_result}), \
                 patch('tests.vacancy_links.probe_browser',
                       side_effect=[({url: page}, None) for page in browser_pages]) as browser:
                clock.now.return_value = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
                audit = audit_vacancy_links([self.job], regular_chrome=len(browser_pages) > 1)
        return audit, browser.call_args_list

    def test_recovers_tls_error_when_browser_renders_role(self):
        url = self.job['apply_url']
        with patch('tests.vacancy_links.check_urls_concurrently', return_value={url: (0, url, 'TLS error')}), \
             patch('tests.vacancy_links.probe_browser', return_value=({url: self.page()}, None)) as browser:
            audit = audit_vacancy_links([self.job])
        browser.assert_called_once_with([url])
        self.assertEqual(audit['summary']['browser_open'], 1)
        self.assertEqual(audit['links'][0]['http_status'], 0)
        self.assertEqual(audit['links'][0]['browser_status'], 200)

    def test_access_errors_and_blank_pages_are_unverified(self):
        for page in (self.page(403), self.page(502), self.page(title='Just a moment…'),
                     self.page(url='https://employer.example/login'), self.page(text=''),
                     self.page(title='Careers with us', text='Welcome to the careers site')):
            with self.subTest(page=page):
                self.assertEqual(classify_browser(self.job, page)[0], 'unverified')

    def test_recovers_vacancy_with_parenthesized_title_in_the_middle(self):
        title = 'Head of Channels and Strategy (Courts and Justice), MoJ Digital Team'
        job = dict(self.job, title=title)
        self.assertEqual(classify_browser(job, self.page(title=title, text=title + '\nApply online'))[0], 'browser_open')

    def test_browser_404_and_visible_closure_are_broken(self):
        for page in (self.page(404), self.page(410),
                     self.page(text='Research Officer\nUnfortunately, this vacancy has now closed.'),
                     self.page(title='Job not available'), self.page(url='https://employer.example/jobs')):
            with self.subTest(page=page):
                self.assertEqual(classify_browser(self.job, page)[0], 'broken')

    def test_http_hint_escalates_a_soft_closure_but_ignores_hidden_notice(self):
        self.assertTrue(html_hint(b'<main><p>This vacancy <b>has closed.</b></p></main>'))
        self.assertIsNone(html_hint(b'<template>This vacancy has closed.</template><p>Apply now</p>'))

    def test_http_challenge_stays_unverified_without_the_browser(self):
        url = self.job['apply_url']
        with patch('tests.vacancy_links.check_urls_concurrently', return_value={url: (403, url, 'Forbidden')}), \
             patch('tests.vacancy_links.probe_browser', return_value=({}, 'Chrome is unavailable')):
            audit = audit_vacancy_links([self.job])
        self.assertEqual(audit['summary']['unverified'], 1)
        self.assertEqual(audit['summary']['broken'], 0)
        self.assertIn('Chrome is unavailable', audit['links'][0]['detail'])

    def test_successful_http_result_does_not_start_the_browser(self):
        url = self.job['apply_url']
        with patch('tests.vacancy_links.check_urls_concurrently', return_value={url: (200, url, None)}), \
             patch('tests.vacancy_links.probe_browser') as browser:
            audit = audit_vacancy_links([self.job])
        browser.assert_not_called()
        self.assertEqual(audit['summary']['http_open'], 1)

    def test_regular_chrome_retries_only_inconclusive_links(self):
        url = self.job['apply_url']
        other = dict(self.job, id='test-02', apply_url='https://employer.example/vacancy/42')
        broken = dict(self.job, id='test-03', apply_url='https://employer.example/vacancy/43')
        urls = [url, other['apply_url'], broken['apply_url']]
        first_browser = {u: self.page(403, url=u) for u in urls}
        first_browser[broken['apply_url']] = self.page(410, url=broken['apply_url'])
        second_browser = {url: self.page(), other['apply_url']: self.page(403, url=other['apply_url'])}

        with patch('tests.vacancy_links.check_urls_concurrently',
                   return_value={u: (403, u, 'Forbidden') for u in urls}), \
             patch('tests.vacancy_links.probe_browser',
                   side_effect=[(first_browser, None), (second_browser, None)]) as browser:
            audit = audit_vacancy_links([self.job, other, broken], regular_chrome=True)

        self.assertEqual(browser.call_args_list, [call(urls), call(urls[:2], regular_chrome=True)])
        self.assertEqual(audit['summary'], {
            'http_open': 0, 'browser_open': 1, 'manual_open': 0, 'broken': 1, 'unverified': 1,
        })
        self.assertEqual(audit['regular_chrome'], {'attempted': 2, 'browser_open': 1, 'broken': 0, 'unverified': 1})
        self.assertEqual(audit['links'][0]['browser_status'], 403)
        self.assertEqual(audit['links'][0]['regular_browser']['status'], 200)
        self.assertNotIn('regular_browser', audit['links'][2])

    def test_unavailable_regular_chrome_preserves_inconclusive_status(self):
        url = self.job['apply_url']
        with patch('tests.vacancy_links.check_urls_concurrently', return_value={url: (403, url, 'Forbidden')}), \
             patch('tests.vacancy_links.probe_browser',
                   side_effect=[({url: self.page(403)}, None), ({}, 'Chrome failed to start')]):
            audit = audit_vacancy_links([self.job], regular_chrome=True)
        self.assertEqual(audit['summary']['unverified'], 1)
        self.assertEqual(audit['links'][0]['regular_browser']['detail'], 'Chrome failed to start')

    def test_fresh_manual_chrome_evidence_applies_after_both_browser_checks(self):
        evidence = self.manual_evidence()
        audit, browser_calls = self.audit_with_evidence(json.dumps(evidence), [self.page(403), self.page(403)])

        url = self.job['apply_url']
        self.assertEqual(browser_calls, [call([url]), call([url], regular_chrome=True)])
        self.assertEqual(audit['summary']['manual_open'], 1)
        self.assertEqual(audit['summary']['unverified'], 0)
        row = audit['links'][0]
        self.assertEqual(row['outcome'], 'manual_open')
        self.assertEqual(row['http_status'], 403)
        self.assertEqual(row['browser_status'], 403)
        self.assertEqual(row['regular_browser']['status'], 403)
        recorded = row['manual_chrome']
        self.assertEqual(recorded['status'], 'accepted')
        self.assertEqual(recorded['observed_at'], evidence[self.job['id']]['observed_at'])
        self.assertEqual(recorded['closes_at'], evidence[self.job['id']]['closes_at'])

    def test_stale_expired_or_mismatched_manual_chrome_evidence_stays_unverified(self):
        rejected = {
            'stale at 24 hours': {'observed_at': '2026-12-08T12:00:00Z'},
            'past the closing time': {'closes_at': '2026-12-09T12:00:00Z'},
            'future observation': {'observed_at': '2026-12-09T12:01:00Z'},
            'missing time zone': {'observed_at': '2026-12-09T11:30:00'},
            'changed URL': {'url': 'https://employer.example/vacancy/42'},
            'changed employer': {'employer': 'Other Employer'},
            'unrelated title': {'title': 'Designer'},
            'missing application button': {'application_button': ''},
        }
        for reason, overrides in rejected.items():
            with self.subTest(reason=reason):
                audit, _ = self.audit_with_evidence(json.dumps(self.manual_evidence(**overrides)))
                self.assertEqual(audit['summary']['manual_open'], 0)
                self.assertEqual(audit['summary']['unverified'], 1)
                self.assertEqual(audit['links'][0]['manual_chrome']['status'], 'rejected')

    def test_current_browser_results_take_precedence_over_manual_chrome_evidence(self):
        current_results = [
            (self.page(), 'browser_open'),
            (self.page(410), 'broken'),
            (self.page(text='Research Officer\nUnfortunately, this vacancy has now closed.'), 'broken'),
        ]
        for page, expected in current_results:
            with self.subTest(page=page):
                audit, _ = self.audit_with_evidence(json.dumps(self.manual_evidence()), [self.page(403), page])
                self.assertEqual(audit['summary']['manual_open'], 0)
                self.assertEqual(audit['links'][0]['outcome'], expected)

    def test_http_closure_hint_blocks_fresh_manual_evidence_when_the_browser_is_blocked(self):
        url = self.job['apply_url']
        audit, _ = self.audit_with_evidence(
            json.dumps(self.manual_evidence()), http_result=(200, url, 'This vacancy has closed.'),
        )
        self.assertEqual(audit['summary']['manual_open'], 0)
        self.assertEqual(audit['links'][0]['outcome'], 'unverified')
        self.assertEqual(audit['links'][0]['manual_chrome']['status'], 'rejected')

    def test_malformed_manual_chrome_evidence_leaves_the_link_unverified(self):
        audit, _ = self.audit_with_evidence('{"unfinished":')
        self.assertEqual(audit['summary']['manual_open'], 0)
        self.assertEqual(audit['links'][0]['outcome'], 'unverified')
