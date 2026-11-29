import type { Availability } from './api';
import type { Theme } from './theme';

export function availabilityColor(av: Availability | undefined, t: Theme): string {
  if (!av || av.status === 'unknown') return t.unknown;
  if (av.probable || !av.relevant) return t.unknown;
  if (av.status === 'free') return (av.available ?? 0) >= 2 ? t.free : t.busy;
  if (av.status === 'busy') return t.busy;
  return t.bad;
}

export function availabilityLabel(av: Availability | undefined): string {
  if (!av || av.status === 'unknown' || av.available == null) return 'Verfügbarkeit unbekannt';
  const base =
    av.status === 'out_of_service' ? 'außer Betrieb' : `${av.available}/${av.total} frei`;
  const age = av.age_minutes != null ? ` · vor ${Math.round(av.age_minutes)} min` : '';
  const probable = av.probable ? ' · vermutlich' : '';
  const future = av.relevant === false ? ' · erst bei Abfahrt relevant' : '';
  return `${base}${age}${probable}${future}`;
}
