// Design tokens — Dark-First Utility (obsidiana #0C0F14 + ember #E05A2B).
// App dark-first: os dois esquemas compartilham a mesma paleta obsidiana, então
// o app renderiza igual em qualquer dispositivo.
//
// Styling: build the sheet with makeStyles so colors and layout live together:
//   const useStyles = makeStyles((colors) => ({
//     card: { backgroundColor: colors.surfaceSecondary, padding: 16 },
//     title: { color: colors.onSurfaceSecondary, fontSize: 16 },
//   }));
// For color props that are not styles (icon color, placeholderTextColor,
// ActivityIndicator) read useTheme().colors inside the component.

import { useMemo } from "react";
import {
  Appearance,
  StyleSheet,
  useColorScheme,
  type ImageStyle,
  type TextStyle,
  type ViewStyle,
} from "react-native";

export type ColorScheme = "light" | "dark";

const dark = {
  // Surfaces: backgrounds, from the screen down to small fills.
  surface: "#0C0F14",
  onSurface: "#F0F2F5",
  surfaceSecondary: "#141820",
  onSurfaceSecondary: "#C5CBD3",
  surfaceTertiary: "#1C222D",
  onSurfaceTertiary: "#8F98A8",
  surfaceInverse: "#FFFFFF",
  onSurfaceInverse: "#0C0F14",

  // Brand: warm ember identity.
  brand: "#E05A2B",
  onBrand: "#FFFFFF",
  brandPrimary: "#E05A2B",
  onBrandPrimary: "#FFFFFF",
  brandSecondary: "#C74B1F",
  onBrandSecondary: "#FFFFFF",
  brandTertiary: "rgba(224, 90, 43, 0.15)",
  onBrandTertiary: "#E05A2B",

  // Status: semantic only.
  success: "#10B981",
  onSuccess: "#FFFFFF",
  successSoft: "rgba(16, 185, 129, 0.15)",
  warning: "#F59E0B",
  onWarning: "#0C0F14",
  warningSoft: "rgba(245, 158, 11, 0.15)",
  error: "#EF4444",
  onError: "#FFFFFF",
  errorSoft: "rgba(239, 68, 68, 0.15)",
  info: "#3B82F6",
  onInfo: "#FFFFFF",
  infoSoft: "rgba(59, 130, 246, 0.15)",

  // Lines
  border: "#222B38",
  borderStrong: "#E05A2B",
  divider: "#19212D",
  muted: "#7A8599",
};

export type ThemeColors = typeof dark;

export const defaultScheme = "dark" satisfies ColorScheme;

export const themes: { light: ThemeColors; dark?: ThemeColors } = { light: dark, dark };

export function setColorScheme(scheme: ColorScheme | null) {
  Appearance.setColorScheme?.(scheme ?? "unspecified");
}

setColorScheme?.(themes.dark ? null : defaultScheme);

export function useTheme(): { scheme: ColorScheme; colors: ThemeColors } {
  const system = useColorScheme();
  const scheme: ColorScheme = (system === "light" || system === "dark") && themes[system] ? system : defaultScheme;
  return { scheme, colors: themes[scheme] ?? themes.light };
}

type NamedStyles<T> = { [Key in keyof T]: ViewStyle | TextStyle | ImageStyle };

export function makeStyles<T extends NamedStyles<T>>(factory: (colors: ThemeColors) => T): () => T {
  return function useStyles(): T {
    const { colors } = useTheme();
    return useMemo(() => StyleSheet.create(factory(colors)), [colors]);
  };
}

// Spacing tokens from design_guidelines.json (8pt grid).
export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32, xxxl: 48 } as const;

// Radius tokens from design_guidelines.json.
export const radius = { sm: 6, md: 12, lg: 20, pill: 999 } as const;
