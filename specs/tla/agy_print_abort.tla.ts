// Models plugins/omo-native/scripts/agy_print_runner.py + stale_restart_guard.py
// Explicitly models async _read_out capture, pre-kill cid_ready.wait sync,
// delayed post-join late-abort handoff in _read_out, and sidecar persistence failure.
// Non-tautological invariants:
//   - Removing pre-kill cid_ready sync violates preKillSyncCapturesBufferedInit (rc=12).
//   - Removing late-abort recording in _read_out violates lateAbortHandoffRecordsCid (rc=12).
//   - Deleting without durable sidecar persistence violates deleteRequiresDurableRecord (rc=12).

type AbortCause = "timeout" | "mcp_cancel"

let procState: "idle" | "running" | "abort_pending" | "terminating" | "dead_undrained" | "dead" = "idle"
let initFrameBuffered = false
let convIdCaptured = false
let preKillSyncAttempted = false
let persistFailed = false
let lateHandoffDone = false
let dbDirty = false
let abortedRecorded = false
let deletedViaApi = false
let serverRestarted = false

export function spawnProcess() {
  if (procState !== "idle") return
  procState = "running"
}

export function writeDbDirtyAndEmitInitFrame() {
  if (procState !== "running" || initFrameBuffered) return
  initFrameBuffered = true
  dbDirty = true
}

export function asyncReadOutCapturesConvId() {
  if (!initFrameBuffered || convIdCaptured) return
  if (procState !== "running" && procState !== "abort_pending") return
  convIdCaptured = true
}

export function abortTrigger(cause: AbortCause) {
  if (procState !== "running") return
  const _c = cause
  procState = "abort_pending"
}

// Branch A: cid_ready.wait captures buffered init frame AND lock-free sidecar write succeeds before kill
export function preKillSyncAndPersistOk() {
  if (procState !== "abort_pending") return
  preKillSyncAttempted = true
  if (initFrameBuffered && !convIdCaptured) {
    convIdCaptured = true
  }
  if (convIdCaptured) {
    abortedRecorded = true
  }
  procState = "terminating"
}

// Branch B1: cid_ready.wait times out (delayed stdout reader), disk persistence still healthy
export function preKillWaitTimeout() {
  if (procState !== "abort_pending") return
  procState = "terminating"
}

// Branch B2: sidecar disk persistence fails before kill
export function preKillPersistFailed() {
  if (procState !== "abort_pending") return
  persistFailed = true
  procState = "terminating"
}

export function finishStopClean() {
  if (procState !== "terminating") return
  procState = "dead"
  dbDirty = false
}

export function hardKillProc() {
  if (procState !== "terminating") return
  procState = "dead_undrained"
}

export function drainAfterKill() {
  if (procState !== "dead_undrained") return
  if (convIdCaptured && !persistFailed) {
    abortedRecorded = true
  }
  procState = "dead"
}

// Late _read_out handoff: stdout delivers CID even AFTER t_out.join(2.0) raised AgyPrintAbort
export function lateReadOutAbortHandoff() {
  if (procState !== "dead" || !initFrameBuffered || convIdCaptured || lateHandoffDone) return
  convIdCaptured = true
  lateHandoffDone = true
  if (!persistFailed) {
    abortedRecorded = true
  }
}

export function deleteViaOfficialApi() {
  if (procState !== "dead" || !abortedRecorded || deletedViaApi) return
  deletedViaApi = true
  dbDirty = false
}

export function serverRestart() {
  if ((procState !== "dead_undrained" && procState !== "dead") || serverRestarted) return
  serverRestarted = true
}

// Invariants (all non-tautological: independently broken by dropping sync, late handoff, or record gate)
export const preKillSyncCapturesBufferedInit = () =>
  !preKillSyncAttempted || !initFrameBuffered || (convIdCaptured && abortedRecorded)
export const lateAbortHandoffRecordsCid = () =>
  !lateHandoffDone || persistFailed || abortedRecorded
export const deleteRequiresDurableRecord = () => !deletedViaApi || abortedRecorded
export const deletedImpliesCleanDb = () => !deletedViaApi || !dbDirty
export const serverRestartGuardAfterPreKillSync = () =>
  !serverRestarted || !preKillSyncAttempted || !dbDirty || abortedRecorded
