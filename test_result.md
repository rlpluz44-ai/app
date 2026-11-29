#====================================================================================================
# START - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION
#====================================================================================================

# THIS SECTION CONTAINS CRITICAL TESTING INSTRUCTIONS FOR BOTH AGENTS
# BOTH MAIN_AGENT AND TESTING_AGENT MUST PRESERVE THIS ENTIRE BLOCK

# Communication Protocol:
# If the `testing_agent` is available, main agent should delegate all testing tasks to it.
#
# You have access to a file called `test_result.md`. This file contains the complete testing state
# and history, and is the primary means of communication between main and the testing agent.
#
# Main and testing agents must follow this exact format to maintain testing data. 
# The testing data must be entered in yaml format Below is the data structure:
# 
## user_problem_statement: {problem_statement}
## backend:
##   - task: "Task name"
##     implemented: true
##     working: true  # or false or "NA"
##     file: "file_path.py"
##     stuck_count: 0
##     priority: "high"  # or "medium" or "low"
##     needs_retesting: false
##     status_history:
##         -working: true  # or false or "NA"
##         -agent: "main"  # or "testing" or "user"
##         -comment: "Detailed comment about status"
##
## frontend:
##   - task: "Task name"
##     implemented: true
##     working: true  # or false or "NA"
##     file: "file_path.js"
##     stuck_count: 0
##     priority: "high"  # or "medium" or "low"
##     needs_retesting: false
##     status_history:
##         -working: true  # or false or "NA"
##         -agent: "main"  # or "testing" or "user"
##         -comment: "Detailed comment about status"
##
## metadata:
##   created_by: "main_agent"
##   version: "1.0"
##   test_sequence: 0
##   run_ui: false
##
## test_plan:
##   current_focus:
##     - "Task name 1"
##     - "Task name 2"
##   stuck_tasks:
##     - "Task name with persistent issues"
##   test_all: false
##   test_priority: "high_first"  # or "sequential" or "stuck_first"
##
## agent_communication:
##     -agent: "main"  # or "testing" or "user"
##     -message: "Communication message between agents"

# Protocol Guidelines for Main agent
#
# 1. Update Test Result File Before Testing:
#    - Main agent must always update the `test_result.md` file before calling the testing agent
#    - Add implementation details to the status_history
#    - Set `needs_retesting` to true for tasks that need testing
#    - Update the `test_plan` section to guide testing priorities
#    - Add a message to `agent_communication` explaining what you've done
#
# 2. Incorporate User Feedback:
#    - When a user provides feedback that something is or isn't working, add this information to the relevant task's status_history
#    - Update the working status based on user feedback
#    - If a user reports an issue with a task that was marked as working, increment the stuck_count
#    - Whenever user reports issue in the app, if we have testing agent and task_result.md file so find the appropriate task for that and append in status_history of that task to contain the user concern and problem as well 
#
# 3. Track Stuck Tasks:
#    - Monitor which tasks have high stuck_count values or where you are fixing same issue again and again, analyze that when you read task_result.md
#    - For persistent issues, use websearch tool to find solutions
#    - Pay special attention to tasks in the stuck_tasks list
#    - When you fix an issue with a stuck task, don't reset the stuck_count until the testing agent confirms it's working
#
# 4. Provide Context to Testing Agent:
#    - When calling the testing agent, provide clear instructions about:
#      - Which tasks need testing (reference the test_plan)
#      - Any authentication details or configuration needed
#      - Specific test scenarios to focus on
#      - Any known issues or edge cases to verify
#
# 5. Call the testing agent with specific instructions referring to test_result.md
#
# IMPORTANT: Main agent must ALWAYS update test_result.md BEFORE calling the testing agent, as it relies on this file to understand what to test next.

#====================================================================================================
# END - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION
#====================================================================================================



#====================================================================================================
# Testing Data - Main Agent and testing sub agent both should log testing data below this section
#====================================================================================================

user_problem_statement: "Monitorar velas/entradas, exibir a logo Agon, oferecer modo agressivo e mostrar o modelo usado por ativo."
backend:
	- task: "Integração do script STAR MILLION para entradas reais"
		implemented: true
		working: true
		file: "backend/market.py; backend/engine.py"
		stuck_count: 0
		priority: "high"
		needs_retesting: false
		status_history:
			- working: true
				agent: "main"
				comment: "Script integrado como primeira fonte de sinal automático. O fluxo mantém corretora conectada, limites de risco, horário e confirmação de vela fresca antes da entrada real. Teste sintético focal confirmou CALL e PUT."
	- task: "API de candles ao vivo para o monitor"
		implemented: true
		working: true
		file: "backend/server.py"
		stuck_count: 0
		priority: "high"
		needs_retesting: false
		status_history:
			- working: "NA"
				agent: "main"
				comment: "Rota adicionada e compilação Python passou; pytest não estava instalado no interpretador inicial. Teste unitário focado aguarda ambiente de teste."
			- working: true
				agent: "main"
				comment: "2 testes focados passaram com candles mockados: serialização OHLC/limite e rejeição de timeframe inválido."
			- working: true
				agent: "main"
				comment: "4 testes passaram; confirmam vela em formação para o monitor, candles fechados no fluxo de negociação e uso de include_forming no feed OTC."
frontend:
	- task: "Painel BRT, logo Agon, modos de entrada e modelo por ativo"
		implemented: true
		working: true
		file: "frontend/src/components/candle-monitor.tsx"
		stuck_count: 0
		priority: "high"
		needs_retesting: false
		status_history:
			- working: true
				agent: "main"
				comment: "TypeScript e ESLint nos arquivos alterados passaram. O lint global ainda aponta erros preexistentes em ajustes.tsx, ia.tsx e toast.tsx."
			- working: true
				agent: "main"
				comment: "TypeScript e ESLint focado passaram após definir timestamps em America/Sao_Paulo e atualização do painel a cada 10 segundos."
			- working: true
				agent: "main"
				comment: "Logo Agon vetorial integrada ao cabeçalho; TypeScript e ESLint passaram, e screenshots desktop/mobile confirmaram enquadramento e legibilidade."
			- working: true
				agent: "main"
				comment: "Logo reduzida, fundo alterado para preto e wordmark/slogan laranja; typecheck e ESLint focado passaram e a captura mobile confirmou o resultado."
			- working: true
				agent: "main"
				comment: "Modo agressivo adicionado em Ajustes; 19 testes backend e TypeScript passaram, ESLint da alteração passou com a regra preexistente de useEffect desativada, e o seletor foi verificado no preview."
			- working: true
				agent: "main"
				comment: "A aba IA agora relaciona ativo, versão/timeframe, status da corretora e validação do modelo. TypeScript, ESLint focado e captura mobile passaram; modelos com menos de 20 amostras aparecem como validação pendente."
metadata:
	created_by: "main_agent"
	version: "1.0"
	test_sequence: 7
	run_ui: true
test_plan:
	current_focus:
		- "Integração do script STAR MILLION para entradas reais"
	stuck_tasks: []
	test_all: false
	test_priority: "high_first"
agent_communication:
	- agent: "main"
		message: "A implementação e a validação do frontend concluíram. Estou preparando o ambiente Python para rodar o teste isolado da API; o feed ao vivo não deve ser necessário porque os dados são simulados no teste."
	- agent: "main"
		message: "Teste isolado da API concluído: 2 passaram; a rota não exigiu acesso ao feed real."
	- agent: "main"
		message: "Monitor atualizado para incluir a vela corrente e exibir horários BRT; 4 testes da API, TypeScript, ESLint focado e diff check passaram."
	- agent: "main"
		message: "Logo vetorial adicionada ao cabeçalho do robô; conferida em desktop e celular com agent-browser."
	- agent: "main"
		message: "Logo ajustada para menor, fundo preto e escrita laranja; captura mobile, TypeScript, ESLint e diff check passaram."
	- agent: "main"
		message: "Modo agressivo verificado com 19 testes backend; nenhum limite financeiro ou modo de conta foi alterado."
	- agent: "main"
		message: "Adicionado painel IA por ativo com conexão e status do modelo; a interface esclarece que scripts rodam no Agon e não são instalados na corretora."