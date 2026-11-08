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

## Backlog priorizado
- **P0**: nenhum pendente
- **P1**: gráfico de candles por sinal; notificações quando a IA abrir entrada (só com pedido explícito do usuário)
- **P2**: gerenciamento Soros/Martingale opcional; múltiplos timeframes simultâneos; importar histórico real da corretora para reconciliação

## Próximos passos
1. Na segunda-feira (mercado aberto) conferir entradas automáticas gerando WIN/LOSS reais no modo simulado
2. Conectar a conta real da IQ Option no app (Ajustes → Corretora) para executar entradas com dinheiro real
