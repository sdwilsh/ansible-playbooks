'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { decide, drain, resume } = require('./drain-hook.js');

test('decide: wait for a job half done or with an hour or less left; stop each other job', () => {
  assert.equal(decide({ percentage: 50, ETA: '30:00:00' }), 'wait');
  assert.equal(decide({ percentage: 10, ETA: '1:00:00' }), 'wait');
  assert.equal(decide({ percentage: 49.9, ETA: '1:00:01' }), 'stop');
  assert.equal(decide({ percentage: 0 }), 'stop');
});

// A tdarr server with the node of this pod (N1 at 10.0.0.1, "::ffff:" form as from a socket).
// Each poll runs the script of the test, then answers.
function fakeServer(nodeName, script, others = {}) {
  const calls = [];
  const files = {};
  let polls = 0;
  const node = { _id: 'N1', nodeName, remoteAddress: '::ffff:10.0.0.1', nodePaused: false, workers: {} };
  // Other nodes come first, so a match by name finds the wrong node.
  const nodes = { ...others, N1: node };
  const doFetch = async (url, opts) => {
    const route = url.split('/api/v2/')[1];
    const data = opts.body ? JSON.parse(opts.body).data : undefined;
    calls.push({ route, data });
    let out = route === 'update-node' || route === 'cancel-worker-item' ? 'OK' : null;
    if (route === 'get-nodes') { script(polls++, node, files, nodes); out = nodes; }
    if (route === 'update-node') Object.assign(nodes[data.nodeID], data.nodeUpdates);
    if (route === 'cancel-worker-item') node.workers[data.workerID].cancelled = true;
    if (route === 'cruddb' && data.mode === 'update') files[data.docID] = data.obj.TranscodeDecisionMaker;
    if (route === 'cruddb' && data.mode === 'getById') out = { TranscodeDecisionMaker: files[data.docID] };
    return { ok: true, status: 200, text: async () => (out === null ? '' : typeof out === 'string' ? out : JSON.stringify(out)) };
  };
  return { calls, files, node, nodes, doFetch };
}

const markers = () => fs.mkdtempSync(path.join(os.tmpdir(), 'drain-hook-'));
const opts = (server, extra) => ({ base: 'http://s', nodeName: 'w1', podIP: '10.0.0.1', markerDir: markers(), doFetch: server.doFetch, sleep: async () => {}, ...extra });
const run = (server, extra) => drain(opts(server, extra));
const updates = (server) => server.calls.filter((c) => c.route === 'update-node').map((c) => [c.data.nodeID, c.data.nodeUpdates.nodePaused]);

test('drain: pause the node, wait for a long job past half, stop and queue again a job that just started', async () => {
  const server = fakeServer('w1', (poll, node, files) => {
    if (poll === 0) {
      node.workers = {
        a: { _id: 'a', file: '/m/long.mkv', percentage: 60, ETA: '20:00:00' },
        b: { _id: 'b', file: '/m/new.mkv', percentage: 5, ETA: '40:00:00' },
      };
    }
    // The server marks the cancelled file as failed after the worker is gone.
    if (poll === 1) { delete node.workers.b; files['/m/new.mkv'] = 'Transcode error'; }
    if (poll === 3) delete node.workers.a;
  });
  await run(server);
  assert.equal(server.node.nodePaused, true);
  assert.equal(server.node.workers.a, undefined);
  const cancels = server.calls.filter((c) => c.route === 'cancel-worker-item').map((c) => c.data.workerID);
  assert.deepEqual(cancels, ['b']);
  assert.equal(server.files['/m/new.mkv'], 'Queued');
  assert.equal(server.files['/m/long.mkv'], undefined);
});

test('drain: the hook waits for the late error status of a stopped file, then queues the file', async () => {
  // tdarr keeps a file at Queued while a worker runs it.  The error status comes 40 s after the worker is gone.
  let t = 0; let gone = null;
  const server = fakeServer('w1', (poll, node, files) => {
    if (poll === 0) { node.workers = { b: { _id: 'b', file: '/m/new.mkv', percentage: 1, ETA: '9:00:00' } }; files['/m/new.mkv'] = 'Queued'; }
    if (poll === 1) { node.workers = {}; gone = t; }
  });
  const doFetch = async (url, opts) => {
    if (gone !== null && t >= gone + 40000 && server.files['/m/new.mkv'] === 'Queued' && !server.marked) {
      server.files['/m/new.mkv'] = 'Transcode error'; server.marked = true;
    }
    return server.doFetch(url, opts);
  };
  await run(server, { doFetch, sleep: async (ms) => { t += ms; }, now: () => t });
  assert.equal(server.marked, true);
  assert.equal(server.files['/m/new.mkv'], 'Queued');
});

test('drain: an idle node exits at once; a node at another pod IP exits without a pause', async () => {
  const idle = fakeServer('w1', () => {});
  await run(idle);
  assert.equal(idle.node.nodePaused, true);
  const other = fakeServer('w1', () => {});
  await run(other, { podIP: '10.0.0.9' });
  assert.deepEqual(updates(other), []);
});

test('drain: a new pod with the same node name keeps its job; the hook acts on the node at its own pod IP', async () => {
  const twin = { _id: 'N2', nodeName: 'w1', remoteAddress: '10.0.0.2', nodePaused: false, workers: { t: { _id: 't', file: '/m/twin.mkv', percentage: 1, ETA: '9:00:00' } } };
  const server = fakeServer('w1', () => {}, { N2: twin });
  await run(server);
  assert.deepEqual(updates(server), [['N1', true]]);
  assert.equal(server.calls.some((c) => c.route === 'cancel-worker-item'), false);
});

test('drain and resume: the next pod removes only a pause from the drain hook', async () => {
  const dir = markers();
  const old = fakeServer('w1', () => {});
  await run(old, { markerDir: dir });
  assert.ok(fs.existsSync(path.join(dir, 'w1')));
  // tdarr gives the pause of the old node to the new node with the same name.
  const next = fakeServer('w1', () => {});
  next.node.nodePaused = true;
  await resume(opts(next, { markerDir: dir }));
  assert.equal(next.node.nodePaused, false);
  assert.equal(fs.existsSync(path.join(dir, 'w1')), false);
});

test('drain and resume: a pause from another source stays after a restart', async () => {
  const dir = markers();
  const old = fakeServer('w1', () => {});
  old.node.nodePaused = true;
  await run(old, { markerDir: dir });
  assert.equal(fs.existsSync(path.join(dir, 'w1')), false);
  const next = fakeServer('w1', () => {});
  next.node.nodePaused = true;
  await resume(opts(next, { markerDir: dir }));
  assert.equal(next.node.nodePaused, true);
  assert.deepEqual(updates(next), []);
});

test('resume: wait for the node to register; give up after 10 minutes and keep the marker', async () => {
  const dir = markers();
  fs.writeFileSync(path.join(dir, 'w1'), 'x');
  const late = fakeServer('w1', (poll, node, files, nodes) => { if (poll < 3) delete nodes.N1; else nodes.N1 = node; });
  late.node.nodePaused = true;
  await resume(opts(late, { markerDir: dir }));
  assert.equal(late.node.nodePaused, false);
  fs.writeFileSync(path.join(dir, 'w1'), 'x');
  let t = 0;
  const never = fakeServer('w1', (poll, node, files, nodes) => { delete nodes.N1; });
  await resume(opts(never, { markerDir: dir, sleep: async (ms) => { t += ms; }, now: () => t }));
  assert.ok(t > 10 * 60 * 1000 && t < 12 * 60 * 1000);
  assert.ok(fs.existsSync(path.join(dir, 'w1')));
});

test('drain: the hook exits when the server is not available for 10 minutes', async () => {
  let t = 0;
  const doFetch = async () => { throw new Error('ECONNREFUSED'); };
  await drain({ base: 'http://s', nodeName: 'w1', podIP: '10.0.0.1', markerDir: markers(), doFetch, sleep: async (ms) => { t += ms; }, now: () => t });
  assert.ok(t > 10 * 60 * 1000 && t < 12 * 60 * 1000);
});
