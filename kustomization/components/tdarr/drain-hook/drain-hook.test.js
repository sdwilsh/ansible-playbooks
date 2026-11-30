'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { decide, drain } = require('./drain-hook.js');

test('decide: wait for a job half done or with an hour or less left; stop each other job', () => {
  assert.equal(decide({ percentage: 50, ETA: '30:00:00' }), 'wait');
  assert.equal(decide({ percentage: 10, ETA: '1:00:00' }), 'wait');
  assert.equal(decide({ percentage: 49.9, ETA: '1:00:01' }), 'stop');
  assert.equal(decide({ percentage: 0 }), 'stop');
});

// A tdarr server with one node.  Each poll runs the script of the test, then answers.
function fakeServer(nodeName, script) {
  const calls = [];
  const files = {};
  let polls = 0;
  const node = { _id: 'N1', nodeName, nodePaused: false, workers: {} };
  const doFetch = async (url, opts) => {
    const route = url.split('/api/v2/')[1];
    const data = opts.body ? JSON.parse(opts.body).data : undefined;
    calls.push({ route, data });
    let out = route === 'update-node' || route === 'cancel-worker-item' ? 'OK' : null;
    if (route === 'get-nodes') { script(polls++, node, files); out = { N1: node }; }
    if (route === 'update-node') Object.assign(node, data.nodeUpdates);
    if (route === 'cancel-worker-item') node.workers[data.workerID].cancelled = true;
    if (route === 'cruddb' && data.mode === 'update') files[data.docID] = data.obj.TranscodeDecisionMaker;
    if (route === 'cruddb' && data.mode === 'getById') out = { TranscodeDecisionMaker: files[data.docID] };
    return { ok: true, status: 200, text: async () => (out === null ? '' : typeof out === 'string' ? out : JSON.stringify(out)) };
  };
  return { calls, files, node, doFetch };
}

const run = (server, extra) => drain({ base: 'http://s', nodeName: 'w1', doFetch: server.doFetch, sleep: async () => {}, ...extra });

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
  await drain({ base: 'http://s', nodeName: 'w1', doFetch, sleep: async (ms) => { t += ms; }, now: () => t });
  assert.equal(server.marked, true);
  assert.equal(server.files['/m/new.mkv'], 'Queued');
});

test('drain: an idle node exits at once; an unknown node exits without a pause', async () => {
  const idle = fakeServer('w1', () => {});
  await run(idle);
  assert.equal(idle.node.nodePaused, true);
  const other = fakeServer('w2', () => {});
  await run(other);
  assert.equal(other.calls.some((c) => c.route === 'update-node'), false);
});

test('drain: the hook exits when the server is not available for 10 minutes', async () => {
  let t = 0;
  const doFetch = async () => { throw new Error('ECONNREFUSED'); };
  await drain({ base: 'http://s', nodeName: 'w1', doFetch, sleep: async (ms) => { t += ms; }, now: () => t });
  assert.ok(t > 10 * 60 * 1000 && t < 12 * 60 * 1000);
});
