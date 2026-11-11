import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import dayjs from "dayjs";
import { RefreshControl, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { apiGet, apiPost } from "@/src/api";
import { useToast } from "@/src/components/toast";
import { Bar, Button, Card, SectionTitle, StatTile } from "@/src/components/ui";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { NeuralStatus, Stats } from "@/src/types";
import { pct } from "@/src/utils/format";

export default function IAScreen() {
  const { colors } = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();

  const neuralQ = useQuery({
    queryKey: ["neural"],
    queryFn: () => apiGet<NeuralStatus>("/neural/status"),
    refetchInterval: (query) => (query.state.data?.training ? 8000 : 45000),
  });
  const statsQ = useQuery({ queryKey: ["stats"], queryFn: () => apiGet<Stats>("/stats"), refetchInterval: 15000 });

  const trainMut = useMutation({
    mutationFn: () => apiPost<{ started: boolean; message: string }>("/neural/train"),
    onSuccess: () => {
      toast.show("Treinamento da rede neural iniciado", "info");
      qc.invalidateQueries({ queryKey: ["neural"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const models = neuralQ.data?.models ?? [];
  const training = neuralQ.data?.training ?? false;
  const stats = statsQ.data;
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
        refreshControl={
          <RefreshControl
            refreshing={neuralQ.isRefetching}
            onRefresh={() => neuralQ.refetch()}
            tintColor={colors.brandPrimary}
          />
        }
      >
        <Text style={styles.title}>Rede neural</Text>
        <Text style={styles.subtitle}>Sistema de IA treinado com indicadores técnicos</Text>

        <Card style={{ marginTop: spacing.lg }}>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={[styles.brainBox, { backgroundColor: training ? colors.brandTertiary : colors.infoSoft }]}>
              <MaterialDesignIcons name="brain" size={26} color={training ? colors.brandPrimary : colors.info} />
            </View>
            <View style={{ flex: 1, paddingLeft: spacing.md }}>
              <Text style={styles.cardTitle} testID="neural-status-title">
                {training ? "Treinando modelo..." : models.length ? "Modelo ativo" : "Sem modelo treinado"}
              </Text>
              <Text style={styles.sub} testID="neural-progress-text">
                {training
                  ? (neuralQ.data?.progress ?? "preparando dados...")
                  : models.length
                    ? `${models.length} par(es) monitorado(s) pela IA`
                    : "Toque em treinar para analisar o histórico de cada par"}
              </Text>
            </View>
          </View>
          <Button
            title="Treinar agora"
            testID="train-neural-button"
            loading={trainMut.isPending}
            disabled={training}
            onPress={() => trainMut.mutate()}
            style={{ marginTop: spacing.md }}
          />
        </Card>

        <SectionTitle title="Acurácia por par" />
        {models.length === 0 && !training ? (
          <Card>
            <Text style={styles.empty}>Nenhum modelo treinado ainda. Toque em Treinar agora para começar.</Text>
          </Card>
        ) : (
          models.map((m) => {
            const sel = m.selective_accuracy ?? 0;
            const active = sel >= 0.56;
            const color = active ? colors.success : colors.warning;
            return (
              <Card key={m.key} style={{ marginBottom: spacing.md }}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.pairName} testID={`model-accuracy-${m.pair}`}>
                      {m.pair} · {m.timeframe}
                    </Text>
                    <Text style={[styles.tiny, { marginTop: 2, color }]}>
                      {active ? "OPERANDO · acerto comprovado" : "EM ESPERA · acerto insuficiente"}
                    </Text>
                  </View>
                  <View style={{ alignItems: "flex-end" }}>
                    <Text style={[styles.accText, { color }]} testID={`model-selective-${m.pair}`}>
                      {sel ? pct(sel, 1) : "--"}
                    </Text>
                    <Text style={[styles.tiny, { marginTop: 0 }]}>acerto filtrado</Text>
                  </View>
                </View>
                <View style={{ marginTop: spacing.sm }}>
                  <Bar value={sel} color={color} />
                </View>
                <Text style={styles.tiny}>
                  Sem filtro: {pct(m.accuracy, 1)} · confiança mín. {pct(m.threshold ?? 0.55)} ·{" "}
                  {m.selective_samples ?? 0} entradas testadas · treinado em {dayjs(m.trained_at).format("DD/MM HH:mm")}
                </Text>
              </Card>
            );
          })
        )}

        <SectionTitle title="Desempenho das entradas" />
        <Card>
          <View style={{ flexDirection: "row", gap: spacing.sm }}>
            <StatTile label="WIN RATE" value={pct(stats?.win_rate)} testID="ia-win-rate" />
            <StatTile label="WINS" value={String(stats?.wins ?? 0)} valueColor={colors.success} />
            <StatTile label="LOSSES" value={String(stats?.losses ?? 0)} valueColor={colors.error} />
          </View>
          <Text style={styles.tiny}>
            {stats?.total ? `${stats.total} entradas liquidadas até agora` : "Nenhuma entrada liquidada ainda"}
          </Text>
        </Card>

        <SectionTitle title="Como funciona" />
        <Card>
          <Text style={styles.body}>
            A rede neural analisa o histórico de cada par e aprende padrões entre os indicadores técnicos para prever a
            direção das próximas 3 velas:
          </Text>
          <View style={{ marginTop: spacing.md, gap: spacing.sm }}>
            {[
              "3 modelos votando juntos: rede neural, gradient boosting e regressão logística",
              "RSI, MACD, EMA 9/21/50, Bollinger, ATR, Estocástico e ADX",
              "Confirmação de tendência no tempo gráfico de 15 minutos",
              "Confiança mínima calibrada por par em dados que a IA nunca viu",
              "Só opera pares com acerto filtrado ≥ 56% (o equilíbrio com payout de 85% é ~54%)",
            ].map((line) => (
              <View key={line} style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
                <MaterialDesignIcons name="flash-outline" size={13} color={colors.brandPrimary} />
                <Text style={styles.body}>{line}</Text>
              </View>
            ))}
          </View>
          <Text style={styles.disclaimer}>
            Desempenho passado não garante resultados futuros. Opere com responsabilidade.
          </Text>
        </Card>
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.surface },
  title: { color: colors.onSurface, fontSize: 22, fontWeight: "900" },
  subtitle: { color: colors.muted, fontSize: 12, marginTop: 2 },
  brainBox: { width: 48, height: 48, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
  cardTitle: { color: colors.onSurface, fontSize: 15, fontWeight: "700" },
  sub: { color: colors.onSurfaceTertiary, fontSize: 12, marginTop: 2, lineHeight: 17 },
  empty: { color: colors.onSurfaceTertiary, fontSize: 13, lineHeight: 19 },
  pairName: { color: colors.onSurface, fontSize: 15, fontWeight: "800" },
  accText: { fontSize: 18, fontWeight: "900" },
  tiny: { color: colors.muted, fontSize: 11, marginTop: spacing.sm },
  body: { color: colors.onSurfaceSecondary, fontSize: 13, lineHeight: 19, flex: 1 },
  disclaimer: { color: colors.muted, fontSize: 11, marginTop: spacing.md, lineHeight: 16 },
}));
