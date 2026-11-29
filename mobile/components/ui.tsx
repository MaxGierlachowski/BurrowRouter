import { useEffect, useState, type ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View, type ViewStyle } from 'react-native';

import { useTheme } from '@/lib/theme';

export function Card({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  const t = useTheme();
  return <View style={[styles.card, { backgroundColor: t.card, borderColor: t.border }, style]}>{children}</View>;
}

export function Button({
  label,
  onPress,
  kind = 'primary',
  disabled,
}: {
  label: string;
  onPress: () => void;
  kind?: 'primary' | 'secondary' | 'danger';
  disabled?: boolean;
}) {
  const t = useTheme();
  const bg = kind === 'primary' ? t.accent : kind === 'danger' ? t.bad : t.card;
  const fg = kind === 'secondary' ? t.text : t.accentText;
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onPress}
      disabled={disabled}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: bg, borderColor: t.border, opacity: disabled ? 0.5 : pressed ? 0.8 : 1 },
      ]}
    >
      <Text style={[styles.buttonText, { color: fg }]}>{label}</Text>
    </Pressable>
  );
}

/** Loading state that never spins forever: after `slowAfterMs` it says so and offers a retry. */
export function Loading({ label, onRetry, slowAfterMs = 15000 }: { label: string; onRetry?: () => void; slowAfterMs?: number }) {
  const t = useTheme();
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), slowAfterMs);
    return () => clearTimeout(timer);
  }, [slowAfterMs]);
  return (
    <View style={styles.center}>
      <ActivityIndicator color={t.accent} />
      <Text style={[styles.muted, { color: t.muted }]}>{slow ? `${label} dauert ungewöhnlich lange.` : label}</Text>
      {slow && onRetry ? <Button label="Nochmal versuchen" kind="secondary" onPress={onRetry} /> : null}
    </View>
  );
}

export function ErrorBox({ message, onRetry, action }: { message: string; onRetry?: () => void; action?: ReactNode }) {
  const t = useTheme();
  return (
    <View style={[styles.errorBox, { backgroundColor: t.errorBg }]} accessibilityRole="alert">
      <Text style={{ color: t.text, fontSize: 16 }}>{message}</Text>
      <View style={styles.row}>
        {onRetry ? <Button label="Erneut versuchen" kind="secondary" onPress={onRetry} /> : null}
        {action}
      </View>
    </View>
  );
}

export function Banner({ text, tone = 'warn', children }: { text: string; tone?: 'warn' | 'error'; children?: ReactNode }) {
  const t = useTheme();
  return (
    <View style={[styles.banner, { backgroundColor: tone === 'warn' ? t.warnBg : t.errorBg }]}>
      <Text style={{ color: t.text, flex: 1 }}>{text}</Text>
      {children}
    </View>
  );
}

export const styles = StyleSheet.create({
  card: { borderRadius: 16, borderWidth: StyleSheet.hairlineWidth, padding: 16, gap: 8 },
  button: {
    borderRadius: 12,
    borderWidth: StyleSheet.hairlineWidth,
    paddingVertical: 12,
    paddingHorizontal: 16,
    alignItems: 'center',
    minHeight: 44,
    justifyContent: 'center',
  },
  buttonText: { fontSize: 16, fontWeight: '600' },
  center: { padding: 24, alignItems: 'center', gap: 12 },
  muted: { fontSize: 15 },
  errorBox: { borderRadius: 12, padding: 16, gap: 12 },
  row: { flexDirection: 'row', gap: 8, flexWrap: 'wrap' },
  banner: { flexDirection: 'row', alignItems: 'center', gap: 8, padding: 12, borderRadius: 12 },
});
