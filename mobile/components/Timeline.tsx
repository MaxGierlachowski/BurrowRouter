import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { Plan, Stop } from '@/lib/api';
import { availabilityColor, availabilityLabel } from '@/lib/availability';
import { formatDuration, formatSigned, formatTime, pct } from '@/lib/format';
import { chargeNumbers } from '@/lib/stops';
import { useTheme } from '@/lib/theme';

export type StopActions = {
  onPin?: (stop: Stop) => void;
  onUnpin?: (stop: Stop) => void;
  onExclude?: (chargerId: string) => void;
  onDetails?: (chargerId: string) => void;
};

export function Timeline({ plan, actions }: { plan: Plan; actions?: StopActions }) {
  const t = useTheme();
  const numbers = chargeNumbers(plan.stops);
  return (
    <View style={s.list} testID="timeline">
      <Row
        dot={t.accent}
        title={plan.origin?.name ?? 'Start'}
        line1={`Abfahrt ${formatTime(plan.depart_at)} · ${pct(plan.start_soc_percent)}`}
      />
      {plan.stops.map((stop) => {
        if (stop.kind === 'via') {
          return <Row key={stop.index} dot={t.muted} title={stop.name} line1={`Zwischenziel · ${formatTime(stop.arrival_at)} · ${pct(stop.arrival_soc_percent)}`} />;
        }
        return <StopRow key={stop.index} no={numbers.get(stop.index) ?? 0} stop={stop} actions={actions} />;
      })}
      <Row
        dot={t.accent}
        title={plan.destination?.name ?? 'Ziel'}
        line1={`Ankunft ${formatTime(plan.arrive_at)} · ${pct(plan.arrival_soc_percent)}`}
        strong
      />
    </View>
  );
}

function StopRow({ no, stop, actions }: { no: number; stop: Stop; actions?: StopActions }) {
  const t = useTheme();
  const [open, setOpen] = useState(false);
  const color = availabilityColor(stop.availability, t);
  const chargerId = stop.charger?.id;
  return (
    <Pressable onPress={() => setOpen(!open)} accessibilityRole="button" accessibilityHint="Zeigt Alternativen">
      <Row
        dot={color}
        number={no}
        title={`${stop.name}${stop.pinned ? ' · fixiert' : ''}`}
        line1={`${formatTime(stop.arrival_at)} · Ankunft ${pct(stop.arrival_soc_percent)} → Abfahrt ${pct(stop.departure_soc_percent)} · ${formatDuration(stop.charge_minutes ?? 0)}`}
        line2={`${stop.power_kw ? `${stop.power_kw} kW · ` : ''}${availabilityLabel(stop.availability)}`}
        notes={[...(stop.replaced_reason ? [stop.replaced_reason] : []), ...(stop.warnings ?? [])]}
      />
      {open ? (
        <View style={[s.alts, { borderColor: t.border }]}>
          {(stop.alternatives ?? []).length === 0 ? (
            <Text style={{ color: t.muted }}>Keine Alternativen in der Nähe.</Text>
          ) : (
            stop.alternatives!.map((alt) => (
              <Pressable key={alt.charger.id} onPress={() => actions?.onDetails?.(alt.charger.id)}>
                <Text style={{ color: t.text }}>
                  {alt.charger.name} · {alt.power_kw} kW · {formatSigned(alt.delta_minutes, 'min')} ·{' '}
                  <Text style={{ color: availabilityColor(alt.availability, t) }}>{availabilityLabel(alt.availability)}</Text>
                </Text>
              </Pressable>
            ))
          )}
          <View style={s.actions}>
            {stop.pinned ? (
              <Action label="Fixierung lösen" onPress={() => actions?.onUnpin?.(stop)} />
            ) : (
              <Action label="Stopp behalten" onPress={() => actions?.onPin?.(stop)} />
            )}
            {chargerId ? <Action label="Nie diese Station" onPress={() => actions?.onExclude?.(chargerId)} /> : null}
            {chargerId ? <Action label="Details" onPress={() => actions?.onDetails?.(chargerId)} /> : null}
          </View>
        </View>
      ) : null}
    </Pressable>
  );
}

function Action({ label, onPress }: { label: string; onPress: () => void }) {
  const t = useTheme();
  return (
    <Pressable onPress={onPress} style={[s.action, { borderColor: t.border }]} accessibilityRole="button">
      <Text style={{ color: t.accent, fontWeight: '600' }}>{label}</Text>
    </Pressable>
  );
}

function Row(props: { dot: string; number?: number; title: string; line1: string; line2?: string; notes?: string[]; strong?: boolean }) {
  const t = useTheme();
  return (
    <View style={s.row}>
      <View style={[s.dot, { backgroundColor: props.dot }]}>
        {props.number ? <Text style={s.dotText}>{props.number}</Text> : null}
      </View>
      <View style={{ flex: 1, gap: 2 }}>
        <Text style={[s.title, { color: t.text }, props.strong && { fontSize: 18 }]}>{props.title}</Text>
        <Text style={{ color: t.text }}>{props.line1}</Text>
        {props.line2 ? <Text style={{ color: t.muted }}>{props.line2}</Text> : null}
        {props.notes?.map((n) => (
          <Text key={n} style={{ color: t.busy }}>
            {n}
          </Text>
        ))}
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  list: { gap: 16 },
  row: { flexDirection: 'row', gap: 12 },
  dot: { width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center', marginTop: 2 },
  dotText: { color: '#fff', fontWeight: '700' },
  title: { fontSize: 16, fontWeight: '600' },
  alts: { marginLeft: 40, marginTop: 8, padding: 12, borderWidth: StyleSheet.hairlineWidth, borderRadius: 12, gap: 8 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 4 },
  action: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 10, paddingVertical: 8, paddingHorizontal: 12 },
});
