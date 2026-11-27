// The Passage panel: the route open in Routes as she'll sail it. Each leg's ETA, speed, under-keel clearance and the wind
// on deck; the navigational warnings on the way; and the sun's risings, settings and low hours for checking the compass
import { useState } from 'react'
import { FindingList, checkRoute, localTime, sailRoute } from './routes'

const button = 'rounded-lg bg-slate-800 px-3 py-1.5 font-medium text-orange-200 hover:bg-slate-700 disabled:opacity-40'
const clock = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
const deg = (d) => `${String(Math.round(d) % 360).padStart(3, '0')}°`
// a wind's angle off the bow as the bridge says it: green to starboard, red to port
const offBow = (r) => (r === 0 ? 'ahead' : r === 180 ? 'astern' : r < 180 ? `Green ${r}°` : `Red ${360 - r}°`)
// a datetime-local input's value, in local time
const forInput = (ms) => (ms == null ? '' : new Date(ms - new Date(ms).getTimezoneOffset() * 60000).toISOString().slice(0, 16))
const place = ([lng, lat]) => `${Math.abs(lat).toFixed(2)}°${lat < 0 ? 'S' : 'N'} ${Math.abs(lng).toFixed(2)}°${lng < 0 ? 'W' : 'E'}`

// a leg's dynamic under-keel clearance (backend/routes.py ukc), with its working on hover
function UkcCell({ u, goTo }) {
  if (!u) return <td />
  if (u.depth == null) return <td className="text-right text-slate-500" title={u.notes.join('. ')}>–</td>
  const working = [
    `Least depth ${u.depth} m (zone ${u.zone}, −${u.doubt} m)`,
    `tide ${u.tide == null ? 'none' : `+${u.tide} m`} at ${localTime(u.when * 1000)}`,
    `squat −${u.squat} m at ${u.knots} kn${u.confined ? ' (channel)' : ''}`,
    `sinkage −${u.sinkage} m`,
    `net ${u.net} m, ${u.wanted} m wanted`,
    ...u.notes,
  ].join('\n')
  return (
    <td className="text-right">
      <button type="button" title={working} onClick={() => goTo(u.at)} className={`hover:underline ${u.ok ? 'text-emerald-300' : 'text-red-300'}`}>
        {u.net.toFixed(1)}
      </button>
    </td>
  )
}

export function PassagePanel({ route, setRoute, voyage, setVoyage, findings, setFindings, goTo, note }) {
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [arriveBy, setArriveBy] = useState(null) // ms
  const [window_, setWindow] = useState(null) // backend/routes.py arrive's answer, for arriveBy
  if (route.waypoints.length < 2) return <p className={note}>Open or plan a route in Routes, then work out its passage here.</p>

  const workOut = async () => {
    setBusy(true)
    setProblem('')
    try {
      const [v, checked] = await Promise.all([sailRoute(route), checkRoute(route)])
      setVoyage(v)
      setFindings(checked.findings)
      setRoute((now) => ({ ...now, warningsSeen: checked.warningsSeen, ...(now.myVessel ? { passage: { name: 'Planned route', timeline: v.timeline, for: now.waypoints } } : {}) }))
    } catch (e) {
      setProblem(e.message)
    }
    setBusy(false)
  }
  // the arrival window: when to leave, or what speed to make, to be at the end at arriveBy
  const workOutWindow = async () => {
    setBusy(true)
    setProblem('')
    try {
      const res = await fetch('/api/routes/arrive', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          route: { ...route, weather: undefined, passage: undefined, departure: route.departure != null ? route.departure / 1000 : null },
          at: arriveBy / 1000,
          length: route.myVessel?.lbp ?? 150,
        }),
      })
      if (!res.ok) throw new Error((await res.json()).detail ?? 'Arrival window could not be worked out')
      setWindow(await res.json())
    } catch (e) {
      setProblem(e.message)
    }
    setBusy(false)
  }
  const warnings = (findings ?? []).filter((f) => f.kind === 'warning')
  // each leg's strongest wind on deck, from the forecast along it
  const windOn = (i) =>
    (voyage?.timeline ?? []).filter((s) => s.leg === i && s.deck_wind).reduce((w, s) => (!w || s.deck_wind.speed > w.speed ? s.deck_wind : w), null)

  return (
    <div className="flex flex-col gap-3 text-sm">
      <div className="flex items-center gap-2">
        <button type="button" className={button} disabled={busy} onClick={workOut}>
          {busy ? 'Working out…' : voyage ? 'Work out again' : 'Work out passage'}
        </button>
        <span className="truncate text-xs text-slate-400">{route.name}</span>
      </div>
      {problem && <p className="text-xs text-red-300">{problem}</p>}
      {!voyage && !busy && (
        <p className={note}>
          Sails the route open in Routes through the forecast, checks it against the charts and the warnings in force, and works out the sun
          along it. Draught, UKC and own vessel are set in Routes.
        </p>
      )}

      {voyage && (
        <section aria-label="Passage legs" className="flex flex-col gap-1">
          <p className="flex justify-between text-xs font-medium tabular-nums">
            <span>Departs {localTime(voyage.departure * 1000)}</span>
            <span>
              ETA {localTime(voyage.arrival * 1000)}, {((voyage.arrival - voyage.departure) / 3600).toFixed(1)} h
            </span>
          </p>
          <table className="w-full text-xs tabular-nums">
            <thead className="text-left text-slate-400">
              <tr>
                <th className="font-normal">To</th>
                <th className="text-right font-normal">ETA</th>
                <th className="text-right font-normal" title="Forecast speed over the ground">SOG</th>
                <th className="text-right font-normal" title="Net under-keel clearance at the leg's least charted depth, m">UKC</th>
                <th className="pl-2 font-normal" title="Strongest forecast wind felt on deck along the leg, and its angle off the bow">Wind on deck</th>
              </tr>
            </thead>
            <tbody>
              {voyage.legs.map((leg) => {
                const w = windOn(leg.leg)
                return (
                  <tr key={leg.leg}>
                    <td className="max-w-20 truncate">{route.waypoints[leg.leg + 1]?.name || `WP${leg.leg + 1}`}</td>
                    <td className={`text-right ${leg.beyond_forecast ? 'text-slate-400' : 'text-sky-200'}`}>{clock(leg.arrive)}</td>
                    <td className="text-right">{leg.speed.toFixed(1)}</td>
                    {voyage.ukc ? <UkcCell u={voyage.ukc[leg.leg]} goTo={goTo} /> : <td className="text-right text-slate-500">–</td>}
                    <td className="pl-2">{w ? `${Math.round(w.speed)} kn ${offBow(w.relative)}, F${w.bft}` : <span className="text-slate-500">–</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          <p className={note}>
            {voyage.ukc
              ? `UKC: least charted depth within the cross-track limits, less its survey error (CATZOC), plus predicted tide, less draught, squat (Barrass, doubled in dredged channels) and wave sinkage; red is under the ${route.vessel.ukc || 0} m wanted. Hover a figure for its working.`
              : 'Enter a draught in Routes for each leg’s under-keel clearance.'}{' '}
            Wind on deck is the forecast wind less her own way. Times in blue include forecast waves and current; grey is past the forecast.
          </p>
        </section>
      )}

      {findings && (
        <section aria-label="Warnings on route" className="flex flex-col gap-1 text-xs">
          <h3 className="font-medium">
            Warnings on route: {warnings.length}
            {warnings.some((f) => f.new) && <span className="text-orange-200">, {warnings.filter((f) => f.new).length} new</span>}
          </h3>
          <FindingList list={warnings} goTo={goTo} />
          <p className={note}>In force within 2 nm of the cross-track limits at ETA. NEW marks those since this route was last checked.</p>
        </section>
      )}

      <section aria-label="Arrival window" className="flex flex-col gap-1 text-xs">
        <h3 className="font-medium">Arrival window</h3>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2">
            <span className="text-slate-400">Arrive by</span>
            <input
              type="datetime-local"
              value={forInput(arriveBy)}
              onChange={(e) => (setArriveBy(e.target.value ? new Date(e.target.value).getTime() : null), setWindow(null))}
              className="rounded bg-slate-950 px-2 py-1 text-slate-100"
            />
          </label>
          <button type="button" className={button} disabled={busy || arriveBy == null} onClick={workOutWindow}>
            Work out
          </button>
        </div>
        {window_ && window_.arrive * 1000 === arriveBy && (
          <div className="flex flex-col gap-1 tabular-nums">
            <p>
              Leave by <span className="text-sky-200">{localTime(window_.leave * 1000)}</span> at the planned speeds
              {window_.leave * 1000 < Date.now() && <span className="text-red-300"> (already past)</span>}.{' '}
              <button type="button" className="rounded px-1 text-orange-200 underline hover:text-orange-100" onClick={() => setRoute((now) => ({ ...now, departure: Math.round(window_.leave / 60) * 60000 }))}>
                Use as departure
              </button>
            </p>
            {/* (worked out from the departure as it was: once that's changed, it no longer holds) */}
            {(route.departure == null || Math.abs(route.departure / 1000 - window_.departure) < 60) && <p>
              Or from {route.departure != null ? 'the planned departure' : 'now'}, {localTime(window_.departure * 1000)}:{' '}
              {window_.speed != null ? (
                <span>
                  make <span className="text-sky-200">{window_.speed} kn</span> on every leg.
                </span>
              ) : (
                <span className="text-red-300">no speed from 3 to 25 kn arrives on time.</span>
              )}
            </p>}
            <p className={note}>{window_.note}</p>
          </div>
        )}
      </section>

      {voyage && (
        <section aria-label="Sun and compass" className="flex flex-col gap-1 text-xs">
          <h3 className="font-medium">Sun and compass</h3>
          {voyage.sun.length === 0 ? (
            <p className="text-slate-400">No sunrise, sunset or low sun during the passage.</p>
          ) : (
            <ol className="flex max-h-56 flex-col gap-1 overflow-y-auto tabular-nums [scrollbar-width:thin]">
              {voyage.sun.map((e, i) => (
                <li key={i}>
                  <button type="button" onClick={() => goTo([e.lng, e.lat])} className="text-left hover:underline">
                    <span className="text-slate-400">{localTime(e.t * 1000)} </span>
                    {e.kind === 'low' ? (
                      <span>
                        Sun low for an azimuth until {clock(e.until)}, bearing {deg(e.bearing)} to {deg(e.until_bearing)}
                      </span>
                    ) : (
                      <span className="text-amber-200">
                        {e.kind === 'sunrise' ? 'Sunrise' : 'Sunset'} amplitude: true bearing {e.bearing.toFixed(1)}° ({e.amplitude})
                      </span>
                    )}
                    <span className="text-slate-400"> at {place([e.lng, e.lat])}</span>
                  </button>
                </li>
              ))}
            </ol>
          )}
          <p className={note}>
            Compare with the gyro and magnetic compass for the compass error. Amplitudes are for the sun’s centre on the celestial horizon: its lower
            limb about half a diameter above the visible horizon. Low sun is 5° to 30° altitude.
          </p>
        </section>
      )}
      {voyage && <p className={note}>{voyage.note} Planning aid only. Not for navigation.</p>}
    </div>
  )
}
