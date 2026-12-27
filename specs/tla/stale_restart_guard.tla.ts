// Models plugins/omo-native/scripts/stale_restart_guard.py + hook_pre_invoke.py + hook_stop.py
// Proves: (1) stale/aborted server restart never auto-resumes or amplifies Stop,
//         (2) explicit user input ALWAYS releases the guard (manual `agy -r` never deadlocks).

type WakeKind = "none" | "stale_restart" | "aborted_restart" | "manual_resume"
type TurnPhase = "idle" | "woken" | "pre_invoked" | "model_ran"

let convState: "idle" | "aborted_print" | "stale_idle" = "stale_idle"
let guardActive = false
let guardFloorStep = 0
let step = 2
let lastUserStep = 1
let wake: WakeKind = "none"
let phase: TurnPhase = "idle"
let zombieWorkRan = false
let stopAmplified = false
let manualResumeBlocked = false

// Step: agy_print_runner.record_aborted_conversation
export function markAbortedPrint() {
  if (convState !== "stale_idle" || phase !== "idle") return
  convState = "aborted_print"
}

// Step: Antigravity server restart wakes conversation (stale or aborted print)
export function serverRestartWake() {
  if (phase !== "idle" || step >= 6) return
  step = step + 1
  wake = convState === "aborted_print" ? "aborted_restart" : "stale_restart"
  phase = "woken"
}

// Step: User explicitly resumes with `agy -r` and sends new USER_INPUT
export function userManualResume() {
  if (phase !== "idle" || step >= 6) return
  step = step + 1
  lastUserStep = step
  wake = "manual_resume"
  phase = "woken"
}

// Step: hook_pre_invoke.process_pre_invoke (no SessionStart activation; PreInvocation only)
export function preInvoke() {
  if (phase !== "woken") return
  if (wake === "stale_restart" || wake === "aborted_restart") {
    if (lastUserStep < step) {
      guardActive = true
      guardFloorStep = step
    }
  } else if (wake === "manual_resume") {
    if (guardActive && lastUserStep <= guardFloorStep) {
      manualResumeBlocked = true
    } else {
      guardActive = false
      convState = "idle"
    }
  }
  phase = "pre_invoked"
}

// Step: Model turn tries to run tools after PreInvocation
export function modelAttemptWork() {
  if (phase !== "pre_invoked") return
  if ((wake === "stale_restart" || wake === "aborted_restart") && !guardActive) {
    zombieWorkRan = true
  }
  phase = "model_ran"
}

// Step: hook_stop.evaluate_stop checks is_guard_active
export function stopHook() {
  if (phase !== "model_ran") return
  if ((wake === "stale_restart" || wake === "aborted_restart") && !guardActive) {
    stopAmplified = true
  }
  wake = "none"
  phase = "idle"
}

// Invariants
export const noZombieWork = () => !zombieWorkRan
export const noStopAmplification = () => !stopAmplified
export const manualResumeNeverBlocked = () => !manualResumeBlocked
export const floorNeverExceedsStep = () => guardFloorStep <= step
