from datetime import datetime

# ---- CONFIG DO AGON (igual a antiga) ----
ATIVO_AGON = "EURUSD-OTC"
VALOR_AGON = 2
META_DIARIA_AGON = 100.0
# ------------------------------------------

def tem_retracao(velas):
    """velas = lista de velas FECHADAS. velas[-2]=impulso, velas[-1]=retracao"""
    if len(velas) < 2:
        return None
    impulso = velas[-2]
    retracao = velas[-1]
    tamanho = abs(impulso['close'] - impulso['open'])
    if tamanho == 0:
        return None
    # CALL
    if impulso['close'] > impulso['open'] and retracao['close'] < retracao['open']:
        quanto_voltou = (impulso['close'] - retracao['close']) / tamanho
        if 0.3 <= quanto_voltou <= 0.7 and retracao['close'] > impulso['open']:
            return "CALL"
    # PUT
    if impulso['close'] < impulso['open'] and retracao['close'] > retracao['open']:
        quanto_voltou = (retracao['close'] - impulso['close']) / tamanho
        if 0.3 <= quanto_voltou <= 0.7 and retracao['close'] < impulso['open']:
            return "PUT"
    return None

def pode_operar_agora():
    """Trava do começo da vela + horário Seg-Sex 07h-23h"""
    agora = datetime.now()
    if agora.weekday() > 4:
        return False, "Fora do horário - fim de semana"
    if not (7 <= agora.hour < 23):
        return False, "Fora do horário - 07h às 23h"
    if agora.second > 3:
        return False, f"Meio da vela - segundo {agora.second}"
    return True, "ok"

def analisar_agon(velas_fechadas):
    """
    Chame essa função do server.py, não cole o código dela lá dentro.
    Exemplo no server.py: from agon import analisar_agon
    """
    pode, motivo = pode_operar_agora()
    if not pode:
        return {"sinal": None, "motivo": motivo}
    sinal = tem_retracao(velas_fechadas)
    return {"sinal": sinal, "motivo": "retracao ok" if sinal else "sem retracao"}