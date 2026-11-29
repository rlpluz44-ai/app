import { useEffect, useMemo, useRef, useState } from "react";
import * as Haptics from "expo-haptics";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { useRouter } from "expo-router";
import { Platform, Pressable, RefreshControl, ScrollView, Switch, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { apiGet, apiPost, apiPut } from "@/src/api";
import { AgonLogo } from "@/src/components/agon-logo";
import { CandleMonitor } from "@/src/components/candle-monitor";
import { useToast } from "@/src/components/toast";
import { Badge, Bar, Button, Card, Chip, SectionTitle, Sparkline, StatTile } from "@/src/components/ui";
import { AgentsRobot } from "@/src/components/agents-robot";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { AppConfig, BrokerStatus, Candle, Direction, Quote, Signal, Stats, Trade } from "@/src/types";
import { brTime, money, pct, price, signedMoney } from "@/src/utils/format";

const PAIR_LIST = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "EURJPY", "EURGBP"];

function tradeBadge(t: Trade): { label: string; kind: "success" | "error" | "warning" | "info" | "muted" } {
  if (t.status === "won") return { label: "WIN", kind: "success" };
  if (t.status === "lost") return { label: "LOSS", kind: "error" };
  if (t.status === "open") return { label: "ABERTA", kind: "info" };
  if (t.status === "draw") return { label: "EMPATE", kind: "muted" };
  return { label: "CONFERIR", kind: "warning" };
}

function scheduleState(cfg: AppConfig | undefined, brokerConnected: boolean): { open: boolean; label: string } {
  if (!cfg?.schedule_enabled) return { open: true, label: "24 horas" };
  const opts = { timeZone: "America/Sao_Paulo" } as const;
  const hm = new Date().toLocaleTimeString("pt-BR", { ...opts, hour: "2-digit", minute: "2-digit", hour12: false });
  const wd = new Date().toLocaleDateString("en-US", { ...opts, weekday: "short" });
  const weekend = wd.startsWith("Sat") || wd.startsWith("Sun");
  const weekendOtcEnabled = weekend && brokerConnected && cfg.pairs.some((pair) => pair.endsWith("-OTC"));
  if (weekend && !weekendOtcEnabled) return { open: false, label: "segunda 07:00" };
  if (cfg.schedule.some((w) => w.start <= hm && hm < w.end)) return { open: true, label: "agora" };
  const next = cfg.schedule.find((w) => w.start > hm);
  return { open: false, label: next ? `hoje às ${next.start}` : "segunda às 07:00" };
}

export default function PainelScreen() {
  const { colors } = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const qc = useQueryClient();
  const [manualPair, setManualPair] = useState<string>("EURUSD");
  const [chartPair, setChartPair] = useState<string>("EURUSD");

  const configQ = useQuery({ queryKey: ["config"], queryFn: () => apiGet<AppConfig>("/config") });
  const candlePair = configQ.data?.pairs.includes(chartPair) ? chartPair : configQ.data?.pairs[0] ?? chartPair;
  const candleTimeframe = configQ.data?.timeframe ?? "5m";
  const candlesQ = useQuery({
    queryKey: ["candles", candlePair, candleTimeframe],
    queryFn: () => apiGet<Candle[]>(`/market/candles?pair=${encodeURIComponent(candlePair)}&timeframe=${candleTimeframe}&limit=48`),
    refetchInterval: 10000,
  });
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

  const signalFeed = useMemo(
    () => (signalsQ.data ?? []).filter((s) => s.status === "pending" || s.status === "executed").slice(0, 8),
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

  const refreshing = statsQ.isRefetching || signalsQ.isRefetching || candlesQ.isRefetching;
  const onRefresh = () => {
    statsQ.refetch();
    signalsQ.refetch();
    candlesQ.refetch();
    quotesQ.refetch();
    brokerQ.refetch();
  };

  const selectedQuote = quotesQ.data?.[manualPair];
  const marketOpen = Object.values(quotesQ.data ?? {}).some((q) => q.fresh);
  const schedule = scheduleState(cfg, !!broker?.connected);
  const scheduleOpen = schedule.open;
  const scheduleLabel = schedule.open ? "agora" : schedule.label;
  const hasOtcPair = cfg?.pairs.some((pair) => pair.endsWith("-OTC")) ?? false;
  const engineLabel = !cfg?.auto_trade ? "PAUSADO" : scheduleOpen ? "MONITORANDO" : "FORA DA JANELA";
  const profitTarget = cfg?.daily_profit_target ?? 0;
  const targetProgress = profitTarget > 0
    ? Math.max(0, Math.min(1, (stats?.daily_pl ?? 0) / profitTarget))
    : 0;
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
          <AgonLogo />
          <View
            testID="broker-status-pill"
            style={[styles.connPill, { borderColor: broker?.connected ? colors.success : colors.border }]}
          >
            <View style={[styles.connDot, { backgroundColor: broker?.connected ? colors.success : colors.muted }]} />
            <Text style={styles.connText}>
              {broker?.connected ? `IQ Option · ${broker.mode === "REAL" ? "REAL" : "DEMO"}` : "Corretora desconectada"}
            </Text>
          </View>
        </View>

        {!marketOpen && quotesQ.data && (
          <View style={styles.closedBanner} testID="market-closed-banner">
            <MaterialDesignIcons name="information-outline" size={16} color={colors.warning} />
            <Text style={styles.closedText}>
              Mercado Forex fechado no fim de semana. {broker?.connected && hasOtcPair
                ? "O robô pode operar apenas pares OTC dentro do horário configurado."
                : "Para operar OTC, conecte a IQ Option e selecione ao menos um par OTC."}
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
              IQ Option desconectada — entradas automáticas pausadas. Toque para reconectar sua conta.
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

        {/* Conta e performance */}
        <Card style={styles.accountCard}>
          <View style={styles.accountTop}>
            <View style={{ flex: 1 }}>
              <Text style={styles.label}>{stats?.simulated === false ? "SALDO NA CORRETORA" : "BANCA SIMULADA"}</Text>
              <Text style={styles.bankValue} testID="bankroll-value">
                {money(stats?.balance)}
              </Text>
              <Text style={styles.accountCaption}>
                {broker?.connected ? `IQ Option · ${broker.mode === "REAL" ? "Conta real" : "Conta demo"}` : "Feed de mercado · simulação"}
              </Text>
            </View>
            <View style={[styles.engineStatus, { borderColor: cfg?.auto_trade && scheduleOpen ? colors.success : colors.border }]}>
              <View style={[styles.engineDot, { backgroundColor: cfg?.auto_trade && scheduleOpen ? colors.success : colors.warning }]} />
              <Text style={[styles.engineStatusText, { color: cfg?.auto_trade && scheduleOpen ? colors.success : colors.warning }]}>
                {engineLabel}
              </Text>
            </View>
          </View>

          <View style={styles.metricGrid}>
            <View style={styles.metricCell}>
              <Text style={styles.label}>P/L HOJE</Text>
              <Text
                style={[styles.metricValue, { color: (stats?.daily_pl ?? 0) >= 0 ? colors.success : colors.error }]}
                testID="daily-pl-value"
              >
                {signedMoney(stats?.daily_pl ?? 0)}
              </Text>
            </View>
            <View style={styles.metricCell}>
              <Text style={styles.label}>OPERAÇÕES ABERTAS</Text>
              <Text style={styles.metricValue}>{String(stats?.open_trades ?? 0)}</Text>
            </View>
            <View style={[styles.metricCell, styles.metricCellLast]}>
              <Text style={styles.label}>WIN RATE</Text>
              <Text style={styles.metricValue}>{pct(stats?.win_rate)}</Text>
            </View>
          </View>

          {profitTarget > 0 && (
            <View style={styles.targetBlock}>
              <View style={styles.targetHeader}>
                <Text style={styles.label}>META DIÁRIA</Text>
                <Text style={styles.targetValue}>
                  {money(stats?.daily_pl ?? 0)} <Text style={styles.targetMuted}>/ {money(profitTarget)}</Text>
                </Text>
              </View>
              <Bar value={targetProgress} color={colors.success} />
            </View>
          )}

          <Sparkline values={stats?.equity_curve ?? []} />
        </Card>

        {/* Robô: agentes trabalhando */}
        <SectionTitle title="Robô de agentes" />
        <AgentsRobot />

        {/* Controle do motor */}
        <Card style={styles.motorCard}>
          <View style={styles.motorHeader}>
            <View style={[styles.motorIcon, { backgroundColor: colors.brandTertiary }]}>
              <MaterialDesignIcons name="robot-outline" size={19} color={colors.brandPrimary} />
            </View>
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={styles.cardTitle} testID="auto-trade-title">Agon</Text>
              <Text style={styles.sub}>Seleciona o melhor sinal aprovado pelos filtros neurais</Text>
            </View>
            <Pressable
              testID="auto-trade-switch-hit"
              accessibilityRole="switch"
              accessibilityState={{ checked: !!cfg?.auto_trade }}
              onPress={() => updateConfig.mutate({ auto_trade: !cfg?.auto_trade })}
              style={styles.switchHit}
            >
              <Switch
                testID="auto-trade-switch"
                value={!!cfg?.auto_trade}
                onValueChange={(v) => updateConfig.mutate({ auto_trade: v })}
                trackColor={{ false: colors.surfaceTertiary, true: colors.success }}
                thumbColor="#FFFFFF"
                ios_backgroundColor={colors.surfaceTertiary}
              />
            </Pressable>
          </View>
          <View style={styles.motorDetails}>
            <View style={styles.detailItem}>
              <Text style={styles.detailLabel}>VELA</Text>
              <Text style={styles.detailValue}>{cfg?.timeframe ?? "1m"}</Text>
            </View>
            <View style={styles.detailDivider} />
            <View style={styles.detailItem}>
              <Text style={styles.detailLabel}>EXPIRAÇÃO</Text>
              <Text style={styles.detailValue}>{cfg?.expiry_minutes ?? 1} min</Text>
            </View>
            <View style={styles.detailDivider} />
            <View style={styles.detailItem}>
              <Text style={styles.detailLabel}>JANELA</Text>
              <Text style={styles.detailValue}>{cfg?.schedule_enabled ? "07:00–23:00" : "24h"}</Text>
            </View>
          </View>
        </Card>

        <SectionTitle title="Monitor de velas" />
        <Card>
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={{ gap: spacing.sm, paddingBottom: spacing.md }}
          >
            {(cfg?.pairs.length ? cfg.pairs : [candlePair]).map((pair) => (
              <Chip
                key={pair}
                testID={`candle-pair-${pair}`}
                label={pair}
                active={pair === candlePair}
                onPress={() => setChartPair(pair)}
              />
            ))}
          </ScrollView>
          <CandleMonitor
            pair={candlePair}
            timeframe={candleTimeframe}
            candles={candlesQ.data ?? []}
            signals={signalsQ.data ?? []}
            trades={stats?.recent_trades ?? []}
            updatedAt={candlesQ.dataUpdatedAt}
            loading={candlesQ.isLoading}
            error={candlesQ.error instanceof Error ? candlesQ.error.message : null}
          />
        </Card>

        <View style={styles.performanceTiles}>
          <StatTile label="WINS" value={String(stats?.wins ?? 0)} valueColor={colors.success} />
          <StatTile label="LOSSES" value={String(stats?.losses ?? 0)} valueColor={colors.error} />
          <StatTile label="TOTAL" value={String(stats?.total ?? 0)} />
        </View>

        {/* Sinais e execuções */}
        <SectionTitle
          title="Sinais e execuções"
          action={
            <Pressable testID="see-signals-button" onPress={() => router.push("/sinais")}>
              <Text style={styles.linkText}>Ver todos</Text>
            </Pressable>
          }
        />
        {signalFeed.length > 0 ? (
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={{ gap: spacing.md, paddingHorizontal: 2 }}
          >
            {signalFeed.map((s) => {
              const isCall = s.direction === "CALL";
              const executed = s.status === "executed";
              const executionLabel = s.broker === "iqoption"
                ? `ORDEM ACEITA · ${s.mode === "REAL" ? "REAL" : "DEMO"}`
                : s.broker === "simulated"
                  ? "ENTRADA SIMULADA"
                  : "ENTRADA EXECUTADA";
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
                  <Bar
                    value={executed ? 1 : s.confidence}
                    color={executed ? colors.success : isCall ? colors.success : colors.error}
                  />
                  <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
                    <Text style={[styles.tiny, executed && { color: colors.success }]}>
                      {executed ? executionLabel : `${pct(s.confidence)} confiança`}
                    </Text>
                    <Text style={styles.tiny}>{brTime(s.created_at)}</Text>
                  </View>
                  {executed && s.broker === "iqoption" && s.order_id ? (
                    <Text style={styles.tiny}>Ordem {s.order_id}</Text>
                  ) : null}
                </Pressable>
              );
            })}
          </ScrollView>
        ) : (
          <Card>
            <Text style={styles.empty}>Aguardando um novo sinal neural válido para a próxima entrada.</Text>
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
            Entrada de {money(cfg?.stake ?? 0)} com expiração de {cfg?.expiry_minutes ?? 1} min. Ajuste em Ajustes.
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
                      {brTime(t.opened_at)} · {t.broker === "iqoption" ? "IQ Option" : "simulado"}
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
  header: { flexDirection: "row", alignItems: "center", marginBottom: spacing.lg, gap: spacing.sm },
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
  accountCard: { borderColor: colors.border, padding: spacing.lg },
  accountTop: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  accountCaption: { color: colors.muted, fontSize: 11, marginTop: spacing.xs },
  engineStatus: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    borderWidth: 1,
    borderRadius: radius.pill,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  engineDot: { width: 7, height: 7, borderRadius: 4 },
  engineStatusText: { fontSize: 10, fontWeight: "800" },
  metricGrid: {
    flexDirection: "row",
    marginTop: spacing.lg,
    paddingTop: spacing.md,
    borderTopWidth: 1,
    borderTopColor: colors.divider,
  },
  metricCell: { flex: 1, minWidth: 0, paddingRight: spacing.sm },
  metricCellLast: { paddingRight: 0, alignItems: "flex-end" },
  metricValue: { color: colors.onSurface, fontSize: 14, fontWeight: "800", marginTop: 6 },
  targetBlock: { marginTop: spacing.lg, gap: spacing.sm },
  targetHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  targetValue: { color: colors.success, fontSize: 12, fontWeight: "800" },
  targetMuted: { color: colors.muted, fontWeight: "600" },
  motorCard: { marginTop: spacing.md, borderColor: colors.border },
  motorHeader: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  motorIcon: { width: 40, height: 40, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
  motorDetails: {
    flexDirection: "row",
    alignItems: "center",
    marginTop: spacing.md,
    paddingTop: spacing.md,
    borderTopWidth: 1,
    borderTopColor: colors.divider,
  },
  detailItem: { flex: 1, minWidth: 0, gap: 4 },
  detailLabel: { color: colors.muted, fontSize: 9, fontWeight: "700" },
  detailValue: { color: colors.onSurfaceSecondary, fontSize: 11, fontWeight: "700" },
  detailDivider: { width: 1, height: 26, backgroundColor: colors.divider, marginHorizontal: spacing.sm },
  performanceTiles: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.md },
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
