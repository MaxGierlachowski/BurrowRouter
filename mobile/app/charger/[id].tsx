import { useQuery } from '@tanstack/react-query';
import { useLocalSearchParams } from 'expo-router';
import { Linking, ScrollView, StyleSheet, Text } from 'react-native';

import { Button, Card, ErrorBox, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { availabilityColor, availabilityLabel } from '@/lib/availability';
import { useTheme } from '@/lib/theme';

export default function ChargerScreen() {
  const t = useTheme();
  const { id } = useLocalSearchParams<{ id: string }>();
  const q = useQuery({ queryKey: ['charger', id], queryFn: () => api.charger(decodeURIComponent(id)) });
  if (q.isLoading) return <Loading label="Lade Station" onRetry={() => q.refetch()} />;
  if (!q.data) return <ErrorBox message={(q.error as Error)?.message ?? 'Station nicht gefunden.'} onRetry={() => q.refetch()} />;
  const { charger, availability, amenities, usable_for_routing } = q.data;
  return (
    <ScrollView contentContainerStyle={s.page}>
      <Card>
        <Text style={[s.title, { color: t.text }]}>{charger.name}</Text>
        <Text style={{ color: t.muted }}>{[charger.operator, charger.address].filter(Boolean).join(' · ')}</Text>
        <Text style={{ color: availabilityColor(availability, t), fontWeight: '600' }}>{availabilityLabel(availability)}</Text>
        {!usable_for_routing ? <Text style={{ color: t.unknown }}>Kein passender Schnelllader, wird nicht fürs Routing verwendet.</Text> : null}
        {charger.access_note ? <Text style={{ color: t.busy }}>{charger.access_note}</Text> : null}
        {charger.is_24_7 === false ? <Text style={{ color: t.busy }}>Nicht rund um die Uhr geöffnet.</Text> : null}
      </Card>
      <Card>
        <Text style={[s.h, { color: t.text }]}>Stecker</Text>
        {charger.connectors.map((c, i) => (
          <Text key={i} style={{ color: t.text }}>
            {c.type === 'OTHER' ? 'Unbekannt' : c.type} · {Math.round(c.max_kw)} kW · {c.count}×
            {c.available_count != null ? ` · ${c.available_count} frei` : ' · Status unbekannt'}
            {c.out_of_service_count ? ` · ${c.out_of_service_count} außer Betrieb` : ''}
          </Text>
        ))}
        <Text style={{ color: t.muted, fontSize: 12 }}>
          Quellen: {charger.sources.map((src) => `${src.provider}${src.available_count != null ? ` (${src.available_count}/${src.total_count} frei)` : ''}`).join(', ')}
        </Text>
      </Card>
      <Card>
        <Text style={[s.h, { color: t.text }]}>In 300 m</Text>
        {amenities.length === 0 ? <Text style={{ color: t.muted }}>Nichts gefunden.</Text> : null}
        {amenities.map((a) => (
          <Text key={a.id} style={{ color: t.text }}>
            {a.name} · {a.distance_m} m
          </Text>
        ))}
      </Card>
      <Button
        label="In Google Maps öffnen"
        onPress={() => Linking.openURL(`https://www.google.com/maps/dir/?api=1&destination=${charger.lat}%2C${charger.lon}&travelmode=driving`)}
      />
      <Text style={{ color: t.muted, fontSize: 12 }}>Als Stopp verwenden: im Plan auf einen Stopp tippen und „Stopp behalten“, oder im Chat danach fragen.</Text>
    </ScrollView>
  );
}

const s = StyleSheet.create({
  page: { padding: 16, gap: 12 },
  title: { fontSize: 22, fontWeight: '700' },
  h: { fontSize: 16, fontWeight: '700' },
});
