import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { Fragment, useRef, type ComponentRef } from "react";
import { ScrollView, Text, View } from "react-native";

import { makeStyles, spacing, useTheme } from "@/src/theme";
import type { Candle, Signal, Trade } from "@/src/types";
import { price } from "@/src/utils/format";

type CandleMonitorProps = {
  pair: string;
  timeframe: string;
  candles: Candle[];
  signals: Signal[];
  trades: Trade[];
  updatedAt: number;
  loading: boolean;
  error: string | null;
};

type EntryMarker = {
  key: string;
  timestamp: string;
  value: number;
  direction: "CALL" | "PUT";
  kind: "signal" | "trade";
  source: "script" | "other";
  label: string;
};

const CHART_HEIGHT = 170;
const BAR_STEP = 18;
const BRASILIA_TIME_ZONE = "America/Sao_Paulo";

function formatBrasiliaTime(timestamp: string | number, withSeconds = false) {
  return new Intl.DateTimeFormat("pt-BR", {
    timeZone: BRASILIA_TIME_ZONE,
    hour: "2-digit",
    minute: "2-digit",
    ...(withSeconds ? { second: "2-digit" } : {}),
    hour12: false,
  }).format(new Date(timestamp));
}

export function CandleMonitor({ pair, timeframe, candles, signals, trades, updatedAt, loading, error }: CandleMonitorProps) {
  const { colors } = useTheme();
  const styles = useStyles();
  const chartScrollRef = useRef<ComponentRef<typeof ScrollView>>(null);
  const visible = candles.slice(-36);
  const lows = visible.map((candle) => candle.low);
  const highs = visible.map((candle) => candle.high);
  const rawMin = lows.length ? Math.min(...lows) : 0;
  const rawMax = highs.length ? Math.max(...highs) : 1;
  const padding = (rawMax - rawMin || Math.abs(rawMax) * 0.001 || 0.001) * 0.1;
  const min = rawMin - padding;
  const max = rawMax + padding;
  const range = max - min || 1;
  const y = (value: number) => CHART_HEIGHT - ((value - min) / range) * CHART_HEIGHT;
  const intervalMs = Number.parseInt(timeframe, 10) * 60_000 || 300_000;

  const entryMarkers: EntryMarker[] = [
    ...trades
      .filter((trade) => trade.pair === pair && trade.entry_price != null)
      .map((trade) => ({
        key: trade.trade_id,
        timestamp: trade.opened_at,
        value: trade.entry_price as number,
        direction: trade.direction,
        kind: "trade" as const,
        source: "other" as const,
        label: "Entrada",
      })),
    ...signals
      .filter((signal) =>
        signal.pair === pair &&
        (signal.status === "pending" ||
          (signal.status === "executed" && !trades.some(
            (trade) => trade.signal_id === signal.signal_id && trade.entry_price != null,
          ))),
      )
      .map((signal) => {
        const isScriptSignal = signal.indicators.origem === "SCRIPT PANO+SETA ROXA";
        return {
          key: signal.signal_id,
          timestamp: signal.candle_at ?? signal.created_at,
          value: signal.price,
          direction: signal.direction,
          kind: "signal" as const,
          source: isScriptSignal ? "script" as const : "other" as const,
          label: isScriptSignal ? "SCRIPT" : signal.status === "pending" ? "Sinal" : "Executada",
        };
      }),
  ].sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp));

  const plottedMarkers = entryMarkers.flatMap((marker) => {
    const timestamp = Date.parse(marker.timestamp);
    if (!Number.isFinite(timestamp) || !visible.length) return [];
    let nearestIndex = -1;
    let nearestDistance = Number.POSITIVE_INFINITY;
    visible.forEach((candle, index) => {
      const distance = Math.abs(Date.parse(candle.time) - timestamp);
      if (distance < nearestDistance) {
        nearestDistance = distance;
        nearestIndex = index;
      }
    });
    if (nearestIndex < 0 || nearestDistance > intervalMs * 2) return [];
    return [{ ...marker, index: nearestIndex }];
  });

  return (
    <View>
      <View style={styles.chartHeader}>
        <View>
          <Text style={styles.chartPair}>{pair}</Text>
          <Text style={styles.chartCaption}>{timeframe} · {visible.length} velas · horário BRT</Text>
        </View>
        {visible.length > 0 && (
          <View style={{ alignItems: "flex-end" }}>
            <Text style={styles.lastPrice}>{price(visible[visible.length - 1].close)}</Text>
            <Text style={styles.chartCaption}>BRT {formatBrasiliaTime(visible[visible.length - 1].time)} · Mín {price(rawMin)}</Text>
          </View>
        )}
      </View>

      {visible.length > 0 ? (
        <ScrollView
          ref={chartScrollRef}
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={styles.chartScroll}
          onContentSizeChange={() => chartScrollRef.current?.scrollToEnd({ animated: false })}
        >
          <View style={[styles.chart, { width: visible.length * BAR_STEP }]} testID="candle-chart">
            {[0.25, 0.5, 0.75].map((position) => (
              <View key={position} style={[styles.gridLine, { top: CHART_HEIGHT * position }]} />
            ))}
            {visible.map((candle, index) => {
              const bullish = candle.close >= candle.open;
              const candleColor = bullish ? colors.success : colors.error;
              const bodyTop = Math.min(y(candle.open), y(candle.close));
              const bodyHeight = Math.max(2, Math.abs(y(candle.open) - y(candle.close)));
              const x = index * BAR_STEP + BAR_STEP / 2;
              return (
                <Fragment key={candle.time}>
                  <View
                    style={[
                      styles.wick,
                      { left: x, top: y(candle.high), height: Math.max(1, y(candle.low) - y(candle.high)), backgroundColor: candleColor },
                    ]}
                  />
                  <View
                    style={[
                      styles.candleBody,
                      { left: x - 3, top: bodyTop, height: bodyHeight, backgroundColor: candleColor },
                    ]}
                  />
                </Fragment>
              );
            })}
            {plottedMarkers.map((marker) => {
              const markerColor = marker.direction === "CALL" ? colors.success : colors.error;
              const markerBorder = marker.source === "script" ? "#8A2BE2" : markerColor;
              return (
                <View
                  key={marker.key}
                  testID={`entry-marker-${marker.key}`}
                  style={[
                    styles.entryMarker,
                    { left: marker.index * BAR_STEP + 1, top: Math.max(0, Math.min(CHART_HEIGHT - 18, y(marker.value) - 9)), backgroundColor: colors.surface, borderColor: markerBorder },
                  ]}
                >
                  <MaterialDesignIcons
                    name={marker.direction === "CALL" ? "arrow-up-bold" : "arrow-down-bold"}
                    size={12}
                    color={markerBorder}
                  />
                </View>
              );
            })}
          </View>
        </ScrollView>
      ) : (
        <View style={styles.emptyChart}>
          <Text style={styles.emptyText}>
            {loading ? "Carregando velas..." : error ?? "Sem velas disponíveis para este par."}
          </Text>
        </View>
      )}

      <View style={styles.legend}>
        <View style={styles.legendItem}>
          <View style={[styles.legendDot, { backgroundColor: colors.success }]} />
          <Text style={styles.chartCaption}>Compra</Text>
        </View>
        <View style={styles.legendItem}>
          <View style={[styles.legendDot, { backgroundColor: colors.error }]} />
          <Text style={styles.chartCaption}>Venda</Text>
        </View>
        <View style={styles.legendItem}>
          <View style={[styles.legendDot, { backgroundColor: "#8A2BE2" }]} />
          <Text style={styles.chartCaption}>Script</Text>
        </View>
        <Text style={[styles.chartCaption, { marginLeft: "auto" }]}>
          {plottedMarkers.filter((marker) => marker.kind === "trade").length} entradas · {plottedMarkers.filter((marker) => marker.kind === "signal").length} sinais
        </Text>
      </View>
      <Text style={styles.updateTime}>
        ATUALIZAÇÃO 10s · BRT {updatedAt ? formatBrasiliaTime(updatedAt, true) : "--:--:--"}
      </Text>

      <View style={styles.entryList}>
        {entryMarkers.slice(0, 4).map((marker) => (
          <View key={marker.key} style={styles.entryRow}>
            <MaterialDesignIcons
              name={marker.direction === "CALL" ? "arrow-up-bold" : "arrow-down-bold"}
              size={14}
              color={marker.direction === "CALL" ? colors.success : colors.error}
            />
            <Text style={styles.entryName}>{marker.label} {marker.direction === "CALL" ? "COMPRA" : "VENDA"}</Text>
            <Text style={styles.entryTime}>{formatBrasiliaTime(marker.timestamp)}</Text>
            <Text style={styles.entryPrice}>{price(marker.value)}</Text>
          </View>
        ))}
        {entryMarkers.length === 0 && (
          <Text style={styles.emptyEntries}>Nenhuma entrada ou sinal recente neste par.</Text>
        )}
      </View>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  chartHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, marginBottom: spacing.md },
  chartPair: { color: colors.onSurface, fontSize: 14, fontWeight: "800" },
  chartCaption: { color: colors.muted, fontSize: 10 },
  lastPrice: { color: colors.onSurface, fontSize: 13, fontWeight: "700" },
  chartScroll: { minWidth: "100%" },
  chart: { height: CHART_HEIGHT, position: "relative", overflow: "hidden", backgroundColor: colors.surfaceSecondary, borderRadius: 4 },
  gridLine: { position: "absolute", left: 0, right: 0, height: 1, backgroundColor: colors.divider },
  wick: { position: "absolute", width: 1 },
  candleBody: { position: "absolute", width: 6, borderRadius: 1 },
  entryMarker: { position: "absolute", width: 17, height: 17, borderWidth: 1, borderRadius: 9, alignItems: "center", justifyContent: "center", zIndex: 2 },
  emptyChart: { height: CHART_HEIGHT, backgroundColor: colors.surfaceSecondary, alignItems: "center", justifyContent: "center", padding: spacing.md },
  emptyText: { color: colors.muted, fontSize: 12, textAlign: "center" },
  legend: { flexDirection: "row", alignItems: "center", gap: spacing.md, marginTop: spacing.sm },
  updateTime: { color: colors.muted, fontSize: 9, marginTop: spacing.sm },
  legendItem: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  legendDot: { width: 7, height: 7, borderRadius: 4 },
  entryList: { marginTop: spacing.md, borderTopWidth: 1, borderTopColor: colors.divider },
  entryRow: { minHeight: 34, flexDirection: "row", alignItems: "center", gap: spacing.sm, borderBottomWidth: 1, borderBottomColor: colors.divider },
  entryName: { flex: 1, color: colors.onSurfaceSecondary, fontSize: 10, fontWeight: "700" },
  entryTime: { color: colors.muted, fontSize: 10 },
  entryPrice: { color: colors.onSurface, fontSize: 10, fontWeight: "700", minWidth: 62, textAlign: "right" },
  emptyEntries: { color: colors.muted, fontSize: 11, paddingVertical: spacing.md },
}));
