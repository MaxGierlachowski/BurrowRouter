import { useEffect, useRef, useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View, type ScrollViewInstance } from 'react-native';

import { api, type PlanDiff } from '@/lib/api';
import { streamAssistant } from '@/lib/sse';
import { useTheme } from '@/lib/theme';

type Message = { role: 'user' | 'assistant' | 'status'; text: string };

const CHIPS = ['Stopp mit Essen', 'Weniger Stopps', 'Ankunft mit mehr Akku', 'Eine Stunde später losfahren'];
const TOOL_LABEL: Record<string, string> = {
  find_chargers_with_amenity: 'suche Ladestationen mit Einrichtung',
  plan_route: 'plane Route',
  update_preferences: 'plane mit neuen Vorgaben',
  get_vehicle_status: 'lese Fahrzeugstatus',
  find_chargers: 'suche Ladestationen',
  constrain_stop: 'plane fixen Stopp ein',
};

/** Chat as a bottom sheet over the plan, so map and diff stay visible. */
export function ChatSheet({
  planId,
  onProposal,
}: {
  planId: string;
  onProposal: (proposedPlanId: string, diff: PlanDiff | null) => void;
}) {
  const t = useTheme();
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false);
  const abort = useRef<(() => void) | null>(null);
  const scroll = useRef<ScrollViewInstance>(null);

  useEffect(() => {
    api
      .conversation(planId)
      .then((rows) => setMessages(rows.map((r) => ({ role: r.role as Message['role'], text: r.text }))))
      .catch(() => undefined);
    return () => abort.current?.();
  }, [planId]);

  const send = (text: string) => {
    if (!text.trim() || busy) return;
    setOpen(true);
    setInput('');
    setBusy(true);
    setMessages((m) => [...m, { role: 'user', text }, { role: 'assistant', text: '' }]);
    abort.current = streamAssistant({ plan_id: planId, text }, (e) => {
      if (e.event === 'text') {
        setMessages((m) => {
          const copy = [...m];
          const last = copy[copy.length - 1];
          copy[copy.length - 1] = { ...last, text: last.text + e.data.delta };
          return copy;
        });
      } else if (e.event === 'tool' && e.data.status === 'start') {
        setMessages((m) => [...m.slice(0, -1), { role: 'status', text: `… ${TOOL_LABEL[e.data.name] ?? e.data.name}` }, m[m.length - 1]]);
      } else if (e.event === 'proposal') {
        onProposal(e.data.proposed_plan_id, e.data.diff as PlanDiff | null);
      } else if (e.event === 'error') {
        setMessages((m) => [...m.slice(0, -1), { role: 'status', text: e.data.message }]);
        setBusy(false);
      } else if (e.event === 'done') {
        setBusy(false);
      }
      scroll.current?.scrollToEnd({ animated: true });
    });
  };

  return (
    <KeyboardAvoidingView
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      style={[s.sheet, { backgroundColor: t.card, borderColor: t.border, maxHeight: open ? '70%' : undefined }]}
    >
      <Pressable onPress={() => setOpen(!open)} style={s.handleArea} accessibilityRole="button" accessibilityLabel="Chat öffnen oder schließen">
        <View style={[s.handle, { backgroundColor: t.border }]} />
        <Text style={{ color: t.muted }}>{open ? 'Assistent' : 'Route per Chat anpassen'}</Text>
      </Pressable>
      {open ? (
        <ScrollView ref={scroll} style={s.messages} contentContainerStyle={{ gap: 8 }}>
          {messages.length === 0 ? (
            <Text style={{ color: t.muted }}>Zum Beispiel: „Ladestopp bei einem McDonald&apos;s ungefähr nach der Hälfte“</Text>
          ) : null}
          {messages.map((m, i) => (
            <Text
              key={i}
              style={[
                s.bubble,
                m.role === 'user' && { alignSelf: 'flex-end', backgroundColor: t.accent, color: t.accentText },
                m.role === 'assistant' && { backgroundColor: t.bg, color: t.text },
                m.role === 'status' && { color: t.muted, fontStyle: 'italic' },
              ]}
            >
              {m.text || (busy && i === messages.length - 1 ? '…' : '')}
            </Text>
          ))}
        </ScrollView>
      ) : null}
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={s.chips}>
        {CHIPS.map((c) => (
          <Pressable key={c} onPress={() => send(c)} style={[s.chip, { borderColor: t.border }]} disabled={busy}>
            <Text style={{ color: t.text }}>{c}</Text>
          </Pressable>
        ))}
      </ScrollView>
      <View style={s.inputRow}>
        <TextInput
          value={input}
          onChangeText={setInput}
          onFocus={() => setOpen(true)}
          onSubmitEditing={() => send(input)}
          placeholder="Wunsch eingeben …"
          placeholderTextColor={t.muted}
          returnKeyType="send"
          editable={!busy}
          style={[s.input, { color: t.text, borderColor: t.border, backgroundColor: t.bg }]}
        />
        <Pressable onPress={() => send(input)} disabled={busy} style={[s.send, { backgroundColor: t.accent, opacity: busy ? 0.5 : 1 }]}>
          <Text style={{ color: t.accentText, fontWeight: '700' }}>Senden</Text>
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

const s = StyleSheet.create({
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, borderTopLeftRadius: 20, borderTopRightRadius: 20, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingBottom: 24, gap: 8 },
  handleArea: { alignItems: 'center', paddingVertical: 8, gap: 4 },
  handle: { width: 40, height: 5, borderRadius: 3 },
  messages: { maxHeight: 320 },
  bubble: { padding: 10, borderRadius: 12, maxWidth: '90%', fontSize: 15, overflow: 'hidden' },
  chips: { gap: 8 },
  chip: { borderWidth: 1, borderRadius: 16, paddingVertical: 6, paddingHorizontal: 12 },
  inputRow: { flexDirection: 'row', gap: 8 },
  input: { flex: 1, borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, minHeight: 44, fontSize: 16 },
  send: { borderRadius: 12, paddingHorizontal: 14, justifyContent: 'center' },
});
