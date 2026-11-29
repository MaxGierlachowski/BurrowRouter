import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { VehicleStatus } from '@/lib/api';
import { formatAge, formatTime, minutesSince } from '@/lib/format';
import { useTheme } from '@/lib/theme';

const STATE_LABEL: Record<string, string> = {
  not_connected: 'nicht angesteckt',
  connected: 'angesteckt',
  charging: 'lädt',
  complete: 'fertig geladen',
  error: 'Ladefehler',
  unknown: 'Ladezustand unbekannt',
};

export function BatteryWidget({
  status,
  offline,
  refreshing,
  onRefresh,
}: {
  status: VehicleStatus | null;
  offline?: boolean;
  refreshing?: boolean;
  onRefresh: () => void;
}) {
  const t = useTheme();
  const soc = status?.soc_percent;
  const age = status?.age_minutes ?? minutesSince(status?.measured_at);
  const stale = status?.stale || offline;
  const charging = status?.charging_state === 'charging';
  const eta =
    charging && status?.minutes_to_target
      ? ` · Ziel ${Math.round(status.target_soc_percent ?? 0)} % um ${formatTime(
          new Date(new Date(status.measured_at ?? status.fetched_at ?? 0).getTime() + status.minutes_to_target * 60000).toISOString(),
        )}`
      : '';
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`Akku ${soc ?? 'unbekannt'} Prozent. Tippen zum Aktualisieren.`}
      onPress={onRefresh}
      style={[s.box, { backgroundColor: t.card, borderColor: stale ? t.busy : t.border }]}
    >
      <View style={s.top}>
        <Text style={[s.soc, { color: t.text }]} testID="soc">
          {soc == null ? '–' : Math.round(soc)}
          <Text style={[s.unit, { color: t.muted }]}> %</Text>
        </Text>
        <View style={{ alignItems: 'flex-end' }}>
          <Text style={[s.range, { color: t.text }]}>{status?.range_km ? `${Math.round(status.range_km)} km` : '– km'}</Text>
          <Text style={{ color: charging ? t.free : t.muted }}>
            {STATE_LABEL[status?.charging_state ?? 'unknown']}
            {charging && status?.charge_power_kw ? ` · ${Math.round(status.charge_power_kw)} kW` : ''}
            {eta}
          </Text>
        </View>
      </View>
      <View style={[s.bar, { backgroundColor: t.border }]}>
        <View style={[s.fill, { width: `${Math.max(0, Math.min(100, soc ?? 0))}%`, backgroundColor: (soc ?? 0) < 20 ? t.bad : t.free }]} />
      </View>
      <Text style={{ color: stale ? t.busy : t.muted }}>
        {refreshing ? 'Aktualisiere …' : `Stand ${formatAge(age)}`}
        {status?.source === 'manual' ? ' · manuell eingegeben' : ''}
        {offline ? ' · offline, letzter bekannter Wert' : ''}
      </Text>
      {status?.last_error ? <Text style={{ color: t.bad }}>{status.last_error}</Text> : null}
    </Pressable>
  );
}

const s = StyleSheet.create({
  box: { borderRadius: 20, borderWidth: 1.5, padding: 20, gap: 12 },
  top: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-end' },
  soc: { fontSize: 72, fontWeight: '700', lineHeight: 80 },
  unit: { fontSize: 28, fontWeight: '500' },
  range: { fontSize: 28, fontWeight: '600' },
  bar: { height: 10, borderRadius: 5, overflow: 'hidden' },
  fill: { height: 10 },
});
