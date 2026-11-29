import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { Text, View } from "react-native";
import Animated, {
  Easing,
  cancelAnimation,
  useAnimatedStyle,
  useSharedValue,
  withRepeat,
  withSequence,
  withTiming,
} from "react-native-reanimated";

import { apiGet } from "@/src/api";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { AgentsStatus } from "@/src/types";
import { brTime, parseUtc } from "@/src/utils/format";

const SHORT: Record<string, string> = {
  retracao: "Retração",
  tendencia: "Tendência",
  momentum: "Momentum",
  bandas: "Bandas",
  pano_seta: "Pano+Seta",
  neural: "Neural",
  volatilidade: "Volatil.",
};

type Phase = "scanning" | "voting" | "found";

/** Robô com os agentes trabalhando: radar girando enquanto rastreiam, votação na
 *  abertura da vela e destaque quando a oportunidade é encontrada e a entrada sai. */
export function AgentsRobot() {
  const { colors } = useTheme();
  const styles = useStyles();
  const agentsQ = useQuery({
    queryKey: ["agents"],
    queryFn: () => apiGet<AgentsStatus>("/agents"),
    refetchInterval: 5000,
  });
  const data = agentsQ.data;

  const [nowMs, setNowMs] = useState(Date.now());
  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 250);
    return () => clearInterval(id);
  }, []);

  // relógio da corretora: horário recebido + tempo decorrido desde a resposta
  const brokerTime = data ? data.broker_time + (nowMs - agentsQ.dataUpdatedAt) / 1000 : nowMs / 1000;
  const tfSec = (parseInt(data?.timeframe ?? "5", 10) || 5) * 60;
  const intoCandle = brokerTime % tfSec;
  const nextIn = Math.ceil(tfSec - intoCandle);
  const windowSec = data?.entry_window_seconds ?? 12;

  const bestPair = useMemo(
    () => data?.scan.pairs.find((p) => p.pair === data.scan.best) ?? null,
    [data?.scan],
  );
  const scanAgeS = data?.scan.at ? brokerTime - parseUtc(data.scan.at) / 1000 : Infinity;
  const phase: Phase =
    bestPair && scanAgeS < 90 ? "found" : intoCandle < windowSec ? "voting" : "scanning";

  // animações
  const spin = useSharedValue(0);
  const pulse = useSharedValue(1);
  useEffect(() => {
    cancelAnimation(spin);
    cancelAnimation(pulse);
    spin.value = 0;
    spin.value = withRepeat(
      withTiming(1, { duration: phase === "voting" ? 700 : 2200, easing: Easing.linear }),
      -1,
    );
    pulse.value = withRepeat(
      withSequence(
        withTiming(phase === "found" ? 1.25 : 1.12, { duration: 600 }),
        withTiming(1, { duration: 600 }),
      ),
      -1,
    );
  }, [phase, spin, pulse]);
  const ringStyle = useAnimatedStyle(() => ({ transform: [{ rotate: `${spin.value * 360}deg` }] }));
  const haloStyle = useAnimatedStyle(() => ({
    transform: [{ scale: pulse.value }],
    opacity: 1.4 - pulse.value,
  }));

  // destaque sequencial dos agentes enquanto rastreiam
  const agents = data?.agents ?? [];
  const activeIdx = agents.length ? Math.floor(nowMs / (phase === "voting" ? 180 : 450)) % agents.length : -1;
  const accent = phase === "found" ? colors.success : colors.brandPrimary;
  const pairsCount = data?.scan.pairs.length || 0;
  const fmtClock = brTime(brokerTime * 1000, true);
  const dots = ".".repeat(1 + (Math.floor(nowMs / 400) % 3));

  const title =
    phase === "found"
      ? "Oportunidade encontrada!"
      : phase === "voting"
        ? `Vela aberta — agentes votando${dots}`
        : `Agentes rastreando ${pairsCount || "os"} pares${dots}`;
  const subtitle =
    phase === "found" && bestPair
      ? `ENTRADA ${bestPair.direction === "CALL" ? "COMPRA" : "VENDA"} · ${bestPair.pair}`
      : phase === "voting"
        ? "analisando a vela que acabou de fechar em todos os pares"
        : data?.scan.note ?? "aguardando a primeira vela";

  return (
    <View style={[styles.box, { borderColor: accent }]} testID="agents-robot">
      <View style={styles.top}>
        <View style={styles.robotWrap}>
          <Animated.View style={[styles.halo, { backgroundColor: accent }, haloStyle]} />
          <Animated.View style={[styles.ring, { borderTopColor: accent, borderRightColor: accent }, ringStyle]} />
          <MaterialDesignIcons
            name={phase === "found" ? "robot-excited" : "robot"}
            size={30}
            color={accent}
          />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[styles.title, { color: phase === "found" ? colors.success : colors.onSurface }]} testID="agents-robot-title">
            {title}
          </Text>
          <Text
            style={[
              styles.subtitle,
              phase === "found" && {
                color: bestPair?.direction === "CALL" ? colors.success : colors.error,
                fontWeight: "800",
              },
            ]}
            numberOfLines={2}
            testID="agents-robot-subtitle"
          >
            {subtitle}
          </Text>
        </View>
      </View>

      <View style={styles.chips}>
        {agents.map((a, i) => {
          const vote = bestPair?.agentes?.find((v) => v.id === a.id)?.voto;
          const agreed = phase === "found" && vote === bestPair?.direction;
          const lit = phase === "found" ? agreed || (a.id === "volatilidade" && vote === "OK") : i === activeIdx;
          return (
            <View
              key={a.id}
              testID={`robot-agent-${a.id}`}
              style={[
                styles.chip,
                {
                  borderColor: lit ? accent : colors.border,
                  backgroundColor: lit ? (phase === "found" ? colors.successSoft : colors.brandTertiary) : "transparent",
                },
              ]}
            >
              <View style={[styles.dot, { backgroundColor: lit ? accent : colors.muted }]} />
              <Text style={[styles.chipText, { color: lit ? colors.onSurface : colors.muted }]}>{SHORT[a.id] ?? a.nome}</Text>
            </View>
          );
        })}
      </View>

      <View style={styles.footer}>
        <Text style={styles.footerText} testID="broker-clock">
          {data?.clock_source === "IQ Option" ? "Horário da corretora" : "Horário"} {fmtClock}
        </Text>
        <Text style={[styles.footerText, { color: phase === "voting" ? accent : colors.muted }]} testID="robot-next-candle">
          {phase === "voting" ? `janela de entrada: ${Math.max(0, Math.ceil(windowSec - intoCandle))}s` : `próxima vela em ${nextIn}s`}
        </Text>
      </View>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: {
    backgroundColor: colors.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    padding: spacing.lg,
    gap: spacing.md,
  },
  top: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  robotWrap: { width: 60, height: 60, alignItems: "center", justifyContent: "center" },
  halo: { position: "absolute", width: 52, height: 52, borderRadius: 26 },
  ring: {
    position: "absolute",
    width: 60,
    height: 60,
    borderRadius: 30,
    borderWidth: 2,
    borderColor: "transparent",
  },
  title: { fontSize: 15, fontWeight: "800" },
  subtitle: { color: colors.onSurfaceTertiary, fontSize: 12, marginTop: 2, lineHeight: 17 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  chip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    borderWidth: 1,
    borderRadius: radius.pill,
    paddingHorizontal: 8,
    paddingVertical: 4,
  },
  dot: { width: 6, height: 6, borderRadius: 3 },
  chipText: { fontSize: 11, fontWeight: "700" },
  footer: { flexDirection: "row", justifyContent: "space-between", gap: spacing.sm },
  footerText: { color: colors.muted, fontSize: 11, fontWeight: "600" },
}));
