const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { runInNewContext } = require('node:vm');
const app = readFileSync(require.resolve('../web/app.js'), 'utf8');

function panel() {
  const elements = {}, messages = [];
  const document = {
    body: {},
    querySelector: id => elements[id] ??= { classList: { toggle() {} } },
  };
  const ctx = { document, window: { addEventListener() {}, removeEventListener() {} }, clearTimeout, clearInterval };
  runInNewContext(app + '\nthis.state = S;', ctx);
  ctx.toast = text => messages.push(text);
  return { ctx, messages, activity: document.querySelector('#wikiActivity') };
}

test('the sidebar reports the source and announces completion once, even outside a meeting', async () => {
  const { ctx, activity, messages } = panel();
  const job = { state: 'learning', session_id: 'A', mode: 'learn', title: 'Firmware <A>' };
  ctx.api = async () => ({ wiki_activity: { ...job }, processing: {}, state: null });
  await ctx.pollState();
  assert.match(activity.innerHTML, /Firmware &lt;A&gt;/);
  assert.match(activity.innerHTML, /Questions.*Solutions.*People/);
  job.state = 'done';
  job.counts = { question: 1, case: 2, person: 0 };
  await ctx.pollState();
  assert.match(activity.innerHTML, /Questions 1.*Solutions 2.*People 0/);
  await ctx.pollState();
  assert.equal(messages.length, 1);
  assert.match(messages[0], /Firmware <A>/);
  ctx.syncWikiActivity({ state: 'indexing', mode: 'local', title: 'Local notes' });
  assert.match(activity.innerHTML, /Indexing/);
  assert.doesNotMatch(activity.innerHTML, /AI|Questions/);
});

test('only pending work guards window close, and cancelling leaves the service running', async () => {
  const { ctx } = panel();
  for (const state of ['idle', 'done', 'off', 'unconfigured', 'queued', 'indexing', 'learning', 'writing', 'retry']) {
    ctx.syncWikiActivity({ state, mode: 'learn', title: 'Review' });
    let blocked = false;
    ctx.warnBeforeUnload({ preventDefault() { blocked = true; } });
    assert.equal(blocked, ['queued', 'indexing', 'learning', 'writing', 'retry'].includes(state));
  }
  const calls = [];
  ctx.api = async path => calls.push(path);
  ctx.confirmDialog = async ({ body }) => { assert.match(body, /Review/); return false; };
  await ctx.quitApp();
  assert.deepEqual(calls, []);
});

test('work that starts while confirming quit requires another explicit confirmation', async () => {
  const { ctx } = panel();
  const calls = [], dialogs = [];
  ctx.api = async (path, body) => {
    calls.push([path, !!body.confirm]);
    return { ok: true, confirmation_required: !body.confirm, processing: [],
      wiki_activity: { state: 'writing', mode: 'learn', title: 'New review' } };
  };
  ctx.confirmDialog = async options => { dialogs.push(options); return true; };
  await ctx.quitApp();
  assert.deepEqual(calls, [['/api/quit', false], ['/api/quit', true]]);
  assert.match(dialogs[1].body, /New review/);
  assert.match(ctx.document.body.innerHTML, /has quit/);
});

test('a failed stop never shuts down the service or reports a successful exit', async () => {
  const { ctx, messages } = panel();
  ctx.state.live = { id: 'A', recording: true };
  ctx.confirmDialog = async () => true;
  const calls = [];
  ctx.api = async (path, body) => {
    calls.push([path, body.session_id]);
    throw Error('Recording is still open');
  };
  await ctx.quitApp();
  assert.deepEqual(calls, [['/api/session/stop', 'A']]);
  assert.deepEqual(messages, ['Recording is still open']);
  assert.equal(ctx.document.body.innerHTML, undefined);
});
