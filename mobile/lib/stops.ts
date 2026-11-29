import type { Stop } from './api';

/** 1-based number of each charging stop (via points are not numbered). */
export function chargeNumbers(stops: Stop[]): Map<number, number> {
  const numbers = new Map<number, number>();
  for (const stop of stops) {
    if (stop.kind === 'charge') numbers.set(stop.index, numbers.size + 1);
  }
  return numbers;
}
