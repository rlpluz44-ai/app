import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import { Animated, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { makeStyles, radius, spacing, useTheme } from "@/src/theme";

type ToastKind = "success" | "error" | "info";

interface ToastState {
  id: number;
  msg: string;
  kind: ToastKind;
}

const ToastContext = createContext<{ show: (msg: string, kind?: ToastKind) => void }>({
  show: () => {},
});

export function useToast() {
  return useContext(ToastContext);
}

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toast, setToast] = useState<ToastState | null>(null);
  const [opacity] = useState(() => new Animated.Value(0));
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();
  const styles = useStyles();

  const show = useCallback(
    (msg: string, kind: ToastKind = "info") => {
      setToast({ id: Date.now(), msg, kind });
      opacity.setValue(0);
      Animated.timing(opacity, { toValue: 1, duration: 180, useNativeDriver: true }).start();
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        Animated.timing(opacity, { toValue: 0, duration: 220, useNativeDriver: true }).start();
      }, 3000);
    },
    [opacity],
  );

  const value = useMemo(() => ({ show }), [show]);

  const dotColor =
    toast?.kind === "success"
      ? colors.success
      : toast?.kind === "error"
        ? colors.error
        : colors.info;

  return (
    <ToastContext.Provider value={value}>
      {children}
      {toast && (
        <Animated.View pointerEvents="none" style={[styles.toast, { top: insets.top + 8, opacity }]} testID="toast">
          <View style={[styles.dot, { backgroundColor: dotColor }]} />
          <Text style={styles.text} numberOfLines={3}>
            {toast.msg}
          </Text>
        </Animated.View>
      )}
    </ToastContext.Provider>
  );
}

const useStyles = makeStyles((colors) => ({
  toast: {
    position: "absolute",
    left: spacing.lg,
    right: spacing.lg,
    backgroundColor: colors.surfaceTertiary,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    padding: spacing.md,
  },
  dot: { width: 8, height: 8, borderRadius: 4 },
  text: { color: colors.onSurface, fontSize: 13, fontWeight: "600", flex: 1 },
}));
