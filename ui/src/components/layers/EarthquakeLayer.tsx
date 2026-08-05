"use client";

import { useEffect, useState } from "react";
import { CircleMarker, Popup } from "react-leaflet";
import { fetchEarthquakes } from "../../api/streams";
import type { EarthquakeRecord } from "../../types";
import { useLanguage } from "../../contexts/LanguageContext";
import { timeAgo } from "../events/EventUI";
import { SEV_1, SEV_2, SEV_3, SEV_4 } from "@/lib/theme"

// No USGS alert level assigned — matches the earthquakes overlay toggle.
const UNALERTED = "#7a5aa8"

// USGS alert levels share the app-wide severity ramp rather than keeping a
// second green/yellow/orange/red palette of their own.
const ALERT_COLORS: Record<string, string> = {
  red: SEV_4,
  orange: SEV_3,
  yellow: SEV_2,
  green: SEV_1,
};

function quakeColor(alert: string, tsunami: boolean): string {
  if (tsunami) return SEV_4;
  return ALERT_COLORS[alert.toLowerCase()] ?? UNALERTED;
}

function quakeRadius(magnitude: number): number {
  return Math.max(4, Math.round(Math.pow(magnitude - 2, 1.6)));
}


interface EarthquakeLayerProps {
  refresh: number;
  minMagnitude?: number;
  hours?: number;
}

export default function EarthquakeLayer({ refresh, minMagnitude = 3.0, hours = 24 }: EarthquakeLayerProps) {
  const { lang, t } = useLanguage();
  const [quakes, setQuakes] = useState<EarthquakeRecord[]>([]);

  useEffect(() => {
    fetchEarthquakes(minMagnitude, hours)
      .then((data) => setQuakes(data.results))
      .catch(() => {});
  }, [refresh, minMagnitude, hours]);

  return (
    <>
      {quakes.map((q) => {
        const color = quakeColor(q.alert_level, q.tsunami_alert);
        const radius = quakeRadius(q.magnitude);
        return (
          <CircleMarker
            key={q.usgs_id}
            center={[q.latitude, q.longitude]}
            radius={radius}
            pathOptions={{
              color,
              fillColor: color,
              fillOpacity: 0.45,
              weight: 1.5,
            }}
          >
            <Popup closeButton={false}>
              <div className="font-inherit min-w-[180px] text-[0.78rem] leading-normal">
                <div className="mb-1 text-[0.85rem] font-bold" style={{ color }}>
                  M{q.magnitude.toFixed(1)} {q.magnitude_type.toUpperCase()}
                  {q.tsunami_alert && <span className="ml-1.5 text-[0.7rem] text-app-sev-4">⚠ {t.earthquakeTsunami}</span>}
                </div>
                <div className="mb-0.5 text-app-text-body-dim">{q.location_name}</div>
                {q.depth_km != null && (
                  <div className="text-[0.7rem] text-app-text-secondary">{t.earthquakeDepth} {q.depth_km.toFixed(0)} km</div>
                )}
                <div className="mt-1 text-[0.68rem] text-app-text-muted">{timeAgo(q.occurred_at, lang)}</div>
              </div>
            </Popup>
          </CircleMarker>
        );
      })}
    </>
  );
}
