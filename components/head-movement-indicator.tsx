"use client"

import { useState } from "react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import {
  ArrowUp,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Crosshair,
  Video,
  VideoOff,
  Play,
  Pause,
} from "lucide-react"
import { CALIBRATE_URL, type TrackingMethod } from "@/lib/backend"
import type { TrackerState } from "@/lib/use-head-tracking"

/**
 * Presentational: polling and the "driving" flag live in the page (see
 * useHeadTracking), because this panel sits in a tab and Radix unmounts
 * inactive tabs — state kept here was silently lost on every tab switch.
 */
interface HeadMovementIndicatorProps {
  isActive: boolean
  onToggle: () => void
  /** Whether head gestures are currently driving the chair. */
  driving: boolean
  onToggleDriving: () => void
  trackerState: TrackerState
  method: TrackingMethod
  /** Latest direction reported by the backend. */
  headDirection: string
  /** Direction actually being applied to the chair. */
  direction: string
  onDirectionChange: (direction: string) => void
}

const STATE_LABELS: Record<TrackerState, { text: string; tone: string }> = {
  disconnected: { text: "Disconnected", tone: "text-slate-400" },
  unreachable: { text: "Cannot reach the tracking backend", tone: "text-red-400" },
  "no-camera": { text: "Backend running, but no camera", tone: "text-red-400" },
  "not-visible": { text: "Green marker not visible", tone: "text-amber-400" },
  calibrating: { text: "Hold still — calibrating…", tone: "text-amber-400" },
  tracking: { text: "Tracking", tone: "text-green-500" },
}

function stateLabel(state: TrackerState, method: TrackingMethod) {
  if (state === "not-visible" && method === "face") {
    return { ...STATE_LABELS[state], text: "Face not visible — face the camera" }
  }
  return STATE_LABELS[state]
}

export default function HeadMovementIndicator({
  isActive,
  onToggle,
  driving,
  onToggleDriving,
  trackerState,
  method,
  headDirection,
  direction,
  onDirectionChange,
}: HeadMovementIndicatorProps) {
  const [calibrateMessage, setCalibrateMessage] = useState<string | null>(null)

  const handleCalibrate = async () => {
    setCalibrateMessage(null)
    try {
      const response = await fetch(CALIBRATE_URL, { method: "POST" })
      const data = await response.json()
      setCalibrateMessage(
        data.ok ? "Neutral position set." : (data.error ?? "Calibration failed."),
      )
    } catch {
      setCalibrateMessage("Could not reach the tracking backend.")
    }
  }

  const handleManualDirection = (dir: string) => {
    // Only update the actual direction if gestures are driving the chair.
    if (driving) {
      if (dir === direction) {
        onDirectionChange("none")
      } else {
        onDirectionChange(dir)
      }
    }
  }

  return (
    <Card className="bg-slate-800 border-slate-700 text-white">
      <CardHeader>
        <CardTitle className="text-xl">Head gesture control</CardTitle>
      </CardHeader>
      <CardContent className="space-y-6">
        {/* Tracker status. "Holding still" and "marker not visible" both send
            no direction, so they must be distinguishable here. */}
        <div className="text-sm text-center">
          <p>
            Status:{" "}
            <span className={stateLabel(trackerState, method).tone}>
              {stateLabel(trackerState, method).text}
            </span>
          </p>
          {trackerState === "unreachable" && (
            <p className="text-xs text-slate-500 mt-1">
              Start everything with{" "}
              <code className="text-slate-400">python3 start.py</code> (or
              double-click <b>Start</b>), or the backend alone with{" "}
              <code className="text-slate-400">
                python3 backend/head_movement_detection.py --method face
              </code>
              .
            </p>
          )}
          {isActive && trackerState !== "unreachable" && (
            <p className="text-xs text-slate-500 mt-1">
              {method === "face"
                ? "Markerless: turn or tilt your head to steer, nod to change speed."
                : "Green marker: tilt your head to move the ball out of the yellow box."}
            </p>
          )}
        </div>

        {/* Head visualization */}
        <div className="relative w-40 h-40 mx-auto bg-slate-700 rounded-full overflow-hidden">
          {/* Simple face representation */}
          <div className="absolute inset-0 flex items-center justify-center">
            <div className="w-20 h-20 rounded-full bg-slate-600 flex items-center justify-center">
              {/* Eyes */}
              <div className="flex space-x-6">
                <div className="w-3 h-3 rounded-full bg-white"></div>
                <div className="w-3 h-3 rounded-full bg-white"></div>
              </div>
            </div>
          </div>

          {/* Direction indicator */}
          <div
            className="absolute w-full h-full transition-transform duration-300"
            style={{
              transform:
                headDirection === "left"
                  ? "translateX(-10px) rotate(-10deg)"
                  : headDirection === "right"
                    ? "translateX(10px) rotate(10deg)"
                    : headDirection === "up"
                      ? "translateY(-10px)"
                      : headDirection === "down"
                        ? "translateY(10px)"
                        : "translate(0, 0)",
            }}
          >
            {/* Arrow indicator */}
            {headDirection !== "none" && (
              <div className="absolute top-2 left-1/2 transform -translate-x-1/2">
                {headDirection === "up" && <ArrowUp className="h-6 w-6 text-blue-500" />}
                {headDirection === "down" && <ArrowDown className="h-6 w-6 text-blue-500" />}
                {headDirection === "left" && <ArrowLeft className="h-6 w-6 text-blue-500" />}
                {headDirection === "right" && <ArrowRight className="h-6 w-6 text-blue-500" />}
              </div>
            )}
          </div>
        </div>

        {/* Controls */}
        <div className="space-y-4">
          <div className="flex space-x-2">
            <Button variant={isActive ? "default" : "outline"} className="flex-1" onClick={onToggle}>
              {isActive ? (
                <>
                  <VideoOff className="h-4 w-4 mr-2" />
                  Disable Head Control
                </>
              ) : (
                <>
                  <Video className="h-4 w-4 mr-2" />
                  Enable Head Control
                </>
              )}
            </Button>
          </div>

          {/* Face mode measures head rotation relative to the camera, so it has
              no neutral position to record. Re-centring still exists on the
              backend for an off-axis camera, but offering it here would make
              an optional step look like a required one. */}
          {isActive && method === "marker" && (
            <>
              <Button
                variant="outline"
                className="w-full border-slate-600"
                onClick={handleCalibrate}
              >
                <Crosshair className="h-4 w-4 mr-2" />
                Set neutral position
              </Button>
              <p className="text-xs text-slate-500 text-center">
                Face straight ahead, then press this. All gestures are measured
                from that position.
              </p>
              {calibrateMessage && (
                <p className="text-xs text-center text-slate-300">{calibrateMessage}</p>
              )}
            </>
          )}

          {isActive && (
            <Button
              variant={driving ? "default" : "outline"}
              className="w-full"
              onClick={onToggleDriving}
            >
              {driving ? (
                <>
                  <Pause className="h-4 w-4 mr-2" />
                  Stop Simulation
                </>
              ) : (
                <>
                  <Play className="h-4 w-4 mr-2" />
                  Start Simulation
                </>
              )}
            </Button>
          )}

          <div className="text-sm text-center mt-2">
            <p>
              Detected direction:{" "}
              <span className="font-bold capitalize">{headDirection === "none" ? "center" : headDirection}</span>
            </p>
            <p>
              Active direction:{" "}
              <span className="font-bold capitalize">{direction === "none" ? "center" : direction}</span>
            </p>
            <p className="text-xs text-slate-400 mt-1">
              {isActive
                ? driving
                  ? "Head movement controls are active"
                  : "Head movement detected but not controlling car (click Start Simulation)"
                : "Head movement detection is disabled"}
            </p>
          </div>

          {/* Manual controls */}
          <div className="pt-4 border-t border-slate-700">
            <h3 className="text-sm font-medium mb-2">Manual Control</h3>
            <div className="grid grid-cols-3 gap-2 w-full">
              <div></div>
              <Button
                variant={headDirection === "up" ? "default" : "outline"}
                size="icon"
                onClick={() => handleManualDirection("up")}
              >
                <ArrowUp className="h-4 w-4" />
              </Button>
              <div></div>

              <Button
                variant={headDirection === "left" ? "default" : "outline"}
                size="icon"
                onClick={() => handleManualDirection("left")}
              >
                <ArrowLeft className="h-4 w-4" />
              </Button>
              <Button
                variant={headDirection === "none" ? "default" : "outline"}
                size="icon"
                onClick={() => handleManualDirection("none")}
              >
                <span className="h-1 w-1 bg-current rounded-full"></span>
              </Button>
              <Button
                variant={headDirection === "right" ? "default" : "outline"}
                size="icon"
                onClick={() => handleManualDirection("right")}
              >
                <ArrowRight className="h-4 w-4" />
              </Button>

              <div></div>
              <Button
                variant={headDirection === "down" ? "default" : "outline"}
                size="icon"
                onClick={() => handleManualDirection("down")}
              >
                <ArrowDown className="h-4 w-4" />
              </Button>
              <div></div>
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
