import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const WORKERS = 4;
const PAGE_TIMEOUT = 12_000;
const REGULAR_PAGE_TIMEOUT = 30_000;
const COMMAND_TIMEOUT = 3_000;
const STARTUP_TIMEOUT = 10_000;
const SETTLE_TIME = 1_800;

const FRAME_SNAPSHOT = `(() => ({
  url: location.href,
  title: document.title,
  ready: document.readyState,
  emptyMain: document.querySelector('main, [role="main"]')?.innerText?.trim() === '',
  text: (document.body?.innerText || '').trim().slice(0, 24_000),
}))()`;

function readVacancyEvidence() {
  const article = document.querySelector('article.article-job-detail');
  const heading = article?.querySelector('h1.job-title');
  const summary = heading?.closest('.job-summary');
  const visible = (element) => element?.checkVisibility?.({ checkOpacity: true, checkVisibilityCSS: true })
    && !element.closest('[hidden], [aria-hidden="true"], [inert]');
  if (!summary || !visible(heading)) return null;

  const employer = Array.from(summary.querySelectorAll('a[href*="/organisation/"]'))
    .find((link) => visible(link) && link.innerText.trim());
  const application = Array.from(summary.querySelectorAll('button[id="ApplyButton"]'))
    .find((button) => visible(button) && !button.matches(':disabled')
      && !button.closest('[aria-disabled="true"]')
      && ['Apply Now', 'How to apply'].includes(button.innerText.trim()));

  return {
    url: location.href,
    title: heading.innerText.trim(),
    employer: employer?.innerText.trim() || '',
    application_button: application?.innerText.trim() || '',
    text: article.innerText.trim(),
    observed_at: new Date().toISOString(),
  };
}

async function browserEndpoint(profile, stopped) {
  const deadline = performance.now() + STARTUP_TIMEOUT;
  while (performance.now() < deadline) {
    const reason = stopped();
    if (reason) throw new Error(reason);
    try {
      const [port, route] = (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split(/\r?\n/);
      if (/^\d+$/.test(port) && route?.startsWith('/devtools/browser/')) {
        return `ws://127.0.0.1:${port}${route}`;
      }
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    await sleep(100);
  }
  throw new Error('Chrome did not start its DevTools endpoint');
}

async function connect(socket) {
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Chrome DevTools did not connect')), COMMAND_TIMEOUT);
    socket.addEventListener('open', () => {
      clearTimeout(timer);
      resolve();
    }, { once: true });
    socket.addEventListener('error', () => {
      clearTimeout(timer);
      reject(new Error('Could not connect to Chrome DevTools'));
    }, { once: true });
  });

  const pending = new Map();
  const events = new Map();
  let nextId = 0;

  socket.addEventListener('message', ({ data }) => {
    const message = JSON.parse(data);
    if (message.method) events.get(message.sessionId)?.(message.method, message.params);
    const request = pending.get(message.id);
    if (!request) return;
    if (message.error) request.reject(new Error(message.error.message));
    else request.resolve(message.result);
  });
  socket.addEventListener('close', () => {
    for (const request of pending.values()) request.reject(new Error('Chrome DevTools disconnected'));
  });

  function send(method, params = {}, sessionId, timeout = COMMAND_TIMEOUT) {
    const id = ++nextId;
    let timer;
    return new Promise((resolve, reject) => {
      if (socket.readyState !== WebSocket.OPEN) {
        reject(new Error('Chrome DevTools is not connected'));
        return;
      }
      pending.set(id, { resolve, reject });
      timer = setTimeout(() => reject(new Error(`${method} timed out`)), timeout);
      socket.send(JSON.stringify({ id, method, params, sessionId }));
    }).finally(() => {
      clearTimeout(timer);
      pending.delete(id);
    });
  }

  return { send, events };
}

async function probe(browser, url, regular, captureEvidence) {
  const result = { status: 0, url, title: '', text: '', content_type: '', error: null };
  const pageTimeout = regular ? REGULAR_PAGE_TIMEOUT : PAGE_TIMEOUT;
  const deadline = performance.now() + pageTimeout;
  let targetId;
  let sessionId;
  let topFrameId;
  let receivedAt;
  let previousText;
  let ready = false;
  const send = (method, params) => {
    const remaining = deadline - performance.now();
    if (remaining <= 0) throw new Error('Chrome page load timed out');
    return browser.send(method, params, sessionId, Math.min(remaining, COMMAND_TIMEOUT));
  };

  try {
    ({ targetId } = await send('Target.createTarget', { url: 'about:blank' }));
    ({ sessionId } = await send('Target.attachToTarget', { targetId, flatten: true }));
    const { frameTree } = await send('Page.getFrameTree');
    topFrameId = frameTree.frame.id;

    browser.events.set(sessionId, (method, params) => {
      if (method === 'Page.frameNavigated' && !params.frame.parentId) {
        topFrameId = params.frame.id;
      }
      if (method !== 'Network.responseReceived' || params.type !== 'Document' || params.frameId !== topFrameId) return;
      const response = params.response;
      if (!/^https?:\/\//i.test(response.url)) return;
      result.status = response.status;
      result.url = response.url;
      result.content_type = response.mimeType;
      result.title = '';
      result.text = '';
      delete result.vacancy_evidence;
      previousText = undefined;
      receivedAt = performance.now();
    });

    await Promise.all([send('Network.enable'), send('Page.enable')]);
    const remaining = deadline - performance.now();
    if (remaining <= 0) throw new Error('Chrome page load timed out');
    const { errorText, isDownload } = await browser.send('Page.navigate', { url }, sessionId, remaining);
    if (errorText && !isDownload) result.error = errorText;
    if (isDownload && result.status) return result;

    while (performance.now() < deadline) {
      await sleep(200);
      try {
        const { result: snapshot } = await send('Runtime.evaluate', { expression: FRAME_SNAPSHOT, returnByValue: true });
        const page = snapshot.value;
        if (!page) continue;
        result.title = page.title;
        result.text = page.text;
        if (result.status && /^https?:\/\//i.test(page.url)) result.url = page.url;
        const fileLoaded = result.status && /^(?:application\/pdf|application\/(?:msword|vnd\.)|image\/)/i.test(result.content_type);
        const lines = regular ? page.text.split('\n') : [page.text];
        const loadingMessage = lines.some((line) => /^(?:loading|please wait)[\s.…]*$/i.test(line.trim()));
        const emptyMain = regular && result.status >= 200 && result.status < 300 && page.emptyMain;
        const rendered = page.ready !== 'loading' && page.text && !loadingMessage && !emptyMain
          && previousText === page.text;
        const settled = receivedAt && performance.now() - receivedAt >= SETTLE_TIME;
        if (result.error || fileLoaded || (rendered && settled)) {
          if (captureEvidence && rendered && settled && !result.error && result.status >= 200 && result.status < 300) {
            const { result: evidenceSnapshot } = await send('Runtime.evaluate', {
              expression: `(${readVacancyEvidence})()`, returnByValue: true,
            });
            const { url: observedUrl, ...evidence } = evidenceSnapshot.value ?? {};
            if (observedUrl === result.url) result.vacancy_evidence = evidence;
          }
          ready = true;
          break;
        }
        previousText = page.text;
      } catch (error) {
        if (!/context (?:was destroyed|with specified id)|Cannot find default execution context/i.test(error.message)) throw error;
      }
    }
    if (!ready && !result.error) result.error = 'Chrome did not finish rendering the page in time';
  } catch (error) {
    result.error = error.message;
  } finally {
    browser.events.delete(sessionId);
    if (targetId) await browser.send('Target.closeTarget', { targetId }, undefined, 1_000).catch(() => {});
  }
  return result;
}

async function checkAll(browser, urls, regular, captureEvidence) {
  const results = new Map();
  let next = 0;
  async function worker() {
    while (next < urls.length) {
      const url = urls[next++];
      results.set(url, await probe(browser, url, regular, captureEvidence));
    }
  }
  await Promise.all(Array.from({ length: Math.min(WORKERS, urls.length) }, worker));
  return Object.fromEntries(results);
}

async function main() {
  const [chromeExecutable, mode = 'headless', evidenceFlag] = process.argv.slice(2);
  if (!chromeExecutable) throw new Error('Pass the Chrome or Chromium executable path');
  if (mode !== 'headless' && mode !== 'regular') throw new Error('Expected Chrome mode headless or regular');
  if (evidenceFlag && evidenceFlag !== '--capture-evidence') throw new Error('Expected --capture-evidence or no flag');
  if (typeof WebSocket !== 'function') throw new Error('The browser probe requires Node.js 22 or newer');
  const regular = mode === 'regular';
  const captureEvidence = evidenceFlag === '--capture-evidence';
  let input = '';
  for await (const chunk of process.stdin.setEncoding('utf8')) input += chunk;
  const urls = JSON.parse(input);
  if (!Array.isArray(urls) || !urls.every((url) => typeof url === 'string' && /^https?:\/\//i.test(url))) {
    throw new Error('Expected a JSON array of HTTP or HTTPS URLs');
  }
  if (!urls.length) return {};

  const profile = await mkdtemp(join(tmpdir(), 'vacancy-chrome-'));
  let chrome;
  let socket;
  let browser;
  let failure;
  let exited = false;
  let exit;
  const interrupt = () => {
    failure = 'Chrome probe interrupted';
    socket?.close();
    chrome?.kill();
  };
  process.once('SIGINT', interrupt);
  process.once('SIGTERM', interrupt);

  try {
    chrome = spawn(chromeExecutable, [
      ...(regular ? [] : ['--headless', '--disable-gpu']),
      '--no-first-run', '--no-default-browser-check',
      '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank',
    ], { stdio: 'ignore', windowsHide: !regular });
    exit = new Promise((resolve) => {
      function stopped(message) {
        failure ||= message;
        exited = true;
        resolve();
      }
      chrome.once('error', (error) => stopped(error.message));
      chrome.once('exit', (code, signal) => stopped(`Chrome exited (${signal || code})`));
    });
    socket = new WebSocket(await browserEndpoint(profile, () => failure));
    browser = await connect(socket);
    const results = await checkAll(browser, [...new Set(urls)], regular, captureEvidence);
    if (failure === 'Chrome probe interrupted') throw new Error(failure);
    return results;
  } finally {
    if (browser) await browser.send('Browser.close', {}, undefined, 800).catch(() => {});
    socket?.close();
    if (exit && !exited) {
      await Promise.race([exit, sleep(400)]);
      if (!exited) {
        chrome.kill();
        await Promise.race([exit, sleep(800)]);
        if (!exited) {
          chrome.kill('SIGKILL');
          await Promise.race([exit, sleep(400)]);
        }
      }
    }
    process.off('SIGINT', interrupt);
    process.off('SIGTERM', interrupt);
    await rm(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
  }
}

try {
  process.stdout.write(`${JSON.stringify(await main())}\n`);
} catch (error) {
  process.stderr.write(`${error.message}\n`);
  process.exitCode = 1;
}
