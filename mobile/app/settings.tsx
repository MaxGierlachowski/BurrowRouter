import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ScrollView, StyleSheet, Text, TextInput } from 'react-native';

import { Button, Card, ErrorBox } from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { getConnection, saveConnection } from '@/lib/storage';
import { useTheme } from '@/lib/theme';

export default function Settings() {
  const t = useTheme();
  const qc = useQueryClient();
  const [conn, setConn] = useState(getConnection());
  const [check, setCheck] = useState<string | null>(null);
  const providers = useQuery({ queryKey: ['providers'], queryFn: api.providers });
  const profile = useQuery({ queryKey: ['profile'], queryFn: api.profile });

  const save = async () => {
    await saveConnection(conn);
    try {
      const h = await api.health();
      await api.status();
      setCheck(`Verbunden (Modus: ${h.providers}).`);
      qc.invalidateQueries();
    } catch (e) {
      setCheck(e instanceof ApiError ? e.message : 'Verbindung fehlgeschlagen.');
    }
  };

  const input = [s.input, { color: t.text, borderColor: t.border, backgroundColor: t.bg }];
  return (
    <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
      <Card>
        <Text style={[s.h, { color: t.text }]}>Backend</Text>
        <TextInput value={conn.baseUrl} onChangeText={(baseUrl) => setConn({ ...conn, baseUrl })} autoCapitalize="none" autoCorrect={false} placeholder="https://ps4route.example.at" placeholderTextColor={t.muted} style={input} />
        <TextInput value={conn.token} onChangeText={(token) => setConn({ ...conn, token })} autoCapitalize="none" autoCorrect={false} secureTextEntry placeholder="API Token" placeholderTextColor={t.muted} style={input} />
        <Button label="Speichern und testen" onPress={save} />
        {check ? <Text style={{ color: t.text }}>{check}</Text> : null}
      </Card>
      <Card>
        <Text style={[s.h, { color: t.text }]}>Datenquellen</Text>
        {providers.isError ? <ErrorBox message={(providers.error as Error).message} onRetry={() => providers.refetch()} /> : null}
        {(providers.data ?? []).map((p) => (
          <Text key={p.name} style={{ color: p.ok ? t.text : t.bad }}>
            {p.ok ? '●' : '○'} {p.slot}: {p.name}
            {p.daily_limit ? ` · heute ${p.calls_today}/${p.daily_limit}` : ''}
            {p.last_error ? ` · Fehler: ${p.last_error}` : ''}
          </Text>
        ))}
      </Card>
      <Card>
        <Text style={[s.h, { color: t.text }]}>Fahrzeugprofil (backend/vehicle_profile.yaml)</Text>
        {profile.data ? (
          <Text style={{ color: t.muted }}>
            {String(profile.data.variant)} · nutzbar {String(profile.data.usable_capacity_kwh)} kWh · DC {String(profile.data.max_dc_kw)} kW · AC {String(profile.data.max_ac_kw)} kW
          </Text>
        ) : (
          <Text style={{ color: t.muted }}>nicht geladen</Text>
        )}
        <Text style={{ color: t.muted }}>
          Standard-Präferenzen: Reserve am Stopp 10 %, am Ziel 15 %, Laden bis 80 %, Lader ab 100 kW. Im Chat änderbar.
        </Text>
      </Card>
    </ScrollView>
  );
}

const s = StyleSheet.create({
  page: { padding: 16, gap: 12 },
  h: { fontSize: 16, fontWeight: '700' },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, minHeight: 48, fontSize: 16 },
});
