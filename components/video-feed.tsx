"use client"

import { useEffect, useState } from "react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { STATUS_URL, VIDEO_FEED_URL, type TrackingMethod } from "@/lib/backend"

const COPY: Record<TrackingMethod, { title: string; alt: string; hint: string }> = {
  marker: {
    title: "Marker tracking",
    alt: "Annotated camera feed showing the tracked green marker",
    hint:
      "The yellow box is the dead zone around your neutral position. The inset " +
      "shows what the colour filter sees — the ball should appear there as a " +
      "solid white blob.",
  },
  face: {
    title: "Face tracking",
    alt: "Annotated camera feed showing the tracked face and head direction",
    hint:
      "No marker or calibration needed. The inset is a joystick view of your " +
      "head: turn, tilt or nod until the red dot leaves the yellow square to " +
      "issue a command.",
  },
}

export default function VideoFeed() {
  const [method, setMethod] = useState<TrackingMethod>("marker")
  // Bumped to reconnect. An <img> on an MJPEG stream that fails — backend not
  // up yet, or restarted — stays broken forever unless its src changes.
  const [attempt, setAttempt] = useState(0)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!failed) return
    const timer = setTimeout(() => {
      setFailed(false)
      setAttempt((n) => n + 1)
    }, 2000)
    return () => clearTimeout(timer)
  }, [failed])

  // The method is fixed for the life of a backend process, so an occasional
  // re-check is enough to notice it being relaunched with the other one.
  useEffect(() => {
    let cancelled = false
    const check = async () => {
      try {
        const data = await (await fetch(STATUS_URL)).json()
        if (!cancelled && (data.method === "face" || data.method === "marker")) {
          setMethod(data.method)
        }
      } catch {
        // Unreachable backend: the image itself shows that; keep the last copy.
      }
    }
    check()
    const interval = setInterval(check, 10_000)
    return () => {
      cancelled = true
      clearInterval(interval)
    }
  }, [])

  const copy = COPY[method]

  return (
    <Card className="bg-slate-800 border-slate-700 text-white">
      <CardHeader>
        <CardTitle className="text-xl">{copy.title}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {/* A plain <img> on an MJPEG endpoint: next/image would try to optimise
            a stream that never ends. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={attempt === 0 ? VIDEO_FEED_URL : `${VIDEO_FEED_URL}?retry=${attempt}`}
          onError={() => setFailed(true)}
          alt={copy.alt}
          width={600}
          height={400}
          className="w-full rounded border border-slate-700 bg-slate-950"
        />
        <p className="text-xs text-slate-500">{copy.hint}</p>
      </CardContent>
    </Card>
  )
}
