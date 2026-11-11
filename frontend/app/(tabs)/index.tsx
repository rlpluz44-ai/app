import { useEffect, useMemo, useRef, useState } from "react";
import * as Haptics from "expo-haptics";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { useRouter } from "expo-router";
import dayjs from "dayjs";
import { Platform, Pressable, RefreshControl, ScrollView, Switch, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { apiGet, apiPost, apiPut } from "@/src/api";
import { useToast } from "@/src/components/toast";
import { Badge, Bar, Button, Card, Chip, SectionTitle, Sparkline, StatTile } from "@/src/components/ui";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { AppConfig, BrokerStatus, Direction, Quote, Signal, Stats, Trade } from "@/src/types";
import { money, pct, price, signedMoney } from "@/src/utils/format";

const PAIR_LIST = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "EURJPY", "EURGBP"];

function tradeBadge(t: Trade): { label: string; kind: "success" | "error" | "warning" | "info" | "muted" } {
  if (t.status === "won") return { label: "WIN", kind: "success" };
  if (t.status === "lost") return { label: "LOSS", kind: "error" };
  if (t.status === "open") return { label: "ABERTA", kind: "info" };
  if (t.status === "draw") return { label: "EMPATE", kind: "muted" };
  return { label: "CONFERIR", kind: "warning" };
}

function scheduleState(cfg: AppConfig | undefined): { open: boolean; label: string } {
  if (!cfg?.schedule_enabled) return { open: true, label: "24 horas" };
  const opts = { timeZone: "America/Sao_Paulo" } as const;
  const hm = new Date().toLocaleTimeString("pt-BR", { ...opts, hour: "2-digit", minute: "2-digit", hour12: false });
  const wd = new Date().toLocaleDateString("en-US", { ...opts, weekday: "short" });
  const weekend = wd.startsWith("Sat") || wd.startsWith("Sun");
  if (weekend) return { open: false, label: "segunda 09:00" };
  if (cfg.schedule.some((w) => w.start <= hm && hm < w.end)) return { open: true, label: "agora" };
  const next = cfg.schedule.find((w) => w.start > hm);
  return { open: false, label: next ? `hoje às ${next.start}` : "segunda às 09:00" };
}

export default function PainelScreen() {
  const { colors } = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const qc = useQueryClient();
  const [manualPair, setManualPair] = useState<string>("EURUSD");

  const configQ = useQuery({ queryKey: ["config"], queryFn: () => apiGet<AppConfig>("/config") });
  const statsQ = useQuery({ queryKey: ["stats"], queryFn: () => apiGet<Stats>("/stats"), refetchInterval: 10000 });
  const signalsQ = useQuery({
    queryKey: ["signals"],
    queryFn: () => apiGet<Signal[]>("/signals?limit=30"),
    refetchInterval: 8000,
  });
  const brokerQ = useQuery({
    queryKey: ["broker"],
    queryFn: () => apiGet<BrokerStatus>("/broker/status"),
    refetchInterval: 15000,
  });
  const quotesQ = useQuery({
    queryKey: ["quotes"],
    queryFn: () => apiGet<Record<string, Quote>>("/market/quotes"),
    refetchInterval: 30000,
  });

  const cfg = configQ.data;
  const stats = statsQ.data;
  const broker = brokerQ.data;

  // Alerta quando a IA abre uma nova entrada automática
  const seenTrades = useRef<Set<string> | null>(null);
  useEffect(() => {
    const recent = stats?.recent_trades ?? [];
    if (seenTrades.current === null) {
      seenTrades.current = new Set(recent.map((t) => t.trade_id));
      return;
    }
    const fresh = recent.filter((t) => !seenTrades.current!.has(t.trade_id) && t.signal_id && t.status === "open");
    recent.forEach((t) => seenTrades.current!.add(t.trade_id));
    if (fresh.length) {
      const t = fresh[0];
      toast.show(
        `IA abriu entrada: ${t.pair} ${t.direction === "CALL" ? "COMPRA" : "VENDA"} · ${money(t.amount)}`,
        "success",
      );
      if (Platform.OS !== "web") {
        Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
      }
    }
  }, [stats?.recent_trades, toast]);

  const pending = useMemo(
    () => (signalsQ.data ?? []).filter((s) => s.status === "pending").slice(0, 8),
    [signalsQ.data],
  );

  const updateConfig = useMutation({
    mutationFn: (patch: Partial<AppConfig>) => apiPut<AppConfig>("/config", patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["config"] }),
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const manualTrade = useMutation({
    mutationFn: (p: { pair: string; direction: Direction }) =>
      apiPost<{ trade_id: string; broker: string }>("/trades/manual", p),
    onSuccess: (r) => {
      toast.show(r.broker === "iqoption" ? "Entrada enviada à IQ Option" : "Entrada simulada aberta", "success");
      qc.invalidateQueries({ queryKey: ["stats"] });
      qc.invalidateQueries({ queryKey: ["signals"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const refreshing = statsQ.isRefetching || signalsQ.isRefetching;
  const onRefresh = () => {
    statsQ.refetch();
    signalsQ.refetch();
    quotesQ.refetch();
    brokerQ.refetch();
  };

  const selectedQuote = quotesQ.data?.[manualPair];
  const marketOpen = Object.values(quotesQ.data ?? {}).some((q) => q.fresh);
  const schedule = scheduleState(cfg);
  const scheduleOpen = schedule.open;
  const scheduleLabel = schedule.open ? "agora" : schedule.label;
  const bottomPad = (usesNativeTabs ? insets.bottom : 0) + spacing.xxxl;

  return (
    <View style={styles.screen}>
      <ScrollView
        contentContainerStyle={{
          paddingTop: insets.top + spacing.md,
          paddingBottom: bottomPad,
          paddingHorizontal: spacing.lg,
        }}
        showsVerticalScrollIndicator={false}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={colors.brandPrimary} />}
      >
        {/* Cabeçalho */}
        <View style={styles.header}>
          <View style={{ flex: 1 }}>
            <Text style={styles.brandTitle}>
              NEUROTRADE <Text style={{ color: colors.brandPrimary }}>AI</Text>
            </Text>
            <Text style={styles.headerSub}>Trading automático com IA · Forex</Text>
          </View>
          <View
            testID="broker-status-pill"
            style={[styles.connPill, { borderColor: broker?.connected ? colors.success : colors.border }]}
          >
            <View style={[styles.connDot, { backgroundColor: broker?.connected ? colors.success : colors.muted }]} />
            <Text style={styles.connText}>
              {broker?.connected ? `IQ Option · ${broker.mode === "REAL" ? "REAL" : "DEMO"}` : "Modo simulado"}
            </Text>
          </View>
        </View>

        {!marketOpen && quotesQ.data && (
          <View style={styles.closedBanner} testID="market-closed-banner">
            <MaterialDesignIcons name="information-outline" size={16} color={colors.warning} />
            <Text style={styles.closedText}>
              Mercado forex fechado (fim de semana). As entradas automáticas retomam quando o mercado abrir.
            </Text>
          </View>
        )}
        {stats && cfg && stats.daily_pl <= -Math.abs(cfg.max_daily_loss) && (
          <View style={[styles.closedBanner, { backgroundColor: colors.errorSoft }]} testID="risk-limit-banner">
            <MaterialDesignIcons name="shield-check-outline" size={16} color={colors.error} />
            <Text style={[styles.closedText, { color: colors.error }]}>
              Limite de perda diária atingido ({money(cfg.max_daily_loss)}). Entradas automáticas pausadas até amanhã
              para proteger a banca.
            </Text>
          </View>
        )}

        {broker && !broker.connected && broker.email && (
          <Pressable
            testID="reconnect-banner"
            onPress={() => router.push("/ajustes")}
            style={[styles.closedBanner, { backgroundColor: colors.infoSoft }]}
          >
            <MaterialDesignIcons name="information-outline" size={16} color={colors.info} />
            <Text style={[styles.closedText, { color: colors.info }]}>
              IQ Option desconectada — entradas em modo simulado. Toque para reconectar sua conta.
            </Text>
          </Pressable>
        )}
        {stats && cfg && cfg.daily_profit_target > 0 && stats.daily_pl >= cfg.daily_profit_target && (
          <View style={[styles.closedBanner, { backgroundColor: colors.successSoft }]} testID="profit-target-banner">
            <MaterialDesignIcons name="trophy-outline" size={16} color={colors.success} />
            <Text style={[styles.closedText, { color: colors.success }]}>
              Meta de lucro diário atingida ({money(cfg.daily_profit_target)}). Entradas automáticas pausadas até amanhã.
            </Text>
          </View>
        )}
        {marketOpen && !scheduleOpen && cfg && (
          <View style={styles.closedBanner} testID="schedule-banner">
            <MaterialDesignIcons name="clock-outline" size={16} color={colors.warning} />
            <Text style={styles.closedText}>
              Fora do horário de operação · a IA envia entradas {scheduleLabel}.
            </Text>
          </View>
        )}

        {/* Banca */}
        <Card>
          <View style={styles.bankRow}>
            <View style={{ flex: 1 }}>
              <Text style={styles.label}>{stats?.simulated === false ? "BANCA" : "BANCA (SIMULADA)"}</Text>
              <Text style={styles.bankValue} testID="bankroll-value">
                {money(stats?.balance)}
              </Text>
            </View>
            <View style={{ alignItems: "flex-end", gap: 2 }}>
              <Text
                style={[styles.plValue, { color: (stats?.daily_pl ?? 0) >= 0 ? colors.success : colors.error }]}
                testID="daily-pl-value"
              >
                {signedMoney(stats?.daily_pl ?? 0)}
              </Text>
              <Text style={styles.label}>P/L HOJE</Text>
            </View>
          </View>
          <Sparkline values={stats?.equity_curve ?? []} />
          <View style={{ flexDirection: "row", gap: spacing.sm, marginTop: spacing.md }}>
            <StatTile label="WIN RATE" value={pct(stats?.win_rate)} testID="win-rate-tile" />
            <StatTile label="RESULTADO" value={`${stats?.wins ?? 0}W / ${stats?.losses ?? 0}L`} />
            <StatTile label="ABERTAS" value={String(stats?.open_trades ?? 0)} />
          </View>
        </Card>

        {/* Execução automática */}
        <Card style={{ marginTop: spacing.md }}>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={{ flex: 1, paddingRight: spacing.md }}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
                <MaterialDesignIcons name="robot" size={18} color={colors.brandPrimary} />
                <Text style={styles.cardTitle} testID="auto-trade-title">
                  Execução automática
                </Text>
              </View>
              <Text style={styles.sub}>
                A IA envia entradas à corretora ao detectar {Math.round((cfg?.min_confidence ?? 0.62) * 100)}% de
                confiança
              </Text>
            </View>
            <View style={styles.switchHit}>
            <Switch
              testID="auto-trade-switch"
              value={!!cfg?.auto_trade}
              onValueChange={(v) => updateConfig.mutate({ auto_trade: v })}
              trackColor={{ false: colors.surfaceTertiary, true: colors.success }}
              thumbColor="#FFFFFF"
              ios_backgroundColor={colors.surfaceTertiary}
            />
            </View>
          </View>
        </Card>

        {/* Sinais ativos */}
        <SectionTitle
          title="Sinais ativos"
          action={
            <Pressable testID="see-signals-button" onPress={() => router.push("/sinais")}>
              <Text style={styles.linkText}>Ver todos</Text>
            </Pressable>
          }
        />
        {pending.length > 0 ? (
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={{ gap: spacing.md, paddingHorizontal: 2 }}
          >
            {pending.map((s) => {
              const isCall = s.direction === "CALL";
              return (
                <Pressable
                  key={s.signal_id}
                  testID={`active-signal-${s.pair}`}
                  onPress={() => router.push("/sinais")}
                  style={styles.miniCard}
                >
                  <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                    <Text style={styles.pairName}>{s.pair}</Text>
                    <MaterialDesignIcons
                      name={isCall ? "arrow-up-bold" : "arrow-down-bold"}
                      size={16}
                      color={isCall ? colors.success : colors.error}
                    />
                  </View>
                  <Bar value={s.confidence} color={isCall ? colors.success : colors.error} />
                  <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
                    <Text style={styles.tiny}>{pct(s.confidence)} confiança</Text>
                    <Text style={styles.tiny}>{dayjs(s.created_at).format("HH:mm")}</Text>
                  </View>
                </Pressable>
              );
            })}
          </ScrollView>
        ) : (
          <Card>
            <Text style={styles.empty}>
              Nenhum sinal neural ativo no momento. A rede está aguardando oscilação de mercado.
            </Text>
          </Card>
        )}

        {/* Entrada manual */}
        <SectionTitle title="Entrada manual" />
        <Card>
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={{ gap: spacing.sm, paddingVertical: 2 }}
          >
            {PAIR_LIST.map((p) => (
              <Chip
                key={p}
                testID={`manual-pair-${p}`}
                label={p}
                active={manualPair === p}
                onPress={() => setManualPair(p)}
              />
            ))}
          </ScrollView>
          {selectedQuote?.price != null && (
            <Text style={styles.tiny}>
              {manualPair} {price(selectedQuote.price)} ·{" "}
              <Text style={{ color: (selectedQuote.change_pct ?? 0) >= 0 ? colors.success : colors.error }}>
                {(selectedQuote.change_pct ?? 0) >= 0 ? "+" : ""}
                {(selectedQuote.change_pct ?? 0).toFixed(2)}%
              </Text>
            </Text>
          )}
          <View style={{ flexDirection: "row", gap: spacing.sm, marginTop: spacing.md }}>
            <Button
              title="COMPRA"
              variant="call"
              testID="manual-call-button"
              loading={manualTrade.isPending && manualTrade.variables?.direction === "CALL"}
              onPress={() => manualTrade.mutate({ pair: manualPair, direction: "CALL" })}
              style={{ flex: 1 }}
            />
            <Button
              title="VENDA"
              variant="put"
              testID="manual-put-button"
              loading={manualTrade.isPending && manualTrade.variables?.direction === "PUT"}
              onPress={() => manualTrade.mutate({ pair: manualPair, direction: "PUT" })}
              style={{ flex: 1 }}
            />
          </View>
          <Text style={styles.hint}>
            Entrada de {money(cfg?.stake ?? 0)} com expiração de {cfg?.expiry_minutes ?? 5} min. Ajuste em Ajustes.
          </Text>
        </Card>

        {/* Últimas entradas */}
        <SectionTitle title="Últimas entradas" />
        <Card>
          {stats?.recent_trades?.length ? (
            stats.recent_trades.map((t) => {
              const badge = tradeBadge(t);
              return (
                <View key={t.trade_id} style={styles.tradeRow} testID={`recent-trade-${t.pair}`}>
                  <MaterialDesignIcons
                    name={t.direction === "CALL" ? "arrow-up-bold" : "arrow-down-bold"}
                    size={16}
                    color={t.direction === "CALL" ? colors.success : colors.error}
                  />
                  <View style={{ flex: 1 }}>
                    <Text style={styles.rowTitle}>
                      {t.pair} · {money(t.amount)}
                    </Text>
                    <Text style={styles.tiny}>
                      {dayjs(t.opened_at).format("HH:mm")} · {t.broker === "iqoption" ? "IQ Option" : "simulado"}
                    </Text>
                  </View>
                  <View style={{ alignItems: "flex-end", gap: 2 }}>
                    <Text
                      style={[
                        styles.rowValue,
                        { color: (t.profit ?? 0) >= 0 ? colors.success : colors.error },
                      ]}
                    >
                      {t.status === "open" ? "..." : signedMoney(t.profit)}
                    </Text>
                    <Badge label={badge.label} kind={badge.kind} />
                  </View>
                </View>
              );
            })
          ) : (
            <Text style={styles.empty}>Nenhuma operação realizada hoje. Suas entradas aparecerão aqui.</Text>
          )}
        </Card>
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.surface },
  header: { flexDirection: "row", alignItems: "flex-start", marginBottom: spacing.lg, gap: spacing.sm },
  brandTitle: { color: colors.onSurface, fontSize: 24, fontWeight: "900", letterSpacing: 0.5 },
  headerSub: { color: colors.muted, fontSize: 12, marginTop: 2 },
  connPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    borderWidth: 1,
    borderRadius: radius.pill,
    paddingHorizontal: 10,
    paddingVertical: 5,
    flexShrink: 1,
    marginTop: 4,
  },
  connDot: { width: 7, height: 7, borderRadius: 4 },
  connText: { color: colors.onSurfaceSecondary, fontSize: 11, fontWeight: "600" },
  switchHit: { minWidth: 52, minHeight: 44, alignItems: "center", justifyContent: "center" },
  closedBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    backgroundColor: colors.warningSoft,
    borderRadius: radius.md,
    padding: spacing.md,
    marginBottom: spacing.md,
  },
  closedText: { color: colors.warning, fontSize: 12, fontWeight: "600", flex: 1, lineHeight: 17 },
  label: { color: colors.muted, fontSize: 10, fontWeight: "700", letterSpacing: 1 },
  bankValue: { color: colors.onSurface, fontSize: 32, fontWeight: "900", marginTop: 2 },
  plValue: { fontSize: 18, fontWeight: "800" },
  cardTitle: { color: colors.onSurface, fontSize: 15, fontWeight: "700" },
  sub: { color: colors.onSurfaceTertiary, fontSize: 12, marginTop: 4, lineHeight: 17 },
  linkText: { color: colors.brandPrimary, fontSize: 13, fontWeight: "700" },
  miniCard: {
    width: 148,
    backgroundColor: colors.surfaceSecondary,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.md,
    gap: spacing.sm,
  },
  pairName: { color: colors.onSurface, fontSize: 14, fontWeight: "800" },
  tiny: { color: colors.muted, fontSize: 11 },
  hint: { color: colors.muted, fontSize: 11, marginTop: spacing.md, lineHeight: 16 },
  empty: { color: colors.onSurfaceTertiary, fontSize: 13, lineHeight: 19 },
  tradeRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.sm,
    borderBottomWidth: 1,
    borderBottomColor: colors.divider,
  },
  rowTitle: { color: colors.onSurface, fontSize: 13, fontWeight: "700" },
  rowValue: { fontSize: 13, fontWeight: "800" },
  dirBadge: { flexDirection: "row", alignItems: "center", gap: 4, borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4 },
  dirText: { fontSize: 11, fontWeight: "800" },
}));
