import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { FlatList, RefreshControl, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { apiGet, apiPost } from "@/src/api";
import { useToast } from "@/src/components/toast";
import { Badge, Bar, Button, Card, Chip } from "@/src/components/ui";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { AppConfig, Signal, Trade } from "@/src/types";
import { brTime, money, pct, price } from "@/src/utils/format";

type FilterKey = "todos" | "alta" | "executadas" | (string & {});

export default function SinaisScreen() {
  const { colors } = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();
  const [filter, setFilter] = useState<FilterKey>("todos");

  const configQ = useQuery({ queryKey: ["config"], queryFn: () => apiGet<AppConfig>("/config") });
  const signalsQ = useQuery({
    queryKey: ["signals"],
    queryFn: () => apiGet<Signal[]>("/signals?limit=100"),
    refetchInterval: 8000,
  });
  const tradesQ = useQuery({
    queryKey: ["trades", "open", "iqoption"],
    queryFn: () => apiGet<Trade[]>("/trades?limit=300&status=open&broker=iqoption"),
    refetchInterval: 8000,
  });

  const execMut = useMutation({
    mutationFn: (signal_id: string) => apiPost<{ trade_id: string; broker: string }>(`/signals/${signal_id}/execute`),
    onSuccess: (r) => {
      toast.show(r.broker === "iqoption" ? "Entrada enviada à IQ Option" : "Entrada simulada aberta", "success");
      qc.invalidateQueries({ queryKey: ["signals"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
      qc.invalidateQueries({ queryKey: ["trades"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const operatedPairs = useMemo(() => configQ.data?.pairs ?? [], [configQ.data?.pairs]);
  const chips = useMemo(() => {
    return [
      { key: "todos" as FilterKey, label: "Todos" },
      { key: "alta" as FilterKey, label: "Aprovados" },
      ...operatedPairs.map((p) => ({ key: p as FilterKey, label: p })),
      { key: "executadas" as FilterKey, label: "Executadas" },
    ];
  }, [operatedPairs]);

  const filtered = useMemo(() => {
    const all = signalsQ.data ?? [];
    if (filter === "alta") return all.filter(
      (s) => s.indicators?.origem === "AGON · RETRAÇÃO" || s.confidence >= (configQ.data?.min_confidence ?? 0.65),
    );
    if (filter === "executadas") return all.filter((s) => s.status === "executed");
    if (filter === "todos") return all;
    return all.filter((s) => s.pair === filter);
  }, [signalsQ.data, filter, configQ.data?.min_confidence]);

  const activeBrokerTrades = tradesQ.data ?? [];

  const statusBadge = (s: Signal) => {
    if (s.status === "pending") return { label: "AGUARDANDO", kind: "warning" as const };
    if (s.status === "executed") return { label: "EXECUTADA", kind: "info" as const };
    if (s.status === "no_trade") return { label: "FORA DOS LIMITES", kind: "muted" as const };
    if (s.status === "failed") return { label: "FALHA NA ENTRADA", kind: "error" as const };
    return { label: "EXPIRADO", kind: "muted" as const };
  };

  return (
    <View style={styles.screen}>
      <View style={{ paddingTop: insets.top + spacing.md, paddingHorizontal: spacing.lg, paddingBottom: spacing.sm }}>
        <Text style={styles.title}>Sinais neurais</Text>
        <Text style={styles.subtitle}>Sinais do Agon e análises de mercado em tempo real</Text>
      </View>

      {/* Filtros — chrome fixo, nunca dentro da lista */}
      <View style={styles.chipRow}>
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={{ paddingHorizontal: spacing.lg, gap: spacing.sm, alignItems: "center" }}
        >
          {chips.map((c) => (
            <Chip
              key={c.key}
              testID={`filter-chip-${c.key}`}
              label={c.label}
              active={filter === c.key}
              onPress={() => setFilter(c.key)}
            />
          ))}
        </ScrollView>
      </View>

      <FlatList
        data={filtered}
        keyExtractor={(s) => s.signal_id}
        ListHeaderComponent={
          <View style={{ gap: spacing.sm, marginBottom: spacing.sm }}>
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={styles.sectionTitle}>Operações abertas na IQ Option</Text>
              <Badge label={`${activeBrokerTrades.length} ABERTAS`} kind={activeBrokerTrades.length ? "info" : "muted"} />
            </View>
            {activeBrokerTrades.length === 0 ? (
              <Card>
                <Text style={styles.empty}>
                  {tradesQ.isLoading ? "Consultando operações..." : "Nenhuma operação aberta registrada na IQ Option."}
                </Text>
              </Card>
            ) : (
              activeBrokerTrades.map((trade) => (
                <Card key={trade.trade_id}>
                  <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start" }}>
                    <View>
                      <Text style={styles.pairName}>{trade.pair}</Text>
                      <Text style={styles.tiny}>
                        {trade.direction === "CALL" ? "COMPRA" : "VENDA"} · {trade.mode} · ordem {trade.order_id ?? "--"}
                      </Text>
                    </View>
                    <Text style={styles.amount}>{money(trade.amount)}</Text>
                  </View>
                  <Text style={[styles.tiny, { marginTop: spacing.sm }]}>
                    Aberta {brTime(trade.opened_at)} · expira {brTime(trade.expires_at)}
                  </Text>
                </Card>
              ))
            )}
          </View>
        }
        contentContainerStyle={{
          paddingHorizontal: spacing.lg,
          paddingBottom: (usesNativeTabs ? insets.bottom : 0) + spacing.xl,
          gap: spacing.md,
        }}
        ListEmptyComponent={
          <Card>
            <Text style={styles.empty}>
              {signalsQ.isLoading
                ? "Analisando pares Forex com rede neural..."
                : "Nenhum sinal neural de alta acurácia no momento. Aguardando oscilação de mercado."}
            </Text>
          </Card>
        }
        refreshControl={
          <RefreshControl
            refreshing={signalsQ.isRefetching}
            onRefresh={() => {
              void signalsQ.refetch();
            }}
            tintColor={colors.brandPrimary}
          />
        }
        renderItem={({ item }) => {
          const isCall = item.direction === "CALL";
          const badge = statusBadge(item);
          const ind = item.indicators ?? {};
          const macd = typeof ind.macd_hist === "number" ? ind.macd_hist.toFixed(5) : "--";
          return (
            <Card>
              <View style={{ flexDirection: "row", alignItems: "flex-start", justifyContent: "space-between" }}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.pairName}>{item.pair}</Text>
                  <Text style={styles.tiny}>
                    {brTime(item.created_at)} · preço {price(item.price)}
                  </Text>
                </View>
                <View
                  style={[
                    styles.dirBadge,
                    { backgroundColor: isCall ? colors.successSoft : colors.errorSoft },
                  ]}
                >
                  <MaterialDesignIcons
                    name={isCall ? "arrow-up-bold" : "arrow-down-bold"}
                    size={16}
                    color={isCall ? colors.success : colors.error}
                  />
                  <Text style={[styles.dirText, { color: isCall ? colors.success : colors.error }]}>
                    {isCall ? "COMPRA" : "VENDA"}
                  </Text>
                </View>
              </View>

              <View style={{ marginTop: spacing.md, gap: 6 }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
                  <Text style={styles.tiny}>
                    {ind.origem === "AGON · RETRAÇÃO" ? "Padrão Agon confirmado" : "Confiança da IA"}
                  </Text>
                  <Text style={[styles.confText, { color: isCall ? colors.success : colors.error }]} testID={`signal-confidence-${item.pair}`}>
                    {ind.origem === "AGON · RETRAÇÃO" ? "30–70%" : pct(item.confidence)}
                  </Text>
                </View>
                <Bar
                  value={ind.origem === "AGON · RETRAÇÃO" ? 1 : item.confidence}
                  color={isCall ? colors.success : colors.error}
                />
              </View>

              <View style={styles.tagRow}>
                <Text style={styles.tag}>RSI {ind.rsi ?? "--"}</Text>
                <Text style={styles.tag}>MACD {macd}</Text>
                <Text style={styles.tag}>ESTO {ind.stoch_k ?? "--"}</Text>
                <Text style={styles.tag}>EMA {ind.ema_trend ?? "--"}</Text>
                <Text style={styles.tag}>Vela {ind.corpo_vela ?? "--"}</Text>
                {ind.confluencia ? <Text style={styles.tag}>Confluência {ind.confluencia}</Text> : null}
              </View>

              <View style={styles.cardFooter}>
                <Badge label={badge.label} kind={badge.kind} />
                {item.status === "pending" && (
                  <Button
                    title="Executar"
                    testID={`execute-signal-${item.signal_id}`}
                    loading={execMut.isPending && execMut.variables === item.signal_id}
                    onPress={() => execMut.mutate(item.signal_id)}
                    style={{ height: 44, paddingHorizontal: spacing.lg }}
                  />
                )}
                {ind.acerto_hist ? <Text style={styles.tiny}>Acerto no teste {ind.acerto_hist}%</Text> : null}
              </View>
              {item.error ? <Text style={[styles.tiny, { color: colors.error, marginTop: spacing.sm }]}>{item.error}</Text> : null}
            </Card>
          );
        }}
      />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.surface },
  title: { color: colors.onSurface, fontSize: 22, fontWeight: "900" },
  subtitle: { color: colors.muted, fontSize: 12, marginTop: 2 },
  chipRow: { height: 56, justifyContent: "center" },
  empty: { color: colors.onSurfaceTertiary, fontSize: 13, lineHeight: 19 },
  pairName: { color: colors.onSurface, fontSize: 16, fontWeight: "800" },
  sectionTitle: { color: colors.onSurface, fontSize: 14, fontWeight: "800" },
  amount: { color: colors.onSurface, fontSize: 14, fontWeight: "800" },
  tiny: { color: colors.muted, fontSize: 11 },
  confText: { fontSize: 14, fontWeight: "900" },
  dirBadge: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    borderRadius: radius.pill,
    paddingHorizontal: 10,
    paddingVertical: 4,
  },
  dirText: { fontSize: 11, fontWeight: "800" },
  tagRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginTop: spacing.md },
  tag: {
    color: colors.onSurfaceTertiary,
    fontSize: 10,
    fontWeight: "700",
    backgroundColor: colors.surfaceTertiary,
    borderRadius: radius.pill,
    paddingHorizontal: 8,
    paddingVertical: 3,
    overflow: "hidden",
  },
  cardFooter: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginTop: spacing.md,
  },
}));
