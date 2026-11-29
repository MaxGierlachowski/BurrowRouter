import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as Location from 'expo-location';
import { Link, router } from 'expo-router';
import { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { BatteryWidget } from '@/components/BatteryWidget';
import { Banner, Button, Card, ErrorBox, Loading } from '@/components/ui';
import { api, ApiError, cachedStatus, type NamedPoint, type VehicleStatus } from '@/lib/api';
import { cacheGet } from '@/lib/storage';
import { useTheme } from '@/lib/theme';

export default function Home() {
  const t = useTheme();
  const qc = useQueryClient();
  const [refresh, setRefresh] = useState(false);
  const [fallback, setFallback] = useState<VehicleStatus | null>(null);
  const status = useQuery({
    queryKey: ['status'],
    queryFn: () => api.status(refresh),
    refetchInterval: 5 * 60_000,
  });
  const recent = useQuery({ queryKey: ['recent'], queryFn: api.recentDestinations });
  const [query, setQuery] = useState('');
  const [candidates, setCandidates] = useState<NamedPoint[] | null>(null);
  const [planning, setPlanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [manual, setManual] = useState('');
  const [lastPlanId, setLastPlanId] = useState<string | null>(null);

  useEffect(() => {
    if (status.isError) cachedStatus().then((c) => setFallback(c?.value ?? null));
    cacheGet<string>('lastPlanId').then((c) => setLastPlanId(c?.value ?? null));
  }, [status.isError]);

  const onRefresh = async () => {
    setRefresh(true);
    await qc.invalidateQueries({ queryKey: ['status'] });
    setRefresh(false);
  };

  const phoneLocation = async () => {
    try {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (perm.status !== 'granted') return null;
      const pos = await Location.getLastKnownPositionAsync();
      return pos ? { lat: pos.coords.latitude, lon: pos.coords.longitude } : null;
    } catch {
      return null;
    }
  };

  const plan = async (destination: { query?: string; lat?: number; lon?: number; name?: string }) => {
    setPlanning(true);
    setError(null);
    setCandidates(null);
    try {
      const needsPhone = !status.data?.location;
      const phone = needsPhone ? await phoneLocation() : null;
      const result = await api.createPlan({ destination, phone_location: phone } as never);
      if (!result.feasible && result.error?.code === 'ambiguous' && result.error.candidates.length) {
        setCandidates(result.error.candidates);
      } else {
        router.push(`/plan/${result.id}`);
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Planung fehlgeschlagen.');
    } finally {
      setPlanning(false);
    }
  };

  const shown = status.data ?? fallback;
  const offline = status.isError;
  return (
    <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
      {status.isLoading && !shown ? (
        <Loading label="Lade Fahrzeugstatus" onRetry={() => status.refetch()} />
      ) : (
        <BatteryWidget status={shown} offline={offline} refreshing={status.isFetching} onRefresh={onRefresh} />
      )}
      {offline ? (
        <ErrorBox
          message={(status.error as Error)?.message ?? 'Keine Verbindung.'}
          onRetry={() => status.refetch()}
          action={<Button label="Einstellungen" kind="secondary" onPress={() => router.push('/settings')} />}
        />
      ) : null}
      {shown?.warnings?.filter((w) => !w.startsWith('Letzte Abfrage')).map((w) => <Banner key={w} text={w} />)}

      <Card>
        <Text style={[s.label, { color: t.muted }]}>Wohin?</Text>
        <TextInput
          value={query}
          onChangeText={setQuery}
          onSubmitEditing={() => query.trim() && plan({ query: query.trim() })}
          placeholder="Ziel eingeben, z. B. Zagreb"
          placeholderTextColor={t.muted}
          returnKeyType="go"
          style={[s.input, { color: t.text, borderColor: t.border, backgroundColor: t.bg }]}
          accessibilityLabel="Ziel"
        />
        {planning ? <Loading label="Plane Route" slowAfterMs={12000} /> : null}
        {error ? <ErrorBox message={error} /> : null}
        {candidates ? (
          <View style={{ gap: 8 }}>
            <Text style={{ color: t.text }}>Welcher Ort ist gemeint?</Text>
            {candidates.map((c) => (
              <Button key={`${c.lat},${c.lon}`} label={c.name} kind="secondary" onPress={() => plan({ lat: c.lat, lon: c.lon, name: c.name })} />
            ))}
          </View>
        ) : null}
        {(recent.data ?? []).map((d) => (
          <Pressable key={d.name} onPress={() => plan({ lat: d.lat, lon: d.lon, name: d.name })} style={s.recent}>
            <Text style={{ color: t.text, fontSize: 16 }}>↻ {d.name}</Text>
          </Pressable>
        ))}
      </Card>

      {lastPlanId ? <Button label="Letzten Plan öffnen" kind="secondary" onPress={() => router.push(`/plan/${lastPlanId}`)} /> : null}

      <Card>
        <Text style={[s.label, { color: t.muted }]}>Akkustand manuell setzen (falls die Polestar API nicht geht)</Text>
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <TextInput
            value={manual}
            onChangeText={setManual}
            keyboardType="number-pad"
            placeholder="%"
            placeholderTextColor={t.muted}
            style={[s.input, { flex: 1, color: t.text, borderColor: t.border, backgroundColor: t.bg }]}
          />
          <Button
            label="Setzen"
            kind="secondary"
            onPress={async () => {
              const v = Number(manual);
              if (!Number.isFinite(v) || v < 0 || v > 100) return;
              await api.setManualSoc(v).catch(() => undefined);
              setManual('');
              qc.invalidateQueries({ queryKey: ['status'] });
            }}
          />
        </View>
      </Card>
      <Link href="/settings" style={{ color: t.accent, textAlign: 'center', padding: 12 }}>
        Einstellungen
      </Link>
    </ScrollView>
  );
}

const s = StyleSheet.create({
  page: { padding: 16, gap: 16 },
  label: { fontSize: 13, fontWeight: '600' },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, minHeight: 52, fontSize: 18 },
  recent: { paddingVertical: 8 },
});
