'use strict';
// The preStop hook of a tdarr node pod.  It pauses the node, so the node starts no new job.
// A job that is half done or almost done continues to the end.  The hook stops each other job
// and puts its file back in the queue, because the encode starts again from zero on any node.
// tdarr keeps the pause for the next pod with the same node name.  The postStart hook ("resume")
// removes the pause only if a marker shows that the preStop hook set it.
// usage: node drain-hook.js [resume]
const fs = require('fs');
const path = require('path');

const WAIT_PERCENT = 50;
const WAIT_SECONDS_LEFT = 3600;
const POLL_MS = 30 * 1000;
const LOG_EVERY_MS = 5 * 60 * 1000;
const SERVER_DOWN_MS = 10 * 60 * 1000;
const REQUEUE_POLL_MS = 15 * 1000;
const REQUEUE_TRIES = 8;
const REGISTER_MS = 10 * 60 * 1000;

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

// A new pod can register with the same node name before the old pod stops.  The pod IP is unique.
const ownNode = (nodes, podIP) => Object.values(nodes).find((n) => String(n.remoteAddress).replace(/^::ffff:/, '') === podIP);

const sleeper = (ms) => new Promise((r) => setTimeout(r, ms));

async function drain({ base, nodeName, podIP, markerDir, doFetch = fetch, sleep = sleeper, now = Date.now }) {
  const call = api(base, doFetch);
  const stopped = new Map();
  let checked = false; let lastOk = now(); let lastLog = 0;
  for (;;) {
    let node;
    try {
      node = ownNode(await call('get-nodes'), podIP);
      lastOk = now();
    } catch (e) {
      if (now() - lastOk > SERVER_DOWN_MS) return log(`server not available: ${e.message}; exit`);
      await sleep(POLL_MS);
      continue;
    }
    if (!node) return log(`no tdarr node at ${podIP}; exit`);
    if (!checked) {
      checked = true;
      // A pause from another source stays.  Only a pause from this hook gets a marker.
      if (node.nodePaused) log(`${nodeName} is paused already`);
      else {
        try {
          fs.mkdirSync(markerDir, { recursive: true });
          fs.writeFileSync(path.join(markerDir, nodeName), `${new Date(now()).toISOString()}\n`);
        } catch (e) { log(`no marker, so the next pod stays paused: ${e.message}`); }
        await call('update-node', { nodeID: node._id, nodeUpdates: { nodePaused: true } });
        log(`paused ${nodeName}`);
      }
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

// The postStart hook.  A failure here stops the container, so it logs each error and exits with 0.
async function resume({ base, nodeName, podIP, markerDir, doFetch = fetch, sleep = sleeper, now = Date.now }) {
  const marker = path.join(markerDir, nodeName);
  if (!fs.existsSync(marker)) return log(`no pause from the drain hook for ${nodeName}`);
  const call = api(base, doFetch);
  const start = now();
  for (;;) {
    let node = null;
    try { node = ownNode(await call('get-nodes'), podIP); } catch (e) { log(`get-nodes: ${e.message}`); }
    if (node) {
      await call('update-node', { nodeID: node._id, nodeUpdates: { nodePaused: false } });
      fs.rmSync(marker, { force: true });
      return log(`removed the drain pause from ${nodeName}`);
    }
    if (now() - start > REGISTER_MS) return log(`no tdarr node at ${podIP}; ${nodeName} stays paused`);
    await sleep(POLL_MS);
  }
}

module.exports = { decide, secondsLeft, drain, resume };
if (require.main === module) {
  const opts = {
    base: `http://${process.env.serverIP}:${process.env.serverPort}`,
    nodeName: process.env.nodeName,
    podIP: process.env.POD_IP,
    markerDir: '/temp/drain-hook',
  };
  if (process.argv[2] === 'resume') resume(opts).catch((e) => log(`resume failed: ${e.stack}`));
  else drain(opts).catch((e) => { log(`failed: ${e.stack}`); process.exit(1); });
}
