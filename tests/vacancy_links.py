"""Check vacancy destinations without interpreting access barriers as closures."""

import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from tests.test_utils import check_urls_concurrently, is_generic_careers_url


MISSING_STATUS = {404, 410}
MANUAL_CHROME_EVIDENCE_PATH = Path(__file__).with_name('chrome_vacancy_evidence.json')
MANUAL_CHROME_MAX_AGE = timedelta(hours=24)
APPLICATION_BUTTONS = ('Apply Now', 'How to apply')
UNAVAILABLE_PATH = re.compile(r"/(?:not-available|(?:job|vacancy|page)-not-found|404|410)(?:[/.]|$)", re.I)
SIGN_IN_PATH = re.compile(r"/(?:log-?in|sign-?in|signon|oauth2?|sso)(?:[/.]|$)", re.I)
UNAVAILABLE_NOTICE = re.compile(
    r"(?:(?:sorry|unfortunately)[, ]+)?(?:(?:this|the) )?"
    r"(?:job(?: (?:posting|listing|advert))?|vacancy|position|opportunity|role|"
    r"applications?(?: for (?:this|the) (?:job|vacancy|position|role))?) "
    r"(?:(?:is|are|has|have)(?: now| been| already)? )?"
    r"(?:not (?:found|available)|no longer (?:available|active|accepting applications)|closed|expired|removed)"
    r"(?:\s*[-–—.!].*)?|(?:404[ :–—-]+)?page not found(?:[.!])?",
    re.I,
)
ACCESS_TITLE = re.compile(
    r"^(?:just a moment|attention required|access denied|forbidden|request blocked|"
    r"security check|verify (?:you are human|your identity)|sign[ -]?in|log[ -]?in|"
    r"error: the request could not be satisfied)\b",
    re.I,
)
ACCESS_TEXT = re.compile(
    r"verify (?:that )?you are (?:a )?human|checking your browser before accessing|"
    r"performing security verification|please enable javascript and cookies to continue|"
    r"the request could not be satisfied|you do(?:n't| not) have permission to access",
    re.I,
)


def unavailable_notice(title, text):
    for value in (re.split(r"\s+[|–—]\s+", title, maxsplit=1)[0], *text.splitlines()):
        line = ' '.join(value.split())
        if UNAVAILABLE_NOTICE.fullmatch(line):
            return line
    return None


def access_notice(title, text, url):
    if ACCESS_TITLE.search(title.strip()) or ACCESS_TEXT.search(text):
        return 'access, security or sign-in page'
    if SIGN_IN_PATH.search(urlsplit(url or '').path):
        return 'redirected to sign-in'
    return None


def html_hint(data):
    """Escalate suspicious HTTP 200 pages for a check of what the browser shows."""
    if not re.search(rb'clos(?:ed|ure)|no longer|not available|not found|expired|access denied|'
                     rb'request blocked|just a moment|attention required|verify|could not be satisfied', data, re.I):
        return None
    soup = BeautifulSoup(data, 'html.parser')
    for element in soup.select('script, style, template, noscript, [hidden], [aria-hidden=true]'):
        if element.parent is not None:
            element.decompose()
    for element in soup.find_all(style=re.compile(r'display\s*:\s*none|visibility\s*:\s*hidden', re.I)):
        element.decompose()
    title = soup.title.get_text(' ', strip=True) if soup.title else ''
    text = soup.body.get_text('\n', strip=True) if soup.body else soup.get_text('\n', strip=True)
    hint = access_notice(title, text, '') or unavailable_notice(title, text)
    if hint:
        return hint
    for element in soup.find_all(('p', 'h1', 'h2', 'h3', 'li')):
        hint = unavailable_notice('', element.get_text(' ', strip=True))
        if hint:
            return hint
    return None


def destination_problem(original, final):
    path = urlsplit(final).path
    if UNAVAILABLE_PATH.search(path):
        return 'redirected to an unavailable vacancy page'
    source = urlsplit(original)
    target = urlsplit(final)
    if (source.netloc.lower(), source.path.rstrip('/')) != (target.netloc.lower(), path.rstrip('/')):
        if is_generic_careers_url(final) or path.rstrip('/').lower() in ('/search', '/job-search'):
            return 'redirected to a generic careers page'
    return None


def normalized_words(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def shows_vacancy(job_title, title, body):
    visible = normalized_words(f'{title}\n{body}')
    for variant in (job_title, re.sub(r'\([^)]*\)', '', job_title)):
        role = normalized_words(variant)
        if role and f' {role} ' in f' {visible} ':
            return True
    return False


def classify_browser(job, page):
    status = page['status']
    url = page['url']
    title = page['title']
    text = page['text']
    notice = access_notice(title, text, url)
    if notice:
        return 'unverified', notice
    if status in MISSING_STATUS:
        return 'broken', f'browser HTTP {status}'
    if not 200 <= status < 300:
        return 'unverified', page['error'] or f'browser HTTP {status}'
    notice = unavailable_notice(title, text) or destination_problem(job['apply_url'], url)
    if notice:
        return 'broken', notice
    if page['content_type'].split(';', 1)[0].lower() == 'application/pdf':
        return 'browser_open', 'browser loaded the role document'
    if text and shows_vacancy(job['title'], title, text):
        return 'browser_open', 'browser rendered the vacancy'
    return 'unverified', page['error'] or 'browser did not render the expected vacancy'


def find_chrome():
    if os.environ.get('CHROME_BIN'):
        return os.environ['CHROME_BIN']
    for binary in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'chrome', 'msedge'):
        executable = shutil.which(binary)
        if executable:
            return executable
    for path in ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                 '/Applications/Chromium.app/Contents/MacOS/Chromium',
                 '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge'):
        if os.path.isfile(path):
            return path
    return None


def probe_browser(urls, *, regular_chrome=False, capture_evidence=False):
    """Render fallback requests in a temporary Chrome profile, with no sign-in."""
    node = shutil.which('node')
    chrome = find_chrome()
    if not node or not chrome:
        return {}, 'browser fallback needs Node.js 22+ and Chrome or Chromium (set CHROME_BIN if needed)'
    script = Path(__file__).with_name('chrome_vacancy_probe.mjs')
    command = [node, str(script), chrome]
    worker_budget = 14
    if regular_chrome or capture_evidence:
        command.append('regular' if regular_chrome else 'headless')
    if regular_chrome:
        worker_budget = 32
    if capture_evidence:
        command.append('--capture-evidence')
    try:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        ) as process:
            try:
                stdout, stderr = process.communicate(
                    json.dumps(urls), timeout=math.ceil(len(urls) / 4) * worker_budget + 20,
                )
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                return {}, 'browser fallback timed out'
            if process.returncode != 0:
                return {}, stderr.strip()[:400] or 'browser fallback failed to start'
        pages = json.loads(stdout)
    except (OSError, ValueError) as error:
        return {}, f'browser fallback unavailable: {error}'
    return pages, None


def retry_in_regular_chrome(jobs, rows):
    unresolved = [row for row in rows if row['outcome'] == 'unverified']
    summary = dict(attempted=len(unresolved), browser_open=0, broken=0, unverified=0)
    if not unresolved:
        return summary

    by_id = {job['id']: job for job in jobs}
    urls = list(dict.fromkeys(row['url'] for row in unresolved))
    pages, error = probe_browser(urls, regular_chrome=True)
    for row in unresolved:
        page = pages.get(row['url'])
        if page:
            outcome, detail = classify_browser(by_id[row['id']], page)
            row['regular_browser'] = {'status': page['status'], 'url': page['url'], 'detail': detail}
        else:
            outcome = 'unverified'
            detail = error or 'regular Chrome produced no result'
            row['regular_browser'] = {'detail': detail}
        row.update(outcome=outcome, detail=detail)
        summary[outcome] += 1
    return summary


def evidence_timestamp(value):
    if not isinstance(value, str):
        raise ValueError('evidence timestamps must be ISO 8601 strings')
    timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if timestamp.tzinfo is None:
        raise ValueError('evidence timestamps need time zones')
    return timestamp


def manual_chrome_record_rejection(job, record, now):
    if not isinstance(record, dict):
        return 'the dated Chrome record is incomplete or malformed'
    if not job.get('apply_url') or record.get('url') != job['apply_url']:
        return 'the vacancy URL differs from the dated Chrome record'
    try:
        observed = evidence_timestamp(record.get('observed_at'))
    except ValueError:
        return 'the observation timestamp needs a valid ISO 8601 date, time, and time zone'
    if observed > now:
        return 'the Chrome observation is dated in the future'
    if now - observed >= MANUAL_CHROME_MAX_AGE:
        return 'the Chrome observation is 24 hours old or older'
    outcome = record.get('outcome', 'live')
    if outcome == 'inconclusive':
        return None
    if outcome != 'live':
        return 'the Chrome observation outcome must be live or inconclusive'
    try:
        closes = evidence_timestamp(record['closes_at'])
        title = normalized_words(record['title'])
        employer = normalized_words(record['employer'])
        button = record['application_button']
    except (AttributeError, KeyError, TypeError, ValueError):
        return 'the dated Chrome record is incomplete or malformed'
    titles = (job['title'], re.sub(r'\([^)]*\)', '', job['title']))
    if (not title or not employer or employer != normalized_words(job.get('org') or '')
            or title not in map(normalized_words, titles) or button not in APPLICATION_BUTTONS):
        return 'the dated Chrome record does not confirm this vacancy and its application button'
    if now >= closes:
        return 'the advertised closing time has passed'
    return None


def apply_manual_chrome_evidence(jobs, rows):
    unresolved = [row for row in rows if row['outcome'] == 'unverified']
    if not unresolved:
        return None
    try:
        records = json.loads(MANUAL_CHROME_EVIDENCE_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 'dated Chrome evidence could not be read'
    if not isinstance(records, dict):
        return 'dated Chrome evidence must be keyed by listing ID'

    now = datetime.now(timezone.utc)
    by_id = {job['id']: job for job in jobs}
    for row in unresolved:
        job_id = row['id']
        if job_id not in records:
            continue
        record = records[job_id]
        rejection = manual_chrome_rejection(by_id[job_id], row, record, now)
        if rejection:
            row['manual_chrome'] = {'status': 'rejected', 'detail': rejection}
        else:
            row['manual_chrome'] = {**record, 'status': 'accepted', 'live_detail': row['detail']}
            row.update(outcome='manual_open', detail=f"regular Chrome observation at {record['observed_at']}")
    return None


def manual_chrome_rejection(job, row, record, now):
    current_statuses = (row['http_status'], row.get('browser_status'), row.get('regular_browser', {}).get('status'))
    if (MISSING_STATUS.intersection(current_statuses)
            or destination_problem(row['url'], row['http_url'] or row['url'])
            or unavailable_notice('', row['http_detail'] or '')):
        return 'the current check indicates the vacancy may be unavailable'

    rejection = manual_chrome_record_rejection(job, record, now)
    if rejection:
        return rejection
    if record.get('outcome') == 'inconclusive':
        return record.get('detail') or 'the latest Chrome observation was inconclusive'
    return None


def audit_vacancy_links(jobs, *, regular_chrome=False):
    urls = list(dict.fromkeys(job['apply_url'] for job in jobs if job.get('apply_url')))
    http = check_urls_concurrently(urls, inspect_html=html_hint)
    observations = {}
    for url, (status, final_url, detail) in http.items():
        notice = access_notice('', '', final_url) or destination_problem(url, final_url)
        observations[url] = (status, final_url, detail or notice)
    fallback = [url for url, (status, _, detail) in observations.items() if status != 200 or detail]
    pages, driver_error = probe_browser(fallback) if fallback else ({}, None)
    attempted = set(fallback)
    rows = []

    for job in jobs:
        url = job.get('apply_url')
        status, final_url, http_detail = observations.get(url, (0, url, 'missing vacancy URL'))
        page = pages.get(url)
        if url not in http:
            outcome, detail = 'broken', 'missing vacancy URL'
        elif url not in attempted:
            outcome, detail = 'http_open', 'HTTP 200'
        elif page:
            outcome, detail = classify_browser(job, page)
        elif status in MISSING_STATUS or UNAVAILABLE_PATH.search(urlsplit(final_url).path):
            outcome, detail = 'broken', http_detail or f'HTTP {status}'
        else:
            outcome = 'unverified'
            detail = driver_error or 'browser fallback produced no result'
        row = {
            'id': job['id'], 'url': url, 'outcome': outcome, 'detail': detail,
            'http_status': status, 'http_url': final_url, 'http_detail': http_detail,
        }
        if page:
            row.update(browser_status=page['status'], browser_url=page['url'])
        rows.append(row)

    audit = {'links': rows}
    if regular_chrome:
        audit['regular_chrome'] = retry_in_regular_chrome(jobs, rows)
    evidence_error = apply_manual_chrome_evidence(jobs, rows)
    if evidence_error:
        audit['manual_chrome_error'] = evidence_error
    counts = dict.fromkeys(('http_open', 'browser_open', 'manual_open', 'broken', 'unverified'), 0)
    for row in rows:
        counts[row['outcome']] += 1
    audit['summary'] = counts
    return audit
