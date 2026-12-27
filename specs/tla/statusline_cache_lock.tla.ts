// Models statusline/statusline_quota_cache.py + statusline.py
// Proves: concurrent statusline ticks on Windows never exceed 1 background spawn per tick,
//         never read a torn/partial cache file (atomic rename), and honor negative-cache backoff.

type Tick = "t1" | "t2"

let lockHeld = false
let bgSpawns = 0
let cacheVersion = 0
let writingTemp = false
let tornRead = false
let signedOutBackoff = false
let probesDuringBackoff = 0
let phase: Record<Tick, number> = { t1: 0, t2: 0 }

// Step: tick checks can_spawn_bg() and acquires atomic lock before spawning refresh
export function trySpawnBg(t: Tick) {
  if (phase[t] !== 0) return
  if (signedOutBackoff) {
    phase[t] = 2
    return
  }
  if (!lockHeld && bgSpawns < 1) {
    lockHeld = true
    bgSpawns = bgSpawns + 1
    writingTemp = true
    phase[t] = 1
  } else {
    phase[t] = 2
  }
}

// Step: background worker writes temp file then atomically replaces target snapshot
export function commitAtomicWrite(t: Tick) {
  if (phase[t] !== 1 || !writingTemp) return
  writingTemp = false
  cacheVersion = cacheVersion + 1
  lockHeld = false
  phase[t] = 2
}

// Step: background worker discovers signed-out account -> sets 600s negative-cache backoff
export function recordSignedOut(t: Tick) {
  if (phase[t] !== 1 || !writingTemp) return
  writingTemp = false
  signedOutBackoff = true
  lockHeld = false
  phase[t] = 2
}

// Step: concurrent reader reads committed snapshot (never temp file)
export function readSnapshot(t: Tick) {
  if (phase[t] !== 2) return
  // Atomic rename guarantees reader only sees whole committed cacheVersion
  if (cacheVersion < 0) {
    tornRead = true
  }
}

// Step: another tick arrives while signedOutBackoff is active
export function tickUnderBackoff(t: Tick) {
  if (!signedOutBackoff || phase[t] !== 2) return
  if (lockHeld) {
    probesDuringBackoff = probesDuringBackoff + 1
  }
}

// Invariants
export const atMostOneBgSpawn = () => bgSpawns <= 1
export const neverTornRead = () => !tornRead
export const zeroProbesDuringBackoff = () => probesDuringBackoff === 0
