import React from "react";
import { ActivityIndicator, Pressable, Text, View, type StyleProp, type ViewStyle } from "react-native";

import { makeStyles, radius, spacing, useTheme, type ThemeColors } from "@/src/theme";

export function Card({ children, style }: { children: React.ReactNode; style?: StyleProp<ViewStyle> }) {
  const styles = useStyles();
  return <View style={[styles.card, style]}>{children}</View>;
}

export function SectionTitle({ title, action }: { title: string; action?: React.ReactNode }) {
  const styles = useStyles();
  return (
    <View style={styles.sectionRow}>
      <Text style={styles.sectionTitle}>{title}</Text>
      {action}
    </View>
  );
}

type ButtonVariant = "primary" | "call" | "put" | "ghost";

export function Button({
  title,
  onPress,
  variant = "primary",
  loading,
  disabled,
  testID,
  style,
}: {
  title: string;
  onPress: () => void;
  variant?: ButtonVariant;
  loading?: boolean;
  disabled?: boolean;
  testID?: string;
  style?: StyleProp<ViewStyle>;
}) {
  const { colors } = useTheme();
  const styles = useStyles();
  const bg =
    variant === "primary"
      ? colors.brandPrimary
      : variant === "call"
        ? colors.success
        : variant === "put"
          ? colors.error
          : colors.surfaceTertiary;
  const fg = variant === "ghost" ? colors.onSurface : colors.onBrandPrimary;
  return (
    <Pressable
      testID={testID}
      disabled={disabled || loading}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: bg },
        disabled && { opacity: 0.4 },
        pressed && !disabled && { opacity: 0.85 },
        style,
      ]}
    >
      {loading ? (
        <ActivityIndicator color={fg} size="small" />
      ) : (
        <Text style={[styles.buttonText, { color: fg }]}>{title}</Text>
      )}
    </Pressable>
  );
}

export function Chip({
  label,
  active,
  onPress,
  testID,
}: {
  label: string;
  active?: boolean;
  onPress: () => void;
  testID?: string;
}) {
  const { colors } = useTheme();
  const styles = useStyles();
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      style={[
        styles.chip,
        {
          borderColor: active ? colors.brandPrimary : colors.border,
          backgroundColor: active ? colors.brandTertiary : "transparent",
        },
      ]}
    >
      <Text style={[styles.chipText, { color: active ? colors.onBrandTertiary : colors.onSurfaceTertiary }]}>
        {label}
      </Text>
    </Pressable>
  );
}

export function Bar({ value, color }: { value: number; color?: string }) {
  const { colors } = useTheme();
  const styles = useStyles();
  const width = `${Math.min(100, Math.max(2, Math.round(value * 100)))}%` as `${number}%`;
  return (
    <View style={styles.barTrack}>
      <View style={[styles.barFill, { width, backgroundColor: color ?? colors.brandPrimary }]} />
    </View>
  );
}

export function StatTile({
  label,
  value,
  valueColor,
  testID,
}: {
  label: string;
  value: string;
  valueColor?: string;
  testID?: string;
}) {
  const styles = useStyles();
  return (
    <View style={styles.statTile} testID={testID}>
      <Text style={styles.statLabel}>{label}</Text>
      <Text style={[styles.statValue, valueColor ? { color: valueColor } : null]}>{value}</Text>
    </View>
  );
}

export function Badge({ label, kind }: { label: string; kind: "success" | "error" | "warning" | "info" | "muted" }) {
  const { colors } = useTheme();
  const styles = useStyles();
  const map: Record<string, [string, string]> = {
    success: [colors.successSoft, colors.success],
    error: [colors.errorSoft, colors.error],
    warning: [colors.warningSoft, colors.warning],
    info: [colors.infoSoft, colors.info],
    muted: [colors.surfaceTertiary, colors.onSurfaceTertiary],
  };
  const [bg, fg] = map[kind];
  return (
    <View style={[styles.badge, { backgroundColor: bg }]}>
      <Text style={[styles.badgeText, { color: fg }]}>{label}</Text>
    </View>
  );
}

export function Sparkline({ values, height = 28 }: { values: number[]; height?: number }) {
  const { colors } = useTheme();
  if (!values || values.length < 2) return null;
  const max = Math.max(...values, 0.0001);
  const min = Math.min(...values, 0);
  const range = max - min || 1;
  return (
    <View style={{ flexDirection: "row", alignItems: "flex-end", gap: 2, height, marginTop: spacing.md }}>
      {values.slice(-24).map((v, i) => (
        <View
          key={i}
          style={{
            flex: 1,
            height: Math.max(3, ((v - min) / range) * height),
            backgroundColor: v >= 0 ? colors.success : colors.error,
            opacity: 0.75,
            borderRadius: 2,
          }}
        />
      ))}
    </View>
  );
}

const useStyles = makeStyles((colors: ThemeColors) => ({
  card: {
    backgroundColor: colors.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing.lg,
  },
  sectionRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: spacing.lg,
    marginTop: spacing.xl,
    marginBottom: spacing.md,
  },
  sectionTitle: { color: colors.muted, fontSize: 12, fontWeight: "700", letterSpacing: 1.2, textTransform: "uppercase" },
  button: {
    height: 48,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: spacing.lg,
  },
  buttonText: { fontSize: 15, fontWeight: "700" },
  chip: {
    height: 36,
    borderRadius: radius.pill,
    borderWidth: 1,
    paddingHorizontal: 16,
    alignItems: "center",
    justifyContent: "center",
    flexShrink: 0,
  },
  chipText: { fontSize: 13, fontWeight: "600" },
  barTrack: { height: 6, borderRadius: radius.pill, backgroundColor: colors.surfaceTertiary, overflow: "hidden" },
  barFill: { height: 6, borderRadius: radius.pill },
  statTile: {
    flex: 1,
    backgroundColor: colors.surfaceTertiary,
    borderRadius: radius.md,
    padding: spacing.md,
    gap: 2,
  },
  statLabel: { color: colors.muted, fontSize: 10, fontWeight: "700", letterSpacing: 0.8 },
  statValue: { color: colors.onSurface, fontSize: 15, fontWeight: "800" },
  badge: { borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 3, alignSelf: "flex-start" },
  badgeText: { fontSize: 10, fontWeight: "800", letterSpacing: 0.6 },
}));
