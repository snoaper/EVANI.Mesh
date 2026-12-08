// The E.Mesh server's state as the tab shows it: the short pill at the top right, the Stop button beside it and
// the big centred card over the work area (Install, Start, the install's progress, a stopped or crashed note).
//
// Inputs, all optional:
//   health    T.health(): { ok, reason, server } from status.json (the server's own heartbeat, ~every 3 s)
//   service   Evani.App's launcher answer (evani.service.status(), see backend/emesh/launcher.py), or null when
//             this Evani.App can't start E.Mesh from the tab yet
//   starting  ms when the owner pressed Start (cleared once running), stopping: ms when he pressed Stop
//   wasOnline the server answered earlier in this visit (so a lost heartbeat means it stopped)
//   installing ms when Install was pressed and Evani.App answered that the installer is still getting ready (before
//             E.Mesh's own install shows in status, a status of "not-installed" is held as installing)
//   serviceError  why evani.service.status() could not answer (Evani.App's own words, e.g. E.Mesh's folder isn't set)
// Out: { state, pill, note, card, canStop, install }
//   state: installing | not-installed | install-failed | cant-run | starting | running | stopping | stopped | error

export const START_WAIT_MS = 5 * 60 * 1000 // a start that hasn't answered in this time counts as failed
export const STOP_WAIT_MS = 20 * 1000
export const INSTALL_WAIT_MS = 10 * 60 * 1000 // Evani.App's installer may need this long to get Python before E.Mesh's own install shows

export const PILL = {
  installing: 'Installing',
  'not-installed': 'Not installed',
  'install-failed': 'Error',
  'cant-run': 'Error',
  starting: 'Starting…',
  running: 'Running',
  stopping: 'Stopping…',
  stopped: 'Stopped',
  error: 'Error',
}

export function serverState({ health = null, service = null, starting = 0, stopping = 0, wasOnline = false, installing = 0, serviceError = '', now = Date.now() } = {}) {
  const svc = service && typeof service === 'object' ? service : null
  // After Stop, the launcher's "stopped" (it looked at the port itself) beats a heartbeat a few seconds old
  // (status.json is written every 3 s and only counts as gone after 9).
  const down = !!(stopping && svc && ['stopped', 'not-installed', 'install-failed', 'cant-run'].includes(svc.state))
  const online = !!(health && health.ok) && !down
  const server = (health && health.server) || {}
  const out = (state, extra = {}) => {
    const busy = state === 'running' && !!server.busy
    const pill = state === 'installing' && extra.install && extra.install.pct != null
      ? `Installing ${extra.install.pct}%`
      : busy ? 'Running · working' : PILL[state]
    return { state, pill, note: '', canStop: state === 'running' || state === 'starting' || state === 'installing', install: null, ...extra }
  }

  if (svc && svc.state === 'installing') return out('installing', { install: svc.install || { pct: 0, text: svc.message || '' } })
  if (installing && now - installing < INSTALL_WAIT_MS && svc && svc.state === 'not-installed') {
    return out('installing', { install: { pct: 0, text: 'Getting the installer ready' } })
  }
  if (stopping && now - stopping < STOP_WAIT_MS && (online || (svc && ['running', 'starting'].includes(svc.state)))) {
    return out('stopping', { canStop: false })
  }
  if (online && server.state !== 'stopped') return out('running')
  if (svc && (svc.state === 'starting' || svc.state === 'running')) return out('starting')
  if (starting && now - starting < START_WAIT_MS && !(svc && svc.state === 'error')) return out('starting')
  if (svc && ['not-installed', 'install-failed', 'cant-run', 'error'].includes(svc.state)) {
    return out(svc.state, { note: svc.message || '', install: svc.install || null, canStop: svc.state === 'error' && !!svc.pid })
  }
  if (starting && now - starting >= START_WAIT_MS) {
    return out('error', { note: 'E.Mesh did not start. Try again; if it fails again, restart this PC.' })
  }
  // Stopped. Say how, when we know: the owner's Stop, or a stop nobody asked for (a crash, a closed window).
  let note = ''
  const how = svc && (typeof svc.last === 'string' ? svc.last : svc.last && svc.last.how)
  if (how === 'crashed') note = 'E.Mesh stopped unexpectedly.'
  else if (server.stopped_at || how === 'stopped') note = 'E.Mesh stopped.'
  else if (wasOnline) note = 'E.Mesh stopped unexpectedly.'
  // Evani.App could not look (its E.Mesh folder isn't set, ...): its words say why Start will not work.
  if (!svc && serviceError) note = serviceError
  return out('stopped', { note })
}

// What the centred card says and offers for each state ('' title: no card, the tab is usable).
// fetchProblem: Evani.App could not get E.Mesh's own files for Install (no address yet, offline, private, ...): its
// plain words, with Retry instead of a dead end (tab 0.5.7). They stay while the state goes installing -> not-installed
// (main.js keeps them until the next click or a new status message, 0.5.9).
export function cardFor(view, { canStart = false, canInstall = canStart, downloadWords = '', fetchProblem = '' } = {}) {
  const manual = 'Starting from this tab needs the next Evani.App update. Until then, double-click emesh.cmd in the EVANI.Mesh folder.'
  if (fetchProblem && view.state === 'not-installed') {
    return { title: 'E.Mesh’s files couldn’t be fetched', text: fetchProblem, button: canInstall ? 'Retry' : '', action: 'install', small: 'Nothing was changed on this PC.' }
  }
  switch (view.state) {
    case 'running':
      return { title: '' }
    case 'stopping':
      return { title: 'Stopping E.Mesh…', text: 'Ending any job that runs and freeing the graphics card.', spin: true }
    case 'starting':
      return { title: 'Starting E.Mesh…', text: 'Loading takes up to a minute. The tab opens by itself when it is ready.', spin: true }
    case 'installing': {
      const i = view.install || {}
      // Step 0: Evani.App is still getting E.Mesh's own files (before E.Mesh's install and its steps begin).
      const step = i.step && i.steps ? `Step ${i.step} of ${i.steps}: ` : ''
      return { title: 'Installing E.Mesh', text: `${step}${i.text || 'Getting ready'}`, bar: i.pct || 0, small: 'You can leave this tab; the install carries on.' }
    }
    case 'not-installed':
      return {
        title: 'Install E.Mesh',
        text: 'E.Mesh turns pictures into 3D models on this PC’s own graphics card, with no tokens and nothing sent away.',
        small: downloadWords ? `It is ${downloadWords}. It takes 30 to 90 minutes.` : '',
        button: canInstall ? 'Install E.Mesh' : '',
        action: 'install',
        // Evani.App's own words for this status (view.note = svc.message), plain text under the button: that E.Mesh is
        // already in a project folder (click Install again to use it) or what Install gets first (tab 0.5.9).
        status: view.note || '',
        hint: canInstall ? '' : 'Installing from this tab needs the next Evani.App update.',
      }
    case 'install-failed':
      return { title: 'The install did not finish', text: view.note || 'Something went wrong while installing.', button: canInstall ? 'Try again' : '', action: 'install', small: 'It carries on where it stopped; nothing already downloaded is fetched again.' }
    case 'cant-run':
      return { title: 'This PC can’t run E.Mesh', text: view.note || 'It needs a graphics card with 8 GB or more and 32 GB of memory.' }
    case 'error':
      return { title: 'E.Mesh has a problem', text: view.note || 'E.Mesh did not answer.', button: canStart ? 'Start E.Mesh' : '', action: 'start', hint: canStart ? '' : manual }
    default:
      return {
        title: 'E.Mesh is stopped',
        note: view.note || '',
        text: 'Start it to make 3D models. Your saved models still open while it is stopped.',
        button: 'Start E.Mesh',
        action: 'start',
        disabled: !canStart,
        hint: canStart ? '' : manual,
      }
  }
}
