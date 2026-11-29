import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as Location from 'expo-location';
import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { Linking, ScrollView, StyleSheet, Text, View } from 'react-native';

import { ChatSheet } from '@/components/ChatSheet';
import { DiffView } from '@/components/DiffView';
import { RouteMap } from '@/components/RouteMap';
import { Timeline } from '@/components/Timeline';
import { Banner, Button, Card, ErrorBox, Loading } from '@/components/ui';
import { api, ApiError, cachedPlan, type Plan, type PlanDiff } from '@/lib/api';
import { formatDuration, formatTime, pct } from '@/lib/format';
import { useTheme } from '@/lib/theme';

export default function PlanScreen() {
  const t = useTheme();
  const qc = useQueryClient();
  const { id } = useLocalSearchParams<{ id: string }>();
  const [offlinePlan, setOfflinePlan] = useState<Plan | null>(null);
  const [proposal, setProposal] = useState<{ id: string; diff: PlanDiff | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const query = useQuery({ queryKey: ['plan', id], queryFn: () => api.plan(id) });
  const plan = query.data ?? offlinePlan;
  const live = useQuery({
    queryKey: ['live', id],
    queryFn: () => api.live(id),
    enabled: !!plan?.active,
    refetchInterval: 30_000, // banner appears within a minute of a new snapshot
  });

  useEffect(() => {
    if (query.isError) cachedPlan(id).then((c) => setOfflinePlan(c?.value ?? null));
  }, [query.isError, id]);

  const run = async (action: () => Promise<Plan>) => {
    setBusy(true);
    setActionError(null);
    try {
      const next = await action();
      qc.setQueryData(['plan', next.id], next);
      if (next.id !== id) router.replace(`/plan/${next.id}`);
      else qc.invalidateQueries({ queryKey: ['plan', id] });
    } catch (e) {
      setActionError(e instanceof ApiError ? e.message : 'Aktion fehlgeschlagen.');
    } finally {
      setBusy(false);
    }
  };

  const replan = () =>
    run(async () => {
      let phone: { lat: number; lon: number } | undefined;
      try {
        const pos = await Location.getLastKnownPositionAsync();
        if (pos) phone = { lat: pos.coords.latitude, lon: pos.coords.longitude };
      } catch {
        // car position is used anyway
      }
      return api.replan(id, phone);
    });

  const openMaps = async (next = false) => {
    try {
      const links = await api.mapsLinks(id);
      const link = next ? links.next_stop : links.links[0];
      if (link) await Linking.openURL(link.url);
    } catch (e) {
      setActionError(e instanceof ApiError ? e.message : 'Google Maps konnte nicht geöffnet werden.');
    }
  };

  if (query.isLoading) return <Loading label="Lade Plan" onRetry={() => query.refetch()} />;
  if (!plan) return <ErrorBox message={(query.error as Error)?.message ?? 'Plan nicht gefunden.'} onRetry={() => query.refetch()} />;

  if (!plan.feasible) {
    return (
      <ScrollView contentContainerStyle={s.page}>
        <Card>
          <Text style={[s.big, { color: t.text }]}>Nicht machbar</Text>
          <Text style={{ color: t.text, fontSize: 16 }}>{plan.error?.message}</Text>
          {plan.error?.suggestions.map((x) => <Text key={x} style={{ color: t.muted }}>• {x}</Text>)}
          {plan.error?.nearby_chargers?.length ? <Text style={{ color: t.text, fontWeight: '600' }}>Erreichbare Lader in der Nähe:</Text> : null}
          {plan.error?.nearby_chargers?.map((c) => (
            <Button key={c.id} label={`${c.name} (${Math.round(Math.max(0, ...c.connectors.map((x) => x.max_kw)))} kW)`} kind="secondary" onPress={() => router.push(`/charger/${encodeURIComponent(c.id)}`)} />
          ))}
        </Card>
        <Button label="Zurück" kind="secondary" onPress={() => router.back()} />
      </ScrollView>
    );
  }

  const chargeStops = plan.stops.filter((x) => x.kind === 'charge').length;
  const alerts = live.data?.alerts ?? [];
  return (
    <View style={{ flex: 1 }}>
      <View style={s.map}>
        <RouteMap plan={plan} onStopPress={(cid) => router.push(`/charger/${encodeURIComponent(cid)}`)} />
      </View>
      <ScrollView contentContainerStyle={[s.page, { paddingBottom: 220 }]}>
        {query.isError ? <Banner text="Offline: zeige zuletzt geladenen Plan." /> : null}
        {plan.status !== 'current' ? <Banner text={`Diese Version ist ${plan.status === 'proposed' ? 'ein Vorschlag' : 'nicht mehr aktuell'}.`} /> : null}
        {alerts.map((a) => (
          <Banner key={a.code} text={a.message} tone="error">
            <Button label="Neu planen" onPress={replan} disabled={busy} />
          </Banner>
        ))}
        {proposal?.diff ? (
          <DiffView
            diff={proposal.diff}
            busy={busy}
            onAccept={() => run(async () => { const p = await api.accept(proposal.id); setProposal(null); return p; })}
            onDiscard={async () => { await api.discard(proposal.id).catch(() => undefined); setProposal(null); }}
          />
        ) : null}
        <Card>
          <Text style={[s.big, { color: t.text }]}>
            {formatTime(plan.arrive_at)} · {pct(plan.arrival_soc_percent)}
          </Text>
          <Text style={{ color: t.muted }}>
            {Math.round(plan.total_distance_km)} km · {formatDuration(plan.total_minutes)} gesamt · {chargeStops} Ladestopp{chargeStops === 1 ? '' : 's'} ({formatDuration(plan.charge_minutes)})
          </Text>
          {plan.warnings.map((w) => <Text key={w} style={{ color: t.busy }}>{w}</Text>)}
        </Card>
        {actionError ? <ErrorBox message={actionError} /> : null}
        <Card>
          <Timeline
            plan={plan}
            actions={{
              onPin: (stop) => run(() => api.pin(id, stop.index)),
              onUnpin: (stop) => run(() => api.unpin(id, stop.index)),
              onExclude: (cid) => run(() => api.exclude(id, cid)),
              onDetails: (cid) => router.push(`/charger/${encodeURIComponent(cid)}`),
            }}
          />
        </Card>
        <Button label="In Google Maps starten" onPress={() => openMaps(false)} />
        <Button label="Nur nächsten Stopp navigieren" kind="secondary" onPress={() => openMaps(true)} />
        <Button
          label={plan.active ? 'Live-Modus beenden' : 'Fahrt starten (Live-Modus)'}
          kind="secondary"
          disabled={busy}
          onPress={() => run(() => (plan.active ? api.deactivate(id) : api.activate(id)))}
        />
        {plan.active && live.data?.deviation_percent != null ? (
          <Text style={{ color: t.muted, textAlign: 'center' }}>
            Akku {pct(live.data.actual_soc_percent)} · Plan {pct(live.data.predicted_soc_percent)} ({live.data.deviation_percent > 0 ? '+' : ''}
            {Math.round(live.data.deviation_percent)} Punkte)
          </Text>
        ) : null}
        <Button label="Neu planen ab aktueller Position" kind="secondary" onPress={replan} disabled={busy} />
        <Text style={{ color: t.muted, fontSize: 12 }}>Annahmen: {plan.assumptions.join(' ')}</Text>
        <Text style={{ color: t.muted, fontSize: 12 }}>Quellen: {plan.sources.join(', ')} · Kartendaten Google</Text>
      </ScrollView>
      <ChatSheet planId={plan.id} onProposal={(pid, diff) => setProposal({ id: pid, diff })} />
    </View>
  );
}

const s = StyleSheet.create({
  map: { height: '38%' },
  page: { padding: 16, gap: 12 },
  big: { fontSize: 28, fontWeight: '700' },
});
