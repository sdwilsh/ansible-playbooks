'use strict';
// The preStop hook of a tdarr node pod.  It pauses the node, so the node starts no new job.
// A job that is half done or almost done continues to the end.  The hook stops each other job
// and puts its file back in the queue, because the encode starts again from zero on any node.
// usage: node drain-hook.js
const fs = require('fs');

const WAIT_PERCENT = 50;
const WAIT_SECONDS_LEFT = 3600;
const POLL_MS = 30 * 1000;
const LOG_EVERY_MS = 5 * 60 * 1000;
const SERVER_DOWN_MS = 10 * 60 * 1000;
const REQUEUE_POLL_MS = 15 * 1000;
const REQUEUE_TRIES = 8;

// "H:MM:SS" from the module, or a tdarr text such as "0s".  Unknown gives null.
function secondsLeft(eta) {
  const m = /^(\d+):(\d{2}):(\d{2})$/.exec(String(eta || ''));
  return m ? Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]) : null;
}

function decide(worker) {
  const left = secondsLeft(worker.ETA);
  if ((worker.percentage || 0) >= WAIT_PERCENT) return 'wait';
  if (left !== null && left <= WAIT_SECONDS_LEFT) return 'wait';
  return 'stop';
}

// The output of a preStop hook is not in the pod log.  The stdout of PID 1 is.
function log(msg) {
  const line = `[drain-hook] ${new Date().toISOString()} ${msg}\n`;
  try { fs.appendFileSync('/proc/1/fd/1', line); } catch { process.stdout.write(line); }
}

function api(base, doFetch) {
  return async (route, body) => {
    const res = await doFetch(`${base}/api/v2/${route}`, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data: body }),
    });
    if (!res.ok) throw new Error(`${route}: ${res.status}`);
    // update-node answers with the text "OK".
    const text = await res.text();
    try { return JSON.parse(text); } catch { return text; }
  };
}

async function drain({ base, nodeName, doFetch = fetch, sleep = (ms) => new Promise((r) => setTimeout(r, ms)), now = Date.now }) {
  const call = api(base, doFetch);
  const stopped = new Map();
  let paused = false; let lastOk = now(); let lastLog = 0;
  for (;;) {
    let node;
    try {
      const nodes = await call('get-nodes');
      node = Object.values(nodes).find((n) => n.nodeName === nodeName);
      lastOk = now();
    } catch (e) {
      if (now() - lastOk > SERVER_DOWN_MS) return log(`server not available: ${e.message}; exit`);
      await sleep(POLL_MS);
      continue;
    }
    if (!node) return log(`no tdarr node ${nodeName}; exit`);
    if (!paused) {
      await call('update-node', { nodeID: node._id, nodeUpdates: { nodePaused: true } });
      paused = true;
      log(`paused ${nodeName}`);
    }
    const workers = Object.values(node.workers || {});
    for (const w of workers) {
      if (stopped.has(w._id) || decide(w) !== 'stop') continue;
      log(`stop ${w.file} at ${Math.round(w.percentage || 0)}%, ETA ${w.ETA}`);
      stopped.set(w._id, w.file);
      await call('cancel-worker-item', { nodeID: node._id, workerID: w._id, cause: 'user' });
    }
    if (workers.length === 0) break;
    if (now() - lastLog >= LOG_EVERY_MS) {
      lastLog = now();
      for (const w of workers) if (!stopped.has(w._id)) log(`wait for ${w.file} at ${Math.round(w.percentage || 0)}%, ETA ${w.ETA}`);
    }
    await sleep(POLL_MS);
  }
  // The cancel gives the file an error status, maybe after the worker is gone.  Wait for that status, then queue the file.
  for (const file of stopped.values()) {
    let queued = false;
    for (let i = 0; i < REQUEUE_TRIES && !queued; i += 1) {
      const doc = await call('cruddb', { collection: 'FileJSONDB', mode: 'getById', docID: file });
      if (doc && doc.TranscodeDecisionMaker !== 'Queued') {
        await call('cruddb', { collection: 'FileJSONDB', mode: 'update', docID: file, obj: { TranscodeDecisionMaker: 'Queued' } });
        queued = true;
      } else await sleep(REQUEUE_POLL_MS);
    }
    log(queued ? `queued ${file} again` : `${file} is still queued`);
  }
  return log(`${nodeName} has no job; exit`);
}

module.exports = { decide, secondsLeft, drain };
if (require.main === module) {
  drain({ base: `http://${process.env.serverIP}:${process.env.serverPort}`, nodeName: process.env.nodeName })
    .catch((e) => { log(`failed: ${e.stack}`); process.exit(1); });
}
