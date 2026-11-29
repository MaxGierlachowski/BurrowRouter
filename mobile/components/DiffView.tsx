import { StyleSheet, Text, View } from 'react-native';

import type { PlanDiff } from '@/lib/api';
import { useTheme } from '@/lib/theme';
import { Button, Card } from './ui';

const LABEL = { added: '+ neu', removed: '– entfällt', moved: '↔ verschoben', changed: '~ geändert' } as const;

export function DiffView({
  diff,
  onAccept,
  onDiscard,
  busy,
}: {
  diff: PlanDiff;
  onAccept: () => void;
  onDiscard: () => void;
  busy?: boolean;
}) {
  const t = useTheme();
  const colors = { added: t.added, removed: t.removed, moved: t.warnBg, changed: t.warnBg };
  return (
    <Card>
      <Text style={[s.title, { color: t.text }]}>Vorschlag</Text>
      <Text style={[s.summary, { color: t.text }]} testID="diff-summary">
        {diff.summary}
      </Text>
      {diff.changes.map((c, i) => (
        <View key={`${c.name}-${i}`} style={[s.change, { backgroundColor: colors[c.change] }]}>
          <Text style={{ color: t.text, fontWeight: '600' }}>
            {LABEL[c.change]} {c.name}
          </Text>
          <Text style={{ color: t.text }}>{c.detail}</Text>
        </View>
      ))}
      <View style={s.buttons}>
        <View style={{ flex: 1 }}>
          <Button label="Übernehmen" onPress={onAccept} disabled={busy} />
        </View>
        <View style={{ flex: 1 }}>
          <Button label="Verwerfen" kind="secondary" onPress={onDiscard} disabled={busy} />
        </View>
      </View>
    </Card>
  );
}

const s = StyleSheet.create({
  title: { fontSize: 13, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  summary: { fontSize: 18, fontWeight: '700' },
  change: { borderRadius: 10, padding: 10, gap: 2 },
  buttons: { flexDirection: 'row', gap: 8, marginTop: 4 },
});
