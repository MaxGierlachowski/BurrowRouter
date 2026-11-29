export function formatAge(minutes: number | null | undefined): string {
  if (minutes == null) return 'Stand unbekannt';
  if (minutes < 1) return 'gerade eben';
  if (minutes < 90) return `vor ${Math.round(minutes)} min`;
  if (minutes < 48 * 60) return `vor ${Math.round(minutes / 60)} h`;
  return `vor ${Math.round(minutes / 1440)} Tagen`;
}

export function minutesSince(iso: string | null | undefined, now: Date = new Date()): number | null {
  if (!iso) return null;
  return (now.getTime() - new Date(iso).getTime()) / 60000;
}

/** 24 h clock in the phone's time zone (the backend sends UTC). */
export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '–';
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

export function formatDuration(minutes: number): string {
  const m = Math.round(minutes);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} h ${rest} min` : `${h} h`;
}

export function formatSigned(value: number, unit: string): string {
  const rounded = Math.round(value);
  return `${rounded > 0 ? '+' : ''}${rounded} ${unit}`;
}

export const pct = (value: number | null | undefined): string => (value == null ? '–' : `${Math.round(value)} %`);
