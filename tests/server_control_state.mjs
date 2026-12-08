// The tab's server states (web/src/server-control.js) from faked inputs: node tests/server_control_state.mjs
// Prints one line per case and exits 1 on the first failure. tests/test_launcher.py runs it.
import assert from 'node:assert/strict'
import { serverState, cardFor, START_WAIT_MS, INSTALL_WAIT_MS } from '../web/src/server-control.js'

const NOW = 1_800_000_000_000
const up = { ok: true, server: { busy: false, model: 'TRELLIS.2-4B' } }
const gone = { ok: false, reason: 'stopped', server: { alive_at: NOW / 1000 - 30 } }
const stoppedByTab = { ok: false, reason: 'stopped', server: { state: 'stopped', stopped_at: NOW / 1000 - 2 } }
const svc = (state, extra = {}) => ({ ok: true, state, port: 8931, ...extra })
const cases = []
const test = (name, fn) => cases.push([name, fn])

test('running: no card, short pill, Stop shows', () => {
  const v = serverState({ health: up, now: NOW })
  assert.equal(v.state, 'running')
  assert.equal(v.pill, 'Running')
  assert.equal(v.canStop, true)
  assert.equal(cardFor(v).title, '')
})
test('files couldn\'t be fetched: the reason, Retry, nothing in red (0.5.7)', () => {
  const v = serverState({ service: svc('not-installed', { message: 'E.Mesh is not installed on this PC yet.' }), now: NOW })
  const c = cardFor(v, { canInstall: true, fetchProblem: 'This PC can’t reach GitHub right now.' })
  assert.equal(c.title, 'E.Mesh’s files couldn’t be fetched')
  assert.equal(c.text, 'This PC can’t reach GitHub right now.')
  assert.equal(c.button, 'Retry')
  assert.equal(c.action, 'install')
  assert.equal(c.hint, undefined)
  // Once E.Mesh is installing (or installed), the old reason no longer counts.
  assert.equal(cardFor(serverState({ service: svc('installing', { install: { step: 0, steps: 7, pct: 1, text: 'Getting E.Mesh’s files' } }), now: NOW }), { fetchProblem: 'x' }).title, 'Installing E.Mesh')
  assert.equal(cardFor(serverState({ service: svc('stopped'), now: NOW }), { canStart: true, fetchProblem: 'x' }).button, 'Start E.Mesh')
})
test('getting E.Mesh\'s files (step 0): no "Step 0 of 7"', () => {
  const c = cardFor(serverState({ service: svc('installing', { install: { step: 0, steps: 7, pct: 1, text: 'Getting E.Mesh’s files' } }), now: NOW }))
  assert.equal(c.text, 'Getting E.Mesh’s files')
})
test('running and making a model: still short', () => {
  assert.equal(serverState({ health: { ok: true, server: { busy: true } }, now: NOW }).pill, 'Running · working')
})
test('stopped with the launcher: big Start, no Stop, no note on a first visit', () => {
  const v = serverState({ health: { ok: false, reason: 'not-started' }, service: svc('stopped', { last: null }), now: NOW })
  assert.equal(v.state, 'stopped')
  assert.equal(v.canStop, false)
  assert.equal(v.note, '')
  const c = cardFor(v, { canStart: true })
  assert.equal(c.button, 'Start E.Mesh')
  assert.equal(c.disabled, false)
})
test('stopped without the launcher: Start is shown but off, with the way to start by hand', () => {
  const c = cardFor(serverState({ health: gone, now: NOW }), { canStart: false })
  assert.equal(c.button, 'Start E.Mesh')
  assert.equal(c.disabled, true)
  assert.match(c.hint, /emesh\.cmd/)
})
test('after the tab\'s Stop: "E.Mesh stopped."', () => {
  assert.equal(serverState({ health: stoppedByTab, now: NOW }).note, 'E.Mesh stopped.')
  assert.equal(serverState({ health: gone, service: svc('stopped', { last: 'stopped' }), now: NOW }).note, 'E.Mesh stopped.')
})
test('a crash: "stopped unexpectedly", from the launcher or a lost heartbeat', () => {
  assert.equal(serverState({ health: gone, service: svc('stopped', { last: 'crashed' }), now: NOW }).note, 'E.Mesh stopped unexpectedly.')
  assert.equal(serverState({ health: gone, wasOnline: true, now: NOW }).note, 'E.Mesh stopped unexpectedly.')
  assert.equal(serverState({ health: gone, now: NOW }).note, '', 'no note for a server that was off before the visit')
})
test('Start pressed: starting at once, then running once the health check passes', () => {
  const v = serverState({ health: gone, service: svc('stopped'), starting: NOW - 500, now: NOW })
  assert.equal(v.state, 'starting')
  assert.equal(v.pill, 'Starting…')
  assert.equal(v.canStop, true)
  assert.equal(cardFor(v).spin, true)
  assert.equal(serverState({ health: gone, service: svc('starting'), now: NOW }).state, 'starting')
  assert.equal(serverState({ health: up, service: svc('running'), starting: NOW - 9000, now: NOW }).state, 'running')
})
test('a start that never answers turns into an error', () => {
  const v = serverState({ health: gone, starting: NOW - START_WAIT_MS - 1, now: NOW })
  assert.equal(v.state, 'error')
  assert.equal(v.pill, 'Error')
})
test('Stop pressed: stopping, and the launcher\'s "stopped" beats a heartbeat a few seconds old', () => {
  assert.equal(serverState({ health: up, stopping: NOW - 300, now: NOW }).state, 'stopping')
  const v = serverState({ health: up, service: svc('stopped', { last: 'stopped' }), stopping: NOW - 2000, now: NOW })
  assert.equal(v.state, 'stopped')
  assert.equal(v.note, 'E.Mesh stopped.')
})
test('a stale "stopped" answer does not hide a server that is running', () => {
  assert.equal(serverState({ health: up, service: svc('stopped'), now: NOW }).state, 'running')
})
test('installing: the bar, the step and the percent in the pill', () => {
  const v = serverState({ service: svc('installing', { install: { step: 4, steps: 7, pct: 12, text: 'Installing the Python packages' } }), now: NOW })
  assert.equal(v.state, 'installing')
  assert.equal(v.pill, 'Installing 12%')
  assert.equal(v.canStop, true, 'Stop ends an install too (ctl stop)')
  const c = cardFor(v)
  assert.equal(c.bar, 12)
  assert.match(c.text, /^Step 4 of 7: Installing the Python packages$/)
})
test('Evani.App\'s installer still getting ready: installing is held while status says not-installed', () => {
  const held = serverState({ service: svc('not-installed'), installing: NOW - 5000, now: NOW })
  assert.equal(held.state, 'installing')
  assert.equal(held.pill, 'Installing 0%')
  assert.equal(cardFor(held).text, 'Getting the installer ready')
  assert.equal(held.canStop, true)
  assert.equal(serverState({ service: svc('installing', { install: { step: 2, steps: 7, pct: 8, text: 'Getting Python 3.11' } }), installing: NOW - 5000, now: NOW }).install.pct, 8, 'E.Mesh\'s own install takes over')
  assert.equal(serverState({ service: svc('install-failed'), installing: NOW - 5000, now: NOW }).state, 'install-failed', 'a failure shows at once')
  assert.equal(serverState({ service: svc('not-installed'), installing: NOW - INSTALL_WAIT_MS - 1, now: NOW }).state, 'not-installed', 'not for ever')
})
test('each verb is offered only where Evani.App has it', () => {
  const v = serverState({ service: svc('not-installed'), now: NOW })
  assert.equal(cardFor(v, { canStart: true, canInstall: false }).button, '')
  assert.match(cardFor(v, { canStart: true, canInstall: false }).hint, /next Evani\.App update/)
  assert.equal(cardFor(v, { canStart: true, canInstall: true }).button, 'Install E.Mesh')
  assert.equal(cardFor(v, { canStart: true }).button, 'Install E.Mesh')
})
test('a status Evani.App can\'t answer (its folder isn\'t set) is said in its own words', () => {
  const v = serverState({ health: { ok: false, reason: 'not-started' }, service: null, serviceError: 'Evani.App can’t tell where E.Mesh’s folder is.', now: NOW })
  assert.equal(v.state, 'stopped')
  assert.equal(v.note, 'Evani.App can’t tell where E.Mesh’s folder is.')
  assert.equal(serverState({ health: gone, service: null, now: NOW }).note, '', 'no words, no note')
})
test('not installed: Install E.Mesh with the download size', () => {
  const v = serverState({ service: svc('not-installed'), now: NOW })
  assert.equal(v.pill, 'Not installed')
  const c = cardFor(v, { canStart: true, downloadWords: 'about 30 GB to download' })
  assert.equal(c.button, 'Install E.Mesh')
  assert.equal(c.action, 'install')
  assert.match(c.small, /30 GB/)
})
const GETS = 'Install first gets E.Mesh’s files from its GitHub page (about 40 MB), then installs it.'
const ADOPT = 'E.Mesh is already on this PC, in your project folder EVANI.Mesh. Click Install again to use that folder.'
test('not installed: the status words show under the Install button (0.5.9), the label stays Install', () => {
  for (const words of [GETS, ADOPT]) {
    const v = serverState({ service: svc('not-installed', { message: words }), now: NOW })
    assert.equal(v.state, 'not-installed')
    const c = cardFor(v, { canStart: true, canInstall: true, downloadWords: 'about 30 GB to download' })
    assert.equal(c.status, words)
    assert.equal(c.button, 'Install E.Mesh')
    assert.equal(c.action, 'install')
    assert.equal(c.disabled, undefined)
    assert.match(c.small, /30 GB/, 'the size words stay')
    assert.equal(c.text.includes(words), false, 'the words are the status, not the card text')
  }
  assert.equal(cardFor(serverState({ service: svc('not-installed'), now: NOW }), { canInstall: true }).status, '', 'no message, no status')
  assert.equal(cardFor(serverState({ service: svc('not-installed', { message: ADOPT }), now: NOW }), { canInstall: false }).button, '', 'no Install, no button')
})
test('the status words belong to not-installed only', () => {
  assert.equal(cardFor(serverState({ service: svc('installing', { message: ADOPT, install: { step: 1, steps: 7, pct: 3, text: 'Getting Python' } }), now: NOW }), { canInstall: true }).status, undefined)
  assert.equal(cardFor(serverState({ service: svc('not-installed', { message: ADOPT }), installing: NOW - 1000, now: NOW }), { canInstall: true }).status, undefined, 'the held installing card has none')
  assert.equal(cardFor(serverState({ service: svc('stopped', { message: 'E.Mesh is not running.' }), now: NOW }), { canStart: true }).status, undefined)
})
test('a fetch refusal\'s card keeps its own words and Retry whatever the status says (0.5.9)', () => {
  const v = serverState({ service: svc('not-installed', { message: GETS }), now: NOW })
  const c = cardFor(v, { canInstall: true, fetchProblem: 'This PC can’t reach GitHub right now.' })
  assert.equal(c.text, 'This PC can’t reach GitHub right now.')
  assert.equal(c.button, 'Retry')
  assert.equal(c.status, undefined)
  const none = cardFor(v, { canInstall: true, fetchProblem: '' })
  assert.equal(none.status, GETS, 'cleared words give the Install card back')
})
test('a failed install offers Try again; a PC that can\'t run it offers nothing', () => {
  const f = cardFor(serverState({ service: svc('install-failed', { message: 'No internet.' }), now: NOW }), { canStart: true })
  assert.equal(f.button, 'Try again')
  assert.equal(f.text, 'No internet.')
  assert.equal(cardFor(serverState({ service: svc('cant-run'), now: NOW }), { canStart: true }).button, undefined)
})
test('every pill is short', () => {
  for (const s of ['stopped', 'starting', 'running', 'installing', 'error', 'not-installed', 'install-failed', 'cant-run']) {
    const v = serverState({ service: svc(s), health: s === 'running' ? up : gone, now: NOW })
    assert.ok(v.pill.length <= 18, `${s}: ${v.pill}`)
  }
})

let failed = 0
for (const [name, fn] of cases) {
  try {
    fn()
    console.log('ok -', name)
  } catch (e) {
    failed++
    console.log('FAIL -', name, '\n  ', e.message)
  }
}
process.exit(failed ? 1 : 0)
