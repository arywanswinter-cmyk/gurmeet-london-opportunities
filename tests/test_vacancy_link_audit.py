import unittest
from unittest.mock import call, patch

from tests.vacancy_links import audit_vacancy_links, classify_browser, html_hint


class TestVacancyLinkAudit(unittest.TestCase):
    def setUp(self):
        self.job = {
            'id': 'test-01',
            'title': 'Research Officer (HEO)',
            'apply_url': 'https://employer.example/vacancy/41',
        }

    def page(self, status=200, **fields):
        return {
            'status': status, 'url': self.job['apply_url'], 'title': 'Research Officer',
            'text': 'Research Officer\nApplications open.\nApply now',
            'content_type': 'text/html', 'error': None, **fields,
        }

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
        self.assertEqual(audit['summary'], {'http_open': 0, 'browser_open': 1, 'broken': 1, 'unverified': 1})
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
