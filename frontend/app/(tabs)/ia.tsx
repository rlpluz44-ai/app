import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { Animated, Easing, RefreshControl, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { apiGet, apiPost } from "@/src/api";
import { useToast } from "@/src/components/toast";
import { Badge, Bar, Button, Card, SectionTitle, StatTile } from "@/src/components/ui";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { NeuralScanStatus, AppConfig, BrokerStatus, NeuralStatus, Stats } from "@/src/types";
import { brTime, pct } from "@/src/utils/format";
import { NeuralRobot } from "@/src/components/neural-robot";

const MIN_VALIDATION_SAMPLES = 20;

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
  const configQ = useQuery({ queryKey: ["config"], queryFn: () => apiGet<AppConfig>("/config") });
  const brokerQ = useQuery({
    queryKey: ["broker"],
    queryFn: () => apiGet<BrokerStatus>("/broker/status"),
    refetchInterval: 15000,
  });
  const statsQ = useQuery({ queryKey: ["stats"], queryFn: () => apiGet<Stats>("/stats"), refetchInterval: 15000 });
  const neuralScanQ = useQuery({
    queryKey: ["neural-scan"],
    queryFn: () => apiGet<NeuralScanStatus>("/neural/scan"),
    refetchInterval: 10000,
  });

  const trainMut = useMutation({
    mutationFn: () => apiPost<{ started: boolean; message: string }>("/neural/train"),
    onSuccess: () => {
      toast.show("Treinamento da rede neural iniciado", "info");
      qc.invalidateQueries({ queryKey: ["neural"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const models = (neuralQ.data?.models ?? []).filter((model) => model.timeframe === "1m");
  const training = neuralQ.data?.training ?? false;
  const stats = statsQ.data;
  const cfg = configQ.data;
  const broker = brokerQ.data;
  const configuredPairs = cfg?.pairs ?? [];
  const bottomPad = (usesNativeTabs ? insets.bottom : 0) + spacing.xxxl;
  const [brainMotion] = useState(() => new Animated.Value(0));

  useEffect(() => {
    if (!training && models.length === 0) return;
    const motion = Animated.loop(
      Animated.sequence([
        Animated.timing(brainMotion, {
          toValue: 1,
          duration: 1100,
          easing: Easing.inOut(Easing.quad),
          useNativeDriver: true,
        }),
        Animated.timing(brainMotion, {
          toValue: 0,
          duration: 1100,
          easing: Easing.inOut(Easing.quad),
          useNativeDriver: true,
        }),
      ]),
    );
    motion.start();
    return () => motion.stop();
  }, [brainMotion, models.length, training]);

  const brainScale = brainMotion.interpolate({ inputRange: [0, 1], outputRange: [0.96, 1.06] });
  const brainTilt = brainMotion.interpolate({ inputRange: [0, 1], outputRange: ["-3deg", "3deg"] });
  const pulseScale = brainMotion.interpolate({ inputRange: [0, 1], outputRange: [0.82, 1.35] });
  const pulseOpacity = brainMotion.interpolate({ inputRange: [0, 1], outputRange: [0.3, 0] });
  const approvedCount = models.filter(
    (m) => (m.selective_samples ?? 0) >= MIN_VALIDATION_SAMPLES && (m.selective_accuracy ?? 0) >= 0.56,
  ).length;
  const validatedModels = models.filter((m) => (m.selective_samples ?? 0) >= MIN_VALIDATION_SAMPLES);
  const avgAccuracy = validatedModels.length
    ? validatedModels.reduce((acc, m) => acc + (m.selective_accuracy ?? 0), 0) / validatedModels.length
    : 0;
  const avgCoverage = validatedModels.length
    ? validatedModels.reduce((acc, m) => acc + (m.coverage ?? 0), 0) / validatedModels.length
    : 0;
  const validatedSamples = models.reduce((acc, m) => acc + (m.selective_samples ?? 0), 0);
  const systemOnline = !!broker?.connected && !!cfg?.auto_trade;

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
            refreshing={neuralQ.isRefetching || configQ.isRefetching || brokerQ.isRefetching}
            onRefresh={() => {
              void neuralQ.refetch();
              void configQ.refetch();
              void brokerQ.refetch();
            }}
            tintColor={colors.brandPrimary}
          />
        }
      >
        <View style={styles.pageHeader}>
          <View style={styles.eyebrowRow}>
            <View style={[styles.eyebrowDot, { backgroundColor: training ? colors.warning : systemOnline ? colors.success : colors.muted }]} />
            <Text style={styles.eyebrow}>AGON / INTELIGÊNCIA</Text>
            <Text style={styles.headerMeta}>OPERAÇÃO AUTOMÁTICA 1M</Text>
          </View>
          <Text style={styles.title}>Central neural</Text>
          <Text style={styles.subtitle}>Análise de mercado, validação de modelos e qualidade dos sinais.</Text>
        </View>

        <Card style={styles.heroCard}>
          <View style={styles.heroTopline}>
            <View style={styles.heroIdentity}>
              <View style={[styles.brainBox, { backgroundColor: training ? colors.brandTertiary : colors.infoSoft }]}>
              {(training || models.length > 0) && (
                <Animated.View
                  pointerEvents="none"
                  style={[styles.brainPulse, { borderColor: training ? colors.brandPrimary : colors.info, opacity: pulseOpacity, transform: [{ scale: pulseScale }] }]}
                />
              )}
              <Animated.View style={{ transform: [{ scale: brainScale }, { rotate: brainTilt }] }}>
                <MaterialDesignIcons name="brain" size={26} color={training ? colors.brandPrimary : colors.info} />
              </Animated.View>
              </View>
              <View style={styles.heroCopy}>
                <Text style={styles.cardTitle} testID="neural-status-title">
                  {training
                    ? "Treinamento em andamento"
                    : validatedModels.length
                      ? "Motor neural operacional"
                      : models.length ? "Modelos em validação" : "Modelos indisponíveis"}
                </Text>
                <Text style={styles.sub} testID="neural-progress-text" numberOfLines={2}>
                  {training
                    ? (neuralQ.data?.progress ?? "Preparando dados de mercado")
                    : models.length
                      ? `${models.length} modelos carregados · ${configuredPairs.length} ativos configurados`
                      : "Aguardando dados suficientes para iniciar o treinamento"}
                </Text>
              </View>
            </View>
            <Badge
              label={training
                ? "TREINANDO"
                : !validatedModels.length && models.length
                  ? "VALIDAÇÃO PENDENTE"
                  : systemOnline ? "AUTO ATIVO" : broker?.connected ? "AUTO PAUSADO" : "OFFLINE"}
              kind={training || (!validatedModels.length && models.length) || (broker?.connected && !cfg?.auto_trade)
                ? "warning"
                : systemOnline ? "success" : "muted"}
            />
          </View>

          <View style={styles.scoreBlock}>
            <View style={styles.scoreHeading}>
              <View>
                <Text style={styles.metricLabel}>ACERTO FILTRADO MÉDIO</Text>
                <Text style={styles.scoreValue}>{validatedModels.length ? pct(avgAccuracy, 1) : "--"}</Text>
              </View>
              <View style={styles.scoreNote}>
                <MaterialDesignIcons
                  name={validatedModels.length ? "shield-check-outline" : "clock-outline"}
                  size={15}
                  color={validatedModels.length ? colors.success : colors.warning}
                />
                <Text style={styles.scoreNoteText}>
                  {validatedModels.length ? "Validação fora da amostra" : `Mínimo de ${MIN_VALIDATION_SAMPLES} amostras`}
                </Text>
              </View>
            </View>
            <Bar value={validatedModels.length ? avgAccuracy : 0} color={avgAccuracy >= 0.56 ? colors.success : colors.brandPrimary} />
          </View>

          <View style={styles.metricsGrid}>
            <View style={styles.metricCell}>
              <Text style={styles.metricLabel}>APROVADOS</Text>
              <Text style={styles.metricValue}>{approvedCount}<Text style={styles.metricDenominator}> / {validatedModels.length}</Text></Text>
              <Text style={styles.metricHint}>modelos validados aprovados</Text>
            </View>
            <View style={styles.metricCell}>
              <Text style={styles.metricLabel}>AMOSTRAS</Text>
              <Text style={styles.metricValue}>{validatedSamples.toLocaleString("pt-BR")}</Text>
              <Text style={styles.metricHint}>validações seletivas</Text>
            </View>
            <View style={styles.metricCell}>
              <Text style={styles.metricLabel}>COBERTURA</Text>
              <Text style={styles.metricValue}>{validatedModels.length ? pct(avgCoverage, 1) : "--"}</Text>
              <Text style={styles.metricHint}>cobertura dos validados</Text>
            </View>
          </View>

          <Button
            title="Treinar manualmente"
            testID="train-neural-button"
            loading={trainMut.isPending}
            disabled={training}
            onPress={() => trainMut.mutate()}
            style={{ marginTop: spacing.md }}
          />
        </Card>

        <SectionTitle
          title="Sistema por ativo"
          action={
            <Badge
              label={broker?.connected ? `IQ OPTION · ${broker.mode}` : "IQ OPTION OFFLINE"}
              kind={broker?.connected ? "success" : "muted"}
            />
          }
        />
        <Card>
          <Text style={styles.tiny}>
            O modelo roda no Agon; a IQ Option recebe ordens, não scripts instalados por ativo. A execução também depende de horário, sinal válido e limites de risco.
          </Text>
          {configuredPairs.length ? configuredPairs.map((pair) => {
            const model = models.find((item) => item.pair === pair);
            const selectiveAccuracy = model?.selective_accuracy ?? 0;
            const validationSamples = model?.selective_samples ?? 0;
            const validationPending = !!model && validationSamples < MIN_VALIDATION_SAMPLES;
            const modelApproved = !!model && selectiveAccuracy >= 0.56;
            const status = !broker?.connected
              ? { label: "CORRETORA OFFLINE", kind: "muted" as const }
              : !cfg?.auto_trade
                ? { label: "AUTO PAUSADO", kind: "warning" as const }
                : !model
                  ? { label: "SEM MODELO", kind: "warning" as const }
                  : validationPending
                    ? { label: "VALIDAÇÃO PENDENTE", kind: "warning" as const }
                  : modelApproved
                    ? { label: "MODELO APROVADO", kind: "success" as const }
                    : { label: "ACERTO INSUFICIENTE", kind: "warning" as const };

            return (
              <View key={pair} style={styles.assetRow} testID={`asset-model-${pair}`}>
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={styles.pairName}>{pair}</Text>
                  <Text style={styles.tiny}>
                    {model
                      ? `Modelo V${model.version ?? "?"} · ${model.timeframe} · ${validationPending ? `validação ${validationSamples}/${MIN_VALIDATION_SAMPLES} sinais` : `acerto filtrado ${pct(selectiveAccuracy, 1)}`} · confiança mín. ${pct(model.threshold ?? 0.55)}`
                      : "Sem modelo de 1m"}
                  </Text>
                </View>
                <Badge label={status.label} kind={status.kind} />
              </View>
            );
          }) : (
            <Text style={[styles.tiny, { marginTop: spacing.md }]}>Nenhum ativo selecionado.</Text>
          )}
        </Card>

        <SectionTitle
          title="Validação dos modelos"
          action={<Text style={styles.sectionMeta}>{models.length} MODELOS</Text>}
        />
        {models.length === 0 && !training ? (
          <Card>
            <Text style={styles.empty}>Nenhum modelo treinado ainda. O treino automático começará quando houver dados disponíveis.</Text>
          </Card>
        ) : (
          models.map((m) => {
            const sel = m.selective_accuracy ?? 0;
            const active = sel >= 0.56;
            const color = active ? colors.success : colors.warning;
            return (
              <Card key={m.key} style={styles.modelCard}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.pairName} testID={`model-accuracy-${m.pair}`}>
                      {m.pair} · {m.timeframe}
                    </Text>
                    <Text style={[styles.tiny, { marginTop: 2, color }]}>
                      {(m.selective_samples ?? 0) < MIN_VALIDATION_SAMPLES
                        ? `VALIDAÇÃO · ${m.selective_samples ?? 0}/${MIN_VALIDATION_SAMPLES} AMOSTRAS`
                        : active ? "APROVADO · LIMIAR ATINGIDO" : "EM ESPERA · ABAIXO DO LIMIAR"}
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
                  {m.selective_samples ?? 0} entradas testadas · treinado em {brTime(m.trained_at, false, true)}
                </Text>
              </Card>
            );
          })
        )}

        <SectionTitle title="Sistema neural" />
        <NeuralRobot />
        <Card style={{ marginTop: spacing.md }}>
          <Text style={styles.neuralNote} testID="neural-entry-policy">
            A execução automática do Agon usa a estratégia original de retração de 30–70% no EURUSD-OTC; os modelos neurais exibidos acima são apenas análises separadas.
          </Text>
          <Text style={styles.neuralNote} testID="neural-next-candle">
            O Agon verifica a retração após o fechamento da vela de 1 minuto e envia a ordem nos primeiros {neuralScanQ.data?.entry_window_seconds ?? 12}s da próxima.
          </Text>
          <Text style={styles.neuralNote} testID="neural-scan-note">
            {neuralScanQ.data?.scan?.note ?? "aguardando a primeira vela"}
            {neuralScanQ.data?.scan?.best ? ` · melhor: ${neuralScanQ.data.scan.best}` : ""}
          </Text>
          {(neuralScanQ.data?.scan?.pairs ?? []).slice(0, 6).map((p) => (
            <View key={p.pair} style={styles.neuralRow} testID={`neural-scan-${p.pair}`}>
              <Text style={[styles.neuralName, { width: 96 }]}>{p.pair}</Text>
              <Text
                style={[
                  styles.neuralDesc,
                  { flex: 1, color: p.direction ? (p.direction === "CALL" ? colors.success : colors.error) : colors.muted },
                ]}
                numberOfLines={2}
              >
                {p.direction ? `${p.decisao} · ${pct(p.confidence)}` : p.decisao}
              </Text>
            </View>
          ))}
        </Card>

        <SectionTitle title="Filtros ativos" />
        <Card>
          <View style={{ gap: spacing.sm }}>
            {[
              "RSI extremo bloqueado antes da entrada",
              "ADX mínimo para tendência forte",
              "MACD e corpo da vela em coerência com a direção",
              "Vela em 15m como confirmação da tendência dominante",
              "Score neural mínimo para rejeitar sinais fracos",
            ].map((line) => (
              <View key={line} style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
                <MaterialDesignIcons name="check-circle-outline" size={15} color={colors.success} />
                <Text style={styles.body}>{line}</Text>
              </View>
            ))}
          </View>
        </Card>

        <SectionTitle title="Histórico geral (até 200 operações)" />
        <Card>
          <View style={{ flexDirection: "row", gap: spacing.sm }}>
            <StatTile label="WIN RATE" value={pct(stats?.win_rate)} testID="ia-win-rate" />
            <StatTile label="WINS" value={String(stats?.wins ?? 0)} valueColor={colors.success} />
            <StatTile label="LOSSES" value={String(stats?.losses ?? 0)} valueColor={colors.error} />
          </View>
          <Text style={styles.tiny}>
            Inclui operações anteriores e sinais sem origem identificada; não representa apenas o sistema neural atual.
          </Text>
        </Card>
        <SectionTitle title="Desempenho do sistema neural" />
        <Card>
          <View style={{ flexDirection: "row", gap: spacing.sm }}>
            <StatTile
              label="ACERTO NEURAL"
              value={pct(stats?.neural_performance?.win_rate)}
              testID="ia-neural-win-rate"
            />
            <StatTile
              label="WINS"
              value={String(stats?.neural_performance?.wins ?? 0)}
              valueColor={colors.success}
            />
            <StatTile
              label="LOSSES"
              value={String(stats?.neural_performance?.losses ?? 0)}
              valueColor={colors.error}
            />
          </View>
          <Text style={styles.tiny} testID="ia-neural-performance-samples">
            {stats?.neural_performance?.samples
              ? `${stats.neural_performance.samples} operação(ões) identificada(s) como SISTEMA NEURAL entre as 200 mais recentes.`
              : "Ainda não há operações liquidadas identificadas como SISTEMA NEURAL nas 200 mais recentes."}
          </Text>
          <Text style={styles.disclaimer}>
            Amostra pequena não prevê resultados futuros; wins maiores que losses não podem ser garantidos.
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
  neuralNote: { color: colors.onSurfaceTertiary, fontSize: 12, lineHeight: 17, marginBottom: spacing.xs },
  neuralRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingVertical: spacing.sm,
    borderTopWidth: 1,
    borderTopColor: colors.divider,
  },
  neuralName: { color: colors.onSurface, fontSize: 13, fontWeight: "700" },
  neuralDesc: { color: colors.muted, fontSize: 11, lineHeight: 15 },
  screen: { flex: 1, backgroundColor: colors.surface },
  pageHeader: { paddingBottom: spacing.sm },
  eyebrowRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginBottom: spacing.xs },
  eyebrowDot: { width: 7, height: 7, borderRadius: radius.pill },
  eyebrow: { color: colors.brandPrimary, fontSize: 10, fontWeight: "900", letterSpacing: 1.4 },
  headerMeta: { color: colors.muted, fontSize: 9, fontWeight: "700", letterSpacing: 0.8, marginLeft: "auto" },
  title: { color: colors.onSurface, fontSize: 27, fontWeight: "900" },
  subtitle: { color: colors.muted, fontSize: 12, marginTop: spacing.xs, lineHeight: 18 },
  heroCard: { marginTop: spacing.md, borderColor: colors.borderStrong, borderRadius: radius.lg },
  heroTopline: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  heroIdentity: { flex: 1, flexDirection: "row", alignItems: "center", minWidth: 0 },
  heroCopy: { flex: 1, paddingLeft: spacing.md, minWidth: 0 },
  brainBox: { width: 48, height: 48, borderRadius: radius.md, alignItems: "center", justifyContent: "center", overflow: "visible" },
  brainPulse: { position: "absolute", left: 0, right: 0, top: 0, bottom: 0, borderWidth: 1, borderRadius: radius.md },
  cardTitle: { color: colors.onSurface, fontSize: 15, fontWeight: "700" },
  sub: { color: colors.onSurfaceTertiary, fontSize: 12, marginTop: 2, lineHeight: 17 },
  scoreBlock: { marginTop: spacing.lg, paddingTop: spacing.md, borderTopWidth: 1, borderTopColor: colors.divider },
  scoreHeading: { flexDirection: "row", alignItems: "flex-end", justifyContent: "space-between", marginBottom: spacing.sm },
  scoreValue: { color: colors.onSurface, fontSize: 30, lineHeight: 36, fontWeight: "900", fontVariant: ["tabular-nums"] },
  scoreNote: { flexDirection: "row", alignItems: "center", gap: spacing.xs, paddingBottom: 4 },
  scoreNoteText: { color: colors.onSurfaceTertiary, fontSize: 10 },
  empty: { color: colors.onSurfaceTertiary, fontSize: 13, lineHeight: 19 },
  pairName: { color: colors.onSurface, fontSize: 15, fontWeight: "800" },
  assetRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.md, borderBottomWidth: 1, borderBottomColor: colors.divider },
  modelCard: { marginBottom: spacing.md },
  accText: { fontSize: 18, fontWeight: "900" },
  tiny: { color: colors.muted, fontSize: 11, marginTop: spacing.sm },
  body: { color: colors.onSurfaceSecondary, fontSize: 13, lineHeight: 19, flex: 1 },
  disclaimer: { color: colors.muted, fontSize: 11, marginTop: spacing.md, lineHeight: 16 },
  sectionMeta: { color: colors.onSurfaceTertiary, fontSize: 9, fontWeight: "800", letterSpacing: 0.8 },
  metricsGrid: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.md, paddingTop: spacing.md, borderTopWidth: 1, borderTopColor: colors.divider },
  metricCell: {
    flex: 1,
    minWidth: 0,
    backgroundColor: colors.surfaceTertiary,
    borderRadius: radius.md,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.sm,
  },
  metricLabel: { color: colors.muted, fontSize: 9, fontWeight: "800", letterSpacing: 0.8, marginBottom: 2 },
  metricValue: { color: colors.onSurface, fontSize: 16, fontWeight: "900", fontVariant: ["tabular-nums"] },
  metricDenominator: { color: colors.onSurfaceTertiary, fontSize: 11, fontWeight: "700" },
  metricHint: { color: colors.onSurfaceTertiary, fontSize: 9, lineHeight: 12, marginTop: 2 },
}));
