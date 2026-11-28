"use client"

import { useEffect, useState } from "react"
import { HEAD_DIRECTION_URL, type HeadDirectionResponse, type TrackingMethod } from "@/lib/backend"

/**
 * A poll that has not answered by now counts as a lost backend. Without a
 * timeout, a hung backend (suspended process, sleeping laptop) leaves fetch
 * pending forever and the chair keeps executing the last command it heard.
 */
const POLL_TIMEOUT_MS = 1000

/** What the tracker is currently able to do, for display. */
export type TrackerState =
  | "disconnected"
  | "unreachable"
  | "no-camera"
  | "not-visible"
  | "calibrating"
  | "tracking"

export interface HeadTracking {
  trackerState: TrackerState
  method: TrackingMethod
  /** Latest direction reported by the backend ("none" when unknown). */
  headDirection: string
}

/**
 * Polls the tracking backend while `enabled`.
 *
 * This lives at page level, not inside the Head panel: Radix tabs unmount
 * inactive content, so polling from the panel stopped — and the "driving"
 * state was lost — the moment the user switched to another tab, leaving the
 * chair stuck on a stale direction.
 */
export function useHeadTracking(enabled: boolean): HeadTracking {
  const [trackerState, setTrackerState] = useState<TrackerState>("disconnected")
  const [method, setMethod] = useState<TrackingMethod>("marker")
  const [headDirection, setHeadDirection] = useState("none")

  useEffect(() => {
    if (!enabled) {
      setTrackerState("disconnected")
      setHeadDirection("none")
      return
    }

    let cancelled = false
    // Polls overlap when the backend is slow, and can resolve out of order;
    // only the newest one may update state, or a stale "up" could win.
    let issued = 0
    let applied = 0

    const poll = async () => {
      const seq = ++issued
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), POLL_TIMEOUT_MS)
      try {
        const response = await fetch(HEAD_DIRECTION_URL, { signal: controller.signal })
        const data: HeadDirectionResponse = await response.json()
        if (cancelled || seq < applied) return
        applied = seq

        setMethod(data.method ?? "marker")
        setTrackerState(
          !data.cameraOk
            ? "no-camera"
            : !data.detected
              ? "not-visible"
              : !data.calibrated
                ? "calibrating"
                : "tracking",
        )
        // A backend without a working camera has nothing to report, whatever
        // its direction field says — don't drive on a stale value.
        setHeadDirection(data.cameraOk ? (data.direction ?? "none") : "none")
      } catch (error) {
        if (cancelled || seq < applied) return
        applied = seq
        console.error("Error fetching head tracking data:", error)
        setTrackerState("unreachable")
        // Never invent input: an unreachable backend means no command.
        setHeadDirection("none")
      } finally {
        clearTimeout(timer)
      }
    }

    const interval = setInterval(poll, 200)
    poll()

    return () => {
      cancelled = true
      clearInterval(interval)
    }
  }, [enabled])

  return { trackerState, method, headDirection }
}
