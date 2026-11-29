# PRD — NeuroTrade AI

## Problema original
"Crie um aplicativo mobile: com AI que aperna na corretora automaticamente, entradas acertivas e com sistema neural" (usuário escreveu "pere/acertivas" = aposta na corretora automaticamente + entradas assertivas/acertivas).

## Escolhas do usuário (coletadas via ask_human)
- **Mercado**: Forex
- **Corretora**: IQ Option (conexão automática)
- **Operações**: Reais (via chaves/credenciais da corretora) + modo simulado quando desconectado
- **Sistema neural**: Rede neural com indicadores técnicos (RSI, MACD, EMA, Bollinger, ATR, Estocástico)
- **Idioma**: 100% português brasileiro
- **Extra pedido**: usuário define o valor da banca e o valor das entradas
- **Reforço posterior**: "Que faça entradas automáticas" → execução automática ligada por padrão, confiança mínima calibrada para faixa real da IA (55–70%, padrão 60%)

## Arquitetura
- **Backend** FastAPI (porta 8001, rotas `/api/*`) + MongoDB (motor): `server.py` (rotas), `engine.py` (motor de sinais/auto-execução/liquidação em loop de 20s), `neural.py` (MLPClassifier sklearn, horizonte de 3 velas, joblib), `market.py` (candles yfinance + 12 features de indicadores), `broker.py` (adaptador IQ Option não-oficial `iqoptionapi` 7.1.1 + modo simulado; credenciais somente em memória), `models.py` (BaseDocument/PyObjectId).
- **Frontend** Expo Router, 4 abas (NativeTabs iOS 26+ / Tabs clássico), tema dark obsidiana #0C0F14 + ember #E05A2B, react-query com polling, toasts customizados, KeyboardAwareScrollView nos ajustes.

## Fluxo de execução automática (núcleo)
1. Motor roda a cada 20s → baixa candles por par → rede neural prevê direção das próximas 3 velas + confiança.
2. Confiança ≥ mínimo (60% padrão) → sinal criado; se execução automática ON e limites de risco OK → entrada enviada automaticamente (IQ Option real se conectado, senão simulada com preço real).
3. Expiração (1/3/5/15 min) → liquidação automática: won (+85% do stake), lost (−stake), draw (0).
4. Gestão de risco server-side: perda máxima diária, máx. entradas simultâneas, stake ≤ banca. Chave de emergência: desligar o toggle.

## Implementado (2026-11-08)
- [x] Motor neural: auto-treino no boot (8 pares, ~8.5k amostras cada, acurácia 48–58%), retreino manual e ao trocar timeframe
- [x] Sinais automáticos CALL/PUT com confiança, indicadores e status (aguardando/executada/fora dos limites/expirado)
- [x] Execução automática ON por padrão + entrada manual (COMPRA/VENDA) no painel
- [x] Conexão IQ Option (email/senha, conta REAL/DEMO) — API não-oficial instalada e testada com sucesso pelo usuário; credenciais nunca persistidas
- [x] Banca e valor de entrada configuráveis + payout 85%, gestão de risco completa
- [x] Painel: saldo (real ou simulado), P/L diário, sparkline de curva de patrimônio, win rate, últimas entradas
- [x] Banner de mercado fechado (fim de semana) — sinais retomam na abertura
- [x] Testado: testes backend via curl + pytest, UI via automação; liquidação verificada ponta a ponta

## Implementado (2026-11-11)
- [x] Fix 422 (limite errado em max_daily_loss) e 404 (rota raiz /api/), mensagens de erro em PT-BR, erros 4xx (não 502)
- [x] Pares OTC (6 suportados pela lib: EURUSD, GBPUSD, USDJPY, USDCHF, EURJPY, EURGBP) via feed da corretora
- [x] Agenda seg–sex 09–11, 14–18, 20–22 (Brasília), editável; dia vira à meia-noite de Brasília
- [x] Meta de lucro diário, Soros real (1 nível, persistido no Mongo), alerta (toast + vibração) quando a IA abre entrada
- [x] Análise v3: ensemble (MLP + HistGradientBoosting + Logística), EMA50/ADX/inclinação RSI/corpo da vela, confirmação 15m, horizonte = expiração, divisão 60/20/20 (limite calibrado, acerto medido em teste nunca visto), modo assertivo (só opera pares com acerto ≥ 56%)
- [x] Expiração limitada a 5/15 min (alinhada às velas de 5m); entradas IQ sem conexão liberam vaga após 10 min (status CONFERIR)
- [x] Win rate sem empates; bloqueio por saldo simulado insuficiente
- Nota honesta: 90% de acerto não é atingível de forma confiável; acerto filtrado real por par 38–73% (hoje só USDCAD passa o piso)

## Implementado (2026-11-29)
- [x] Corrigido "erro do Agon": server.py tinha `analisar_agon(...)` solto no fim do arquivo (NameError) e havia perdido `include_router` e rotas (/stats, /neural/*, /trades/manual, /signals/{id}/execute) — restaurado da versão íntegra
- [x] Entrada no começo da vela: `engine.candle_loop` dorme até a abertura exata da vela + 0,8s; analisa só velas fechadas; ordem só nos primeiros 12s (rechecado antes da compra); sinal expira na abertura + 12s; execução manual fora da janela → 409
- [x] Entradas de retração: `agents.agent_retracao` (impulso ≥50% do range + retração de 30–70% a favor da EMA21) é o gatilho obrigatório
- [x] Equipe de 7 agentes (`backend/agents.py`): Retração, Tendência, Momentum, Bandas (STAR MILLION), Pano+Seta, Neural, Volatilidade (veto ADX<18). O coordenador exige retração + ≥2 confirmações e escolhe o par com maior score. `GET /api/agents` + seção na aba IA
- [x] `tick()` de 20s agora só liquida e expira sinais (não entra mais no meio da vela)
- Backtest honesto da retração no 5m (8 pares, 30 dias): 46–53% de acerto, sem vantagem estatística — informado ao usuário
- Pendente de decisão do usuário: config atual tem expiração de 1 min com velas de 5 min

## Implementado (2026-11-29, parte 2)
- [x] Horário da corretora: `BrokerManager.clock_offset()/now()` usa `timesync.server_timestamp` da IQ Option; abertura das velas, janela de 12s e atraso calculados no relógio da corretora; `/api/agents` expõe broker_time/clock_offset_ms
- [x] Horários das entradas corrigidos: Mongo `tz_aware=True` (datas com +00:00) e `brTime()` no app (Brasília UTC-3, data automática para outros dias) — antes apareciam 3h adiantados em celulares no fuso do Brasil
- [x] Robô animado (`src/components/agents-robot.tsx`, no Painel e na aba IA): radar girando e agentes acendendo em sequência enquanto rastreiam → "Vela aberta — agentes votando" com contagem da janela → "Oportunidade encontrada! ENTRADA COMPRA/VENDA · PAR" com os agentes que concordaram em verde (só quando a ordem foi realmente enviada); relógio da corretora ao vivo

## Backlog priorizado
- **P0**: nenhum pendente
- **P1**: gráfico de candles por sinal; notificações quando a IA abrir entrada (só com pedido explícito do usuário)
- **P2**: gerenciamento Soros/Martingale opcional; múltiplos timeframes simultâneos; importar histórico real da corretora para reconciliação

## Próximos passos
1. Na segunda-feira (mercado aberto) conferir entradas automáticas gerando WIN/LOSS reais no modo simulado
2. Conectar a conta real da IQ Option no app (Ajustes → Corretora) para executar entradas com dinheiro real
