import { availabilityLabel } from '@/lib/availability';
import { formatAge, formatDuration } from '@/lib/format';
import { decodePolyline } from '@/lib/polyline';
import { parseSse } from '@/lib/sse';

test('parseSse handles partial chunks', () => {
  const first = parseSse('event: text\ndata: {"delta": "Hal"}\n\nevent: text\ndata: {"del');
  expect(first.events).toEqual([{ event: 'text', data: { delta: 'Hal' } }]);
  const second = parseSse(first.rest + 'ta": "lo"}\n\nevent: done\ndata: {"text": "Hallo"}\n\n');
  expect(second.events.map((e) => e.event)).toEqual(['text', 'done']);
  expect(second.rest).toBe('');
});

test('decodes Google polylines', () => {
  const pts = decodePolyline('_p~iF~ps|U_ulLnnqC_mqNvxq`@');
  expect(pts[0]).toEqual({ latitude: 38.5, longitude: -120.2 });
  expect(pts[2].longitude).toBeCloseTo(-126.453);
});

test('formats ages, durations and availability', () => {
  expect(formatAge(4)).toBe('vor 4 min');
  expect(formatAge(125)).toBe('vor 2 h');
  expect(formatDuration(95)).toBe('1 h 35 min');
  expect(availabilityLabel({ status: 'unknown', probable: false, relevant: true } as never)).toBe('Verfügbarkeit unbekannt');
});
