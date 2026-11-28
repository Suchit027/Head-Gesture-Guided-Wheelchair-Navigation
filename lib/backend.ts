/**
 * Location of the Python gesture-tracking backend.
 *
 * In a production build the backend serves this app itself (start.py), so
 * requests go to the same origin and the URL is empty — whatever port it runs
 * on just works. Under `npm run dev` the app comes from the Next.js server on
 * 3000 instead, so it has to name the backend explicitly.
 *
 * The dev default is port 5001 rather than 5000: on macOS the AirPlay Receiver
 * binds 5000 and answers every request with a 403, which is indistinguishable
 * from a crashed backend. NEXT_PUBLIC_BACKEND_URL overrides both; Next.js
 * inlines it at build time, so a change needs a rebuild or dev-server restart.
 */
export const BACKEND_URL =
  process.env.NEXT_PUBLIC_BACKEND_URL ??
  (process.env.NODE_ENV === "development" ? "http://localhost:5001" : "")

export const VIDEO_FEED_URL = `${BACKEND_URL}/video_feed`
export const HEAD_DIRECTION_URL = `${BACKEND_URL}/head_direction`
export const CALIBRATE_URL = `${BACKEND_URL}/calibrate`
export const STATUS_URL = `${BACKEND_URL}/status`
export const HEARTBEAT_URL = `${BACKEND_URL}/heartbeat`

/**
 * How the backend watches the head, chosen when it is launched:
 * `marker` tracks a green ball and needs a neutral position recorded;
 * `face` is markerless head-pose tracking and needs no calibration.
 */
export type TrackingMethod = "marker" | "face"

/** Shape of the /head_direction response. */
export interface HeadDirectionResponse {
  direction: string
  /** Absent from backends that predate the face method, which were all marker. */
  method?: TrackingMethod
  detected: boolean
  calibrated: boolean
  cameraOk: boolean
}
