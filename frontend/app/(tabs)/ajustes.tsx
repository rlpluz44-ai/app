import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MaterialDesignIcons } from "@react-native-vector-icons/material-design-icons";
import { Pressable, ScrollView, Switch, Text, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { apiGet, apiPost, apiPut } from "@/src/api";
import { useToast } from "@/src/components/toast";
import { Button, Card, Chip, SectionTitle } from "@/src/components/ui";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, radius, spacing, useTheme } from "@/src/theme";
import type { AppConfig, BrokerStatus } from "@/src/types";
import { brTime, maskEmail, money } from "@/src/utils/format";

const PAIR_LIST = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "EURJPY", "EURGBP"];
const OTC_LIST = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "EURJPY", "EURGBP"].map((p) => `${p}-OTC`);
const FIXED_FX_PAIRS = new Set([...PAIR_LIST, ...OTC_LIST]);
const EXPIRY_OPTIONS = [1, 3, 5, 15];
const CONFIDENCE_OPTIONS = [0.55, 0.6, 0.65, 0.7];

function num(s: string): number {
  return parseFloat(s.replace(",", "."));
}

export default function AjustesScreen() {
  const { colors } = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();

  const configQ = useQuery({ queryKey: ["config"], queryFn: () => apiGet<AppConfig>("/config") });
  const brokerQ = useQuery({
    queryKey: ["broker"],
    queryFn: () => apiGet<BrokerStatus>("/broker/status"),
    refetchInterval: 15000,
  });

  const cfg = configQ.data;
  const broker = brokerQ.data;
  const binaryPairsQ = useQuery({
    queryKey: ["binary-pairs"],
    queryFn: () => apiGet<{ pairs: string[] }>("/broker/binary-pairs"),
    enabled: !!broker?.connected,
    refetchInterval: 60000,
  });
  const additionalBinaryPairs = (binaryPairsQ.data?.pairs ?? []).filter((pair) => !FIXED_FX_PAIRS.has(pair));

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [bankrollDraft, setBankroll] = useState<string | null>(null);
  const [stakeDraft, setStake] = useState<string | null>(null);
  const [maxLossDraft, setMaxLoss] = useState<string | null>(null);
  const [profitTargetDraft, setProfitTarget] = useState<string | null>(null);
  const [scheduleDraftState, setScheduleDraft] = useState<{ start: string; end: string }[] | null>(null);
  const bankroll = bankrollDraft ?? (cfg ? String(cfg.bankroll) : "");
  const stake = stakeDraft ?? (cfg ? String(cfg.stake) : "");
  const maxLoss = maxLossDraft ?? (cfg ? String(cfg.max_daily_loss) : "");
  const profitTarget = profitTargetDraft ?? (cfg ? String(cfg.daily_profit_target ?? 0) : "");
  const scheduleDraft = scheduleDraftState ?? cfg?.schedule.map((w) => ({ ...w })) ?? [];

  const updateConfig = useMutation({
    mutationFn: (patch: Partial<AppConfig>) => apiPut<AppConfig>("/config", patch),
    onSuccess: (updatedConfig) => {
      setBankroll(String(updatedConfig.bankroll));
      setStake(String(updatedConfig.stake));
      setMaxLoss(String(updatedConfig.max_daily_loss));
      setProfitTarget(String(updatedConfig.daily_profit_target ?? 0));
      setScheduleDraft(updatedConfig.schedule.map((w) => ({ ...w })));
      return qc.invalidateQueries({ queryKey: ["config"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const connectMut = useMutation({
    mutationFn: () =>
      apiPost<{ connected: boolean; mode: "PRACTICE" | "REAL" }>("/broker/connect", {
        email: email.trim(),
        password,
        mode: cfg?.account_mode ?? "PRACTICE",
      }),
    onSuccess: (result) => {
      setPassword("");
      toast.show(
        `Conectado à IQ Option · entradas automáticas ativadas (${result.mode === "REAL" ? "REAL" : "DEMO"})`,
        "success",
      );
      qc.invalidateQueries({ queryKey: ["broker"] });
      qc.invalidateQueries({ queryKey: ["config"] });
      qc.invalidateQueries({ queryKey: ["binary-pairs"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const disconnectMut = useMutation({
    mutationFn: () => apiPost("/broker/disconnect"),
    onSuccess: () => {
      toast.show("Corretora desconectada", "info");
      qc.invalidateQueries({ queryKey: ["broker"] });
    },
    onError: (e: Error) => toast.show(e.message, "error"),
  });

  const saveValues = () => {
    const b = num(bankroll);
    const s = num(stake);
    const m = num(maxLoss);
    const pt = profitTarget.trim() === "" ? 0 : num(profitTarget);
    if (!Number.isFinite(b) || !Number.isFinite(s) || !Number.isFinite(m) || !Number.isFinite(pt) || pt < 0) {
      toast.show("Preencha valores numéricos válidos", "error");
      return;
    }
    updateConfig.mutate(
      { bankroll: b, stake: s, max_daily_loss: m, daily_profit_target: pt },
      { onSuccess: () => toast.show("Valores salvos", "success") },
    );
  };

  const saveSchedule = () => {
    const valid = /^([01]\d|2[0-3]):[0-5]\d$/;
    for (const w of scheduleDraft) {
      if (!valid.test(w.start) || !valid.test(w.end) || w.start >= w.end) {
        toast.show("Horários devem estar no formato 07:00, com início antes do fim", "error");
        return;
      }
    }
    updateConfig.mutate(
      { schedule: scheduleDraft },
      { onSuccess: () => toast.show("Horários salvos", "success") },
    );
  };

  const togglePair = (p: string) => {
    const current = cfg?.pairs ?? [];
    const next = current.includes(p) ? current.filter((x) => x !== p) : [...current, p];
    if (!next.length) {
      toast.show("Selecione pelo menos um par", "error");
      return;
    }
    updateConfig.mutate({ pairs: next });
  };

  const connected = !!broker?.connected;
  const bottomPad = (usesNativeTabs ? insets.bottom : 0) + spacing.xxxl;

  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView
        bottomOffset={16}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          paddingTop: insets.top + spacing.md,
          paddingBottom: bottomPad,
          paddingHorizontal: spacing.lg,
        }}
        showsVerticalScrollIndicator={false}
      >
        <Text style={styles.title}>Ajustes</Text>
        <Text style={styles.subtitle}>Corretora, banca e gestão de risco</Text>

        {/* Corretora */}
        <SectionTitle title="Corretora · IQ Option" />
        <Card>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={{ flex: 1 }}>
              <Text style={styles.cardTitle}>{connected ? `Conectado · ${maskEmail(broker?.email)}` : "Não conectado"}</Text>
              <Text style={[styles.sub, connected && { color: colors.success }]} testID="broker-status-text">
                {connected
                  ? broker?.mode === "REAL"
                    ? "Conta REAL ativa — entradas com dinheiro real"
                    : "Conta DEMO ativa — entradas em dinheiro de prática"
                  : (broker?.last_error ?? "Corretora desconectada — novas ordens pausadas")}
              </Text>
            </View>
            <View style={[styles.statusDot, { backgroundColor: connected ? colors.success : colors.muted }]} />
          </View>

          {connected && broker?.balance != null && (
            <View style={styles.balanceRow} testID="broker-balance-row">
              <Text style={styles.sub}>SALDO NA CORRETORA</Text>
              <Text style={styles.balanceValue}>{money(broker.balance)}</Text>
            </View>
          )}

          <View style={styles.segment}>
            <Pressable
              testID="mode-demo-button"
              onPress={() => updateConfig.mutate({ account_mode: "PRACTICE" })}
              style={[styles.segmentBtn, { backgroundColor: cfg?.account_mode === "PRACTICE" ? colors.brandPrimary : colors.surfaceTertiary }]}
            >
              <Text style={[styles.segmentText, { color: cfg?.account_mode === "PRACTICE" ? colors.onBrandPrimary : colors.onSurfaceTertiary }]}>
                CONTA DEMO
              </Text>
            </Pressable>
            <Pressable
              testID="mode-real-button"
              onPress={() => updateConfig.mutate({ account_mode: "REAL" })}
              style={[styles.segmentBtn, { backgroundColor: cfg?.account_mode === "REAL" ? colors.error : colors.surfaceTertiary }]}
            >
              <Text style={[styles.segmentText, { color: cfg?.account_mode === "REAL" ? colors.onError : colors.onSurfaceTertiary }]}>
                CONTA REAL
              </Text>
            </Pressable>
          </View>

          {!connected ? (
            <View style={{ gap: spacing.sm, marginTop: spacing.md }}>
              <TextInput
                testID="broker-email-input"
                style={styles.input}
                placeholder="E-mail da IQ Option"
                placeholderTextColor={colors.muted}
                autoCapitalize="none"
                keyboardType="email-address"
                value={email}
                onChangeText={setEmail}
              />
              <TextInput
                testID="broker-password-input"
                style={styles.input}
                placeholder="Senha"
                placeholderTextColor={colors.muted}
                secureTextEntry
                value={password}
                onChangeText={setPassword}
              />
              <Button
                title="Conectar corretora"
                testID="broker-connect-button"
                loading={connectMut.isPending}
                disabled={!email || !password}
                onPress={() => connectMut.mutate()}
              />
              <Text style={styles.hint}>
                {broker?.email
                  ? "Corretora configurada, mas desconectada. Entradas reais pausadas até reconectar."
                  : "Conecte à IQ Option para enviar ordens; o Agon não cria operações simuladas."} Suas
                credenciais ficam somente em memória no servidor.
              </Text>
            </View>
          ) : (
            <Button
              title="Desconectar"
              variant="ghost"
              testID="broker-disconnect-button"
              loading={disconnectMut.isPending}
              onPress={() => disconnectMut.mutate()}
              style={{ marginTop: spacing.md }}
            />
          )}
        </Card>

        <SectionTitle title="Execução do Agon" />
        <Card>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={{ flex: 1, paddingRight: spacing.md }}>
              <Text style={styles.cardTitle}>Entradas automáticas</Text>
              <Text style={styles.hint}>
                {cfg?.auto_trade ? "Ativo" : "Pausado"} · modo {cfg?.account_mode === "REAL" ? "REAL" : "DEMO"}
              </Text>
            </View>
            <Switch
              testID="auto-trade-switch"
              accessibilityRole="switch"
              accessibilityState={{ checked: !!cfg?.auto_trade }}
              value={!!cfg?.auto_trade}
              disabled={!cfg || updateConfig.isPending}
              onValueChange={(value) => updateConfig.mutate({ auto_trade: value })}
              trackColor={{ false: colors.surfaceTertiary, true: colors.success }}
              thumbColor="#FFFFFF"
              ios_backgroundColor={colors.surfaceTertiary}
            />
          </View>
          <Text style={styles.hint}>
            Quando ativo, o Agon pode enviar ordens à IQ Option no modo selecionado. É necessário estar conectado e
            dentro do horário de operação; sinal aprovado, saldo e limites de risco continuam obrigatórios.
          </Text>
        </Card>

        {/* Banca e entradas */}
        <SectionTitle title="Banca e entradas" />
        <Card>
          <View style={{ flexDirection: "row", gap: spacing.sm }}>
            <View style={{ flex: 1 }}>
              <Text style={styles.sub}>BANCA (R$)</Text>
              <TextInput
                testID="bankroll-input"
                style={[styles.input, { marginTop: 4 }]}
                keyboardType="numeric"
                value={bankroll}
                onChangeText={setBankroll}
                placeholder="200"
                placeholderTextColor={colors.muted}
              />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.sub}>VALOR DA ENTRADA (R$)</Text>
              <TextInput
                testID="stake-input"
                style={[styles.input, { marginTop: 4 }]}
                keyboardType="numeric"
                value={stake}
                onChangeText={setStake}
                placeholder="10"
                placeholderTextColor={colors.muted}
              />
            </View>
          </View>
          <Text style={styles.hint}>
            Retorno estimado por acerto: {Math.round((cfg?.payout ?? 0.85) * 100)}% do valor da entrada.
          </Text>
          <Button title="Salvar valores" testID="save-values-button" loading={updateConfig.isPending} onPress={saveValues} style={{ marginTop: spacing.md }} />
        </Card>

        {/* Gestão de risco */}
        <SectionTitle title="Gestão de risco" />
        <Card>
          <View>
            <Text style={styles.sub}>PERDA MÁXIMA DIÁRIA (R$)</Text>
            <TextInput
              testID="max-loss-input"
              style={[styles.input, { marginTop: 4 }]}
              keyboardType="numeric"
              value={maxLoss}
              onChangeText={setMaxLoss}
              placeholder="40"
              placeholderTextColor={colors.muted}
            />
          </View>

          <View style={{ marginTop: spacing.md }}>
            <Text style={styles.sub}>META DE LUCRO DIÁRIO (R$ · 0 = SEM META)</Text>
            <TextInput
              testID="profit-target-input"
              style={[styles.input, { marginTop: 4 }]}
              keyboardType="numeric"
              value={profitTarget}
              onChangeText={setProfitTarget}
              placeholder="0"
              placeholderTextColor={colors.muted}
            />
            <Text style={styles.hint}>Ao bater a meta, a IA para de enviar entradas até o dia seguinte.</Text>
          </View>
          <Button
            title="Salvar limites"
            testID="save-limits-button"
            loading={updateConfig.isPending}
            onPress={saveValues}
            style={{ marginTop: spacing.sm, marginBottom: spacing.md }}
          />

          <View style={{ flexDirection: "row", alignItems: "center", marginBottom: spacing.md }}>
            <View style={{ flex: 1, paddingRight: spacing.md }}>
              <Text style={styles.cardTitle}>Gerenciamento Soros</Text>
              <Text style={styles.hint}>
                Após um WIN, a próxima entrada do mesmo par reinveste o valor + o lucro (1 nível). Depois de
                um WIN no Soros, ou de qualquer LOSS, volta ao valor base.
              </Text>
            </View>
            <View style={styles.switchHit}>
            <Switch
              testID="soros-switch"
              value={!!cfg?.soros_enabled}
              onValueChange={(v) => updateConfig.mutate({ soros_enabled: v })}
              trackColor={{ false: colors.surfaceTertiary, true: colors.brandPrimary }}
              thumbColor="#FFFFFF"
              ios_backgroundColor={colors.surfaceTertiary}
            />
            </View>
          </View>

          <View style={{ flexDirection: "row", alignItems: "center", marginTop: spacing.sm }}>
            <View style={{ flex: 1, paddingRight: spacing.md }}>
              <Text style={styles.cardTitle}>Vela vermelha = venda</Text>
              <Text style={styles.hint}>
                Abre PUT em cada vela fechada vermelha de todos os pares selecionados. Não usa a vela ainda em formação.
              </Text>
            </View>
            <Pressable
              testID="red-candle-switch-hit"
              accessibilityRole="switch"
              accessibilityState={{ checked: !!cfg?.sell_on_red_candle }}
              onPress={() => updateConfig.mutate({ sell_on_red_candle: !cfg?.sell_on_red_candle })}
              style={styles.switchHit}
            >
              <Switch
                testID="red-candle-switch"
                value={!!cfg?.sell_on_red_candle}
                onValueChange={(v) => updateConfig.mutate({ sell_on_red_candle: v })}
                trackColor={{ false: colors.surfaceTertiary, true: colors.warning }}
                thumbColor="#FFFFFF"
                ios_backgroundColor={colors.surfaceTertiary}
              />
            </Pressable>
          </View>

          <Text style={styles.sub}>ENTRADA AUTOMÁTICA DO AGON</Text>
          <Text style={styles.hint} testID="agon-original-policy">
            EURUSD-OTC · vela de 1 minuto · R$ 2 por entrada · retração confirmada de 30–70%.
          </Text>

          <Text style={styles.sub}>EXPIRAÇÃO DA ENTRADA MANUAL</Text>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: spacing.sm, paddingVertical: spacing.sm }}>
            {EXPIRY_OPTIONS.map((m) => (
              <Chip
                key={m}
                testID={`expiry-chip-${m}`}
                label={`${m} min`}
                active={cfg?.expiry_minutes === m}
                onPress={() => updateConfig.mutate({ expiry_minutes: m })}
              />
            ))}
          </ScrollView>

          <Text style={styles.sub}>CONFIANÇA MÍNIMA DA IA</Text>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: spacing.sm, paddingVertical: spacing.sm }}>
            {CONFIDENCE_OPTIONS.map((c) => (
              <Chip
                key={c}
                testID={`confidence-chip-${Math.round(c * 100)}`}
                label={`${Math.round(c * 100)}%`}
                active={cfg?.min_confidence === c}
                onPress={() => updateConfig.mutate({ min_confidence: c })}
              />
            ))}
          </ScrollView>

          <Text style={styles.sub}>MODO DE ENTRADA</Text>
          <View style={styles.segment}>
            <Pressable
              testID="entry-mode-balanced"
              onPress={() => updateConfig.mutate({ aggressive_mode: false })}
              style={[styles.segmentBtn, { backgroundColor: !cfg?.aggressive_mode ? colors.brandPrimary : colors.surfaceTertiary }]}
            >
              <Text style={[styles.segmentText, { color: !cfg?.aggressive_mode ? colors.onBrandPrimary : colors.onSurfaceTertiary }]}>EQUILIBRADO</Text>
            </Pressable>
            <Pressable
              testID="entry-mode-aggressive"
              onPress={() => updateConfig.mutate({ aggressive_mode: true })}
              style={[styles.segmentBtn, { backgroundColor: cfg?.aggressive_mode ? colors.warning : colors.surfaceTertiary }]}
            >
              <Text style={[styles.segmentText, { color: cfg?.aggressive_mode ? colors.onWarning : colors.onSurfaceTertiary }]}>AGRESSIVO</Text>
            </Pressable>
          </View>
          <Text style={{ color: colors.muted, fontSize: 11, lineHeight: 16, marginTop: spacing.sm }}>
            Agressivo aceita sinais com 2 de 4 confluências e pode gerar mais operações, sem garantir mais wins. Limites de perda, saldo e confiança do modelo continuam ativos.
          </Text>
        </Card>

        {/* Pares operados */}
        <SectionTitle title="Pares operados" />
        <Card>
          <Text style={styles.sub}>MERCADO MUNDIAL</Text>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: spacing.sm, paddingVertical: spacing.sm }}>
            {PAIR_LIST.map((p) => (
              <Chip
                key={p}
                testID={`pair-chip-${p}`}
                label={p}
                active={cfg?.pairs?.includes(p)}
                onPress={() => togglePair(p)}
              />
            ))}
          </ScrollView>

          <Text style={styles.sub}>
            OUTROS PARES BINÁRIOS IQ OPTION{binaryPairsQ.isLoading ? " · CARREGANDO" : ""}
          </Text>
          {binaryPairsQ.error ? (
            <Text style={styles.hint}>Não foi possível consultar os pares binários. Verifique a conexão com a IQ Option.</Text>
          ) : !broker?.connected ? (
            <Text style={styles.hint}>Conecte a IQ Option para carregar a lista completa de pares binários.</Text>
          ) : additionalBinaryPairs.length ? (
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: spacing.sm, paddingVertical: spacing.sm }}>
              {additionalBinaryPairs.map((pair) => (
                <Chip
                  key={pair}
                  testID={`pair-chip-${pair}`}
                  label={pair.replace("-OTC", " OTC")}
                  active={cfg?.pairs?.includes(pair)}
                  onPress={() => togglePair(pair)}
                />
              ))}
            </ScrollView>
          ) : (
            <Text style={styles.hint}>Nenhum par adicional retornado pela IQ Option.</Text>
          )}

          <Text style={styles.sub}>OTC · DISPONÍVEL 24H (REQUER CORRETORA CONECTADA)</Text>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: spacing.sm, paddingVertical: spacing.sm }}>
            {OTC_LIST.map((p) => (
              <Chip
                key={p}
                testID={`pair-chip-${p}`}
                label={p.replace("-OTC", " OTC")}
                active={cfg?.pairs?.includes(p)}
                onPress={() => togglePair(p)}
              />
            ))}
          </ScrollView>
          <Text style={styles.hint}>
            Os modelos neurais são uma ferramenta separada. O Agon original opera somente EURUSD-OTC, com entrada fixa de R$ 2, vela de 1 minuto e retração de 30–70%.
          </Text>
        </Card>

        {/* Horário de operação */}
        <SectionTitle title="Horário de operação" />
        <Card>
          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={{ flex: 1, paddingRight: spacing.md }}>
              <Text style={styles.cardTitle}>Operar só nos horários definidos</Text>
              <Text style={styles.sub}>Segunda a sexta · horário de Brasília</Text>
            </View>
            <View style={styles.switchHit}>
            <Switch
              testID="schedule-switch"
              value={!!cfg?.schedule_enabled}
              onValueChange={(v) => updateConfig.mutate({ schedule_enabled: v })}
              trackColor={{ false: colors.surfaceTertiary, true: colors.brandPrimary }}
              thumbColor="#FFFFFF"
              ios_backgroundColor={colors.surfaceTertiary}
            />
            </View>
          </View>
          {cfg?.schedule_enabled && (
            <View style={{ gap: spacing.sm, marginTop: spacing.md }}>
              {scheduleDraft.map((w, i) => (
                <View key={i} style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
                  <TextInput
                    testID={`schedule-start-${i}`}
                    style={[styles.input, styles.timeInput]}
                    keyboardType="numbers-and-punctuation"
                    value={w.start}
                    placeholder="07:00"
                    placeholderTextColor={colors.muted}
                    onChangeText={(t) =>
                      setScheduleDraft((d) => (d ?? cfg?.schedule ?? []).map((x, j) => (j === i ? { ...x, start: t } : x)))
                    }
                  />
                  <Text style={{ color: colors.muted, fontWeight: "700" }}>→</Text>
                  <TextInput
                    testID={`schedule-end-${i}`}
                    style={[styles.input, styles.timeInput]}
                    keyboardType="numbers-and-punctuation"
                    value={w.end}
                    placeholder="11:00"
                    placeholderTextColor={colors.muted}
                    onChangeText={(t) =>
                      setScheduleDraft((d) => (d ?? cfg?.schedule ?? []).map((x, j) => (j === i ? { ...x, end: t } : x)))
                    }
                  />
                </View>
              ))}
              <Button title="Salvar horários" testID="save-schedule-button" loading={updateConfig.isPending} onPress={saveSchedule} />
              <Text style={styles.hint}>
                Fora dessas janelas a IA não envia entradas automáticas (entradas manuais continuam liberadas).
              </Text>
            </View>
          )}
        </Card>

        {/* Aviso */}
        <Card style={{ marginTop: spacing.lg, borderColor: colors.border }}>
          <View style={{ flexDirection: "row", gap: spacing.sm, alignItems: "flex-start" }}>
            <MaterialDesignIcons name="information-outline" size={16} color={colors.warning} />
            <Text style={styles.hint}>
              AVISO DE RISCO — Operar no mercado financeiro com dinheiro real envolve risco de perda. A IA aumenta a
              probabilidade de acerto, mas não garante lucro. Última atualização:{" "}
              {cfg ? brTime(cfg.updated_at, false, true) : "--"}.
            </Text>
          </View>
        </Card>
      </KeyboardAwareScrollView>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.surface },
  title: { color: colors.onSurface, fontSize: 22, fontWeight: "900" },
  subtitle: { color: colors.muted, fontSize: 12, marginTop: 2, marginBottom: spacing.sm },
  cardTitle: { color: colors.onSurface, fontSize: 15, fontWeight: "700" },
  sub: { color: colors.onSurfaceTertiary, fontSize: 11, fontWeight: "700", letterSpacing: 0.6 },
  statusDot: { width: 10, height: 10, borderRadius: 5 },
  balanceRow: {
    marginTop: spacing.md,
    backgroundColor: colors.surfaceTertiary,
    borderRadius: radius.md,
    padding: spacing.md,
    gap: 2,
  },
  balanceValue: { color: colors.onSurface, fontSize: 22, fontWeight: "900" },
  segment: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.md },
  segmentBtn: { flex: 1, height: 44, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
  segmentText: { fontSize: 12, fontWeight: "800", letterSpacing: 0.6 },
  input: {
    height: 48,
    backgroundColor: colors.surfaceTertiary,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    color: colors.onSurface,
    fontSize: 15,
  },
  hint: { color: colors.muted, fontSize: 11, marginTop: spacing.sm, lineHeight: 16 },
  timeInput: { flex: 1, minWidth: 0, width: 0, textAlign: "center" },
  switchHit: { minWidth: 52, minHeight: 44, alignItems: "center", justifyContent: "center" },
  stepper: { flex: 1 },
  stepBtn: {
    width: 44,
    height: 44,
    borderRadius: radius.md,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  stepText: { color: colors.onSurface, fontSize: 18, fontWeight: "800" },
  stepValue: { color: colors.onSurface, fontSize: 18, fontWeight: "900", minWidth: 24, textAlign: "center" },
}));
