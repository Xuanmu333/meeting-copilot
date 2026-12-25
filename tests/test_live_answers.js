// Run with node --test tests/test_live_answers.js. No microphone, model or browser required.
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { runInNewContext } = require('node:vm');
const app = readFileSync(require.resolve('../web/app.js'), 'utf8');

function panel() {
  const turns = [], button = { classList: { add() {}, toggle() {} } };
  const project = {};
  const box = {
    scrollTop: 0, clientHeight: 100, get scrollHeight() { return turns.length * 100; },
    classList: Object.assign(new Set(), { remove(...names) { names.forEach(n => this.delete(n)); } }),
    replaceChildren(status) { turns.length = 0; this.status = status; },
    set innerHTML(html) { this.replaceChildren(); this.message = html; },
    set textContent(text) { this.replaceChildren(); this.message = text; },
  };
  const document = {
    querySelector: s => s === '#liveReferences' ? box : s === '#referenceProject' ? project : button,
    createElement: () => ({
      before(node) { node.offsetTop = box.scrollHeight + 14; turns.push(node); },
      remove() { turns.splice(turns.indexOf(this), 1); },
    }),
  };
  let now = 0;
  const ctx = { window: { addEventListener() {} }, document, Date: class extends Date { static now() { return now; } } };
  runInNewContext(app + '\nthis.session = S;', ctx);
  const review = { auto: true, knowledge_mode: 'learn', knowledge_scope: 'scope', knowledge_revision: 1 };
  const live = ctx.session.live = { id: 'A', recording: true, review, utterance_total: 1 };
  const render = (reply, manual = true, lock) => {
    ctx.api = typeof reply === 'function' ? reply : async () => ({ scope: 'scope', count: 1, ...reply });
    return ctx.renderReferences(live, manual, lock);
  };
  return { box, turns, live, review, project, render, session: ctx.session, advance(ms) { now += ms; } };
}

function hit(id, depends = { [id]: 'v1' }) {
  return { text: `Answer <${id}>`, sources: [{ id, title: id, start: 42 }], depends };
}

test('identical questions retain independent answers and source checks for each project', async () => {
  const { render, turns, review, project } = panel();
  const question = 'What is the release date?';
  await render({ question, project: 'Alpha', hits: [hit('Monday')] });
  await render({ question, project: 'Beta', hits: [hit('Friday')] });
  assert.equal(turns.length, 2);
  assert.match(turns[0].innerHTML, /Alpha.*Monday/s);
  assert.match(turns[1].innerHTML, /Beta.*Friday/s);
  assert.match(project.placeholder, /Auto.*Beta/);
  review.knowledge_revision++;
  review.auto = false;
  await render(async () => ({ meetings: [{ id: 'Monday', included: true, stamp: 'v1' }] }), false);
  assert.equal(turns.length, 1);
  assert.match(turns[0].innerHTML, /Alpha.*Monday/s);
});

test('project changes discard late lookups and the lock is local to the current meeting', async () => {
  const { render, turns, live, project, review } = panel();
  const requests = [];
  const lookup = async (_, body) => {
    requests.push(body.project);
    return { question: 'Delivery?', project: body.project, hits: [hit('shipment')], scope: 'scope' };
  };
  let resolve;
  const pending = render(() => new Promise(done => { resolve = done; }));
  await render(lookup, true, 'Project B');
  resolve({ question: 'Delivery?', project: 'Project A', hits: [hit('late')], scope: 'scope' });
  await pending;
  assert.equal(project.value, 'Project B');
  assert.equal(project.readOnly, true);
  assert.equal(turns.length, 1);
  assert.doesNotMatch(turns[0].innerHTML, /late/);
  review.knowledge_mode = 'unavailable';
  await render(lookup, false);
  review.knowledge_mode = 'learn';
  await render(lookup, false);
  assert.equal(project.value, 'Project B');
  await render(lookup, true, '');
  assert.equal(project.readOnly, false);
  await render(lookup, true, 'Project C');
  live.id = 'B';
  await render(lookup);
  assert.equal(project.value, '');
  assert.deepEqual(requests, ['Project B', 'Project B', '', 'Project C', '']);
});

test('unconfirmed evidence is withheld, conflicts show a warning with sources', async () => {
  const { render, turns, box } = panel();
  for (const status of ['unverified', 'ambiguous', 'insufficient']) {
    await render({ status, question: 'Pass?', hits: [hit('wrong')] });
    assert.doesNotMatch(turns[0].innerHTML, /wrong/);
  }
  await render({ status: 'ambiguous', question: '', hits: [] });
  assert.match(box.status.textContent, /project/i);
  await render({ status: 'conflict', question: 'Pass?', hits: [hit('yes'), hit('no')] });
  assert.match(turns[0].innerHTML, /conflict.*yes.*no/is);
  assert.doesNotMatch(turns[0].innerHTML, /A · /);
});

test('a mismatched project or superseded AI question never appears as the current answer', async () => {
  const { render, turns, live, box } = panel();
  await render({ project: 'Alpha', question: 'Pass?', hits: [hit('wrong')] }, true, 'Beta');
  assert.equal(turns.length, 0);
  assert.match(box.status.textContent, /verify/);
  let resolve;
  const pending = render(() => new Promise(done => { resolve = done; }), true, '');
  live.insights = { knowledge_question: 'Gamma delivery?', question_count: 2 };
  resolve({ project: 'Beta', scope: 'scope', question: 'Pass?', hits: [hit('stale')] });
  await pending;
  assert.equal(turns.length, 0);
  await render({ project: 'Gamma', question: 'Delivery?', hits: [{ ...hit('quote'), kind: 'case' }] }, false);
  assert.match(turns[0].innerHTML, /Gamma.*Cited excerpt.*quote/s);
});

test('automatic lookup waits for AI, throttles raw turns, and reacts to a fresh summary', async () => {
  const { render, review, live, advance } = panel();
  let requests = 0;
  const lookup = async () => ({ count: ++requests, scope: 'scope', question: '', hits: [] });
  review.configured = live.insights_running = true;
  await render(lookup, false);
  assert.equal(requests, 0);
  live.insights_running = false;
  await render(lookup, false);
  live.utterance_total++;
  advance(14000);
  await render(lookup, false);
  assert.equal(requests, 1);
  advance(1000);
  await render(lookup, false);
  live.insights = { knowledge_question: 'A new topic?', question_count: 2 };
  await render(lookup, false);
  assert.equal(requests, 3);
});

test('new questions append without disturbing older turns, refresh updates only the matching question', async () => {
  const { render, turns, box, session } = panel();
  await render({ question: 'Budget?', hits: [hit('old')] });
  const first = turns[0];
  session.view = 'notes';
  await render({ question: 'Timeline?', hits: [hit('plan')] });
  session.view = 'live';
  assert.equal(turns[0], first);
  assert.match(first.innerHTML, /Answer &lt;old&gt;.*data-id="old" data-start="42"/s);
  assert.equal(box.scrollTop, 100);
  box.scrollTop = 12;
  await render({ question: 'Owner?', hits: [] });
  assert.equal(box.scrollTop, 12);
  assert.match(turns[2].innerHTML, /No close match/);
  await render({ question: ' budget？ ', hits: [hit('new')] });
  assert.equal(turns.length, 3);
  assert.match(first.innerHTML, /data-id="new"/);
  assert.match(turns[1].innerHTML, /data-id="plan"/);
  assert.equal(box.scrollTop, 12);
});

test('empty topics, transient errors and duplicate polls leave previous answers intact', async () => {
  const { render, turns, box } = panel();
  await render({ question: 'Budget?', hits: [hit('cost')] }, false);
  let calls = 0;
  await render(async () => { calls++; }, false);
  assert.equal(calls, 0);
  await render({ question: '', hits: [] });
  assert.match(box.status.textContent, /Waiting/);
  await render(async () => { throw Error(); });
  assert.match(box.status.textContent, /unavailable/);
  assert.equal(turns.length, 1);
  assert.match(turns[0].innerHTML, /data-id="cost"/);
});

test('index revisions retain valid evidence and revoke changed, missing or excluded dependencies', async () => {
  const { render, turns, review } = panel();
  await render({ question: 'Cost?', hits: [hit('keep'), hit('derived', { derived: 'v1', hidden: 'v1' })] });
  await render({ question: 'Plan?', hits: [hit('removed'), hit('excluded')] });
  review.auto = false;
  review.knowledge_revision++;
  const calls = [];
  const sources = async path => {
    calls.push(path);
    return { meetings: ['keep', 'derived', 'hidden', 'excluded'].map(id =>
      ({ id, included: id !== 'excluded', stamp: id === 'hidden' ? 'v2' : 'v1' })) };
  };
  await render(sources, false);
  await render(sources, false);
  assert.deepEqual(calls, ['/api/wiki/sources']);
  assert.equal(turns.length, 1);
  assert.match(turns[0].innerHTML, /data-id="keep"/);
  assert.doesNotMatch(turns[0].innerHTML, /derived/);
});

test('late results cannot cross meetings, scopes or disabled knowledge', async () => {
  const { render, turns, review, live, box } = panel();
  await render({ question: 'Old?', hits: [hit('A')] });
  let resolve;
  const pending = render(() => new Promise(done => { resolve = done; }));
  live.id = 'B';
  await render({ question: 'New?', hits: [hit('B')] });
  resolve({ question: 'Late?', scope: 'scope', hits: [hit('A')] });
  await pending;
  assert.equal(turns.length, 1);
  assert.match(turns[0].innerHTML, /data-id="B"/);
  review.knowledge_scope = 'different';
  await render({ question: 'Expired?', hits: [hit('B')] });
  assert.equal(turns.length, 0);
  await render({ question: 'Current?', scope: 'different', hits: [hit('C')] });
  review.knowledge_mode = 'off';
  await render();
  assert.equal(turns.length, 0);
  assert.match(box.message, /Enable local index/);
});

test('a failed index check hides unverified answers until a successful retry', async () => {
  const { render, review, box, turns } = panel();
  await render({ question: 'Cost?', hits: [hit('keep')] });
  review.knowledge_revision++;
  await render(async () => { throw Error(); }, false);
  assert.ok(box.classList.has('sources-unavailable'));
  assert.match(box.status.textContent, /Refresh/);
  await render(async path => path === '/api/wiki/sources'
    ? { meetings: [{ id: 'keep', included: true, stamp: 'v1' }] }
    : { scope: 'scope', question: 'Next?', hits: [] });
  assert.equal(box.classList.size, 0);
  assert.equal(turns.length, 2);
  assert.match(turns[0].innerHTML, /data-id="keep"/);
});
