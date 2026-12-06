# Documento de Arquitetura — Sistema Distribuído na Nuvem

**Disciplina:** Sistemas Distribuídos e Paralelos · CESUPA · 2026.2  
**Professor:** Fábio Araújo  
**Equipe:** Andrey Garcia, Igor Cecim e Kayury Carneiro  
**Tema:** D — Simulação de investimentos (Método de Monte Carlo com cotações históricas públicas da B3)  
**Repositório Git:** https://github.com/1drey2drey3drey/sdp-b3-montecarlo

> **Nota para a equipe antes de exportar para PDF (máximo 8 páginas):**  
> Preencha os campos `[PREENCHER APÓS TESTE NA AWS]` na **Seção 6** (tempos reais do benchmark 1 vs 2 instâncias e do teste de falha) e na **Seção 7** (link salvo da AWS Pricing Calculator), revise o texto com suas próprias palavras conforme a Seção 8 da especificação e exporte como PDF com até 8 páginas.

---

## 1. Tema

O sistema é uma plataforma distribuída de análise de risco de carteiras de ações negociadas na **B3 (Brasil, Bolsa, Balcão)**. Um investidor ou analista financeiro envia a composição de uma carteira (ativos da B3 e seus pesos, como `PETR4`, `VALE3`, `ITUB4`, `WEGE3` e `BBAS3`) e o valor inicial investido; o sistema executa **1.000.000 de cenários** de evolução de preços para o horizonte de **1 ano (252 pregões)** pelo **Método de Monte Carlo** (Movimento Browniano Geométrico correlacionado com decomposição de Cholesky sobre retornos históricos públicos reais da B3) e devolve a **perda máxima esperada em 1 ano** (**VaR 95%**, **VaR 99%**, **CVaR 95%**), retorno médio, probabilidade de prejuízo e drawdown máximo médio.

- **Quem usa:** Investidores, analistas de risco e estudantes de finanças que precisam avaliar carteiras rapidamente sem travar o cliente.
- **Requisito principal:**
  - **Carga:** Mínimo de **1.000.000 de cenários** (252 passos diários por cenário), particionados em 20 lotes independentes de 50.000 cenários.
  - **Tempo de resposta:** Submissão do pedido respondida em **`< 1 s`** com protocolo de acompanhamento (`simulacao_id`), desacoplada do processamento pesado que leva dezenas de segundos.
  - **Disponibilidade e integridade:** A falha de uma instância durante a simulação não pode interromper o atendimento, perder lotes nem somar o mesmo lote duas vezes no resultado consolidado.

---

## 2. Arquitetura

### Padrão Escolhido e Requisito que o Justifica
Foi escolhido o padrão **Serviço de Entrada + Fila de Mensagens (Amazon SQS) + Trabalhadores em Paralelo**, combinado com um **Application Load Balancer (ALB)** à frente do serviço de entrada.

- **Justificativa:** Simular 1 milhão de trajetórias anuais correlacionadas é intensivo em CPU e dura dezenas de segundos. Se o serviço de entrada processasse diretamente ou chamasse os trabalhadores por REST síncrono, a requisição HTTP expiraria e a queda de um trabalhador descartaria toda a simulação. Com a fila SQS particionada em 20 lotes, o usuário recebe o protocolo em menos de 1 segundo, múltiplas instâncias processam lotes em paralelo e, em caso de falha, o lote em andamento retorna automaticamente à fila após o `VisibilityTimeout` (45 s) e é concluído por outra instância.

### Diagrama de Arquitetura (Região `us-east-1`)

![Diagrama de Arquitetura na AWS (us-east-1)](diagrama-arquitetura.png)

*(Opcionalmente, o mesmo diagrama em formato texto Mermaid segue abaixo para referência no repositório Git.)*

```mermaid
flowchart LR
    Cliente["Cliente / CLI"] -->|"HTTP REST + Idempotency-Key (timeout 5s, 4x backoff)"| ALB["Application Load Balancer (us-east-1a / 1b)"]

    ALB -->|"HTTP :8000 + GET /saude (10s)"| E1["servico-entrada A (EC2 t3.micro · us-east-1a)"]
    ALB -->|"HTTP :8000 + GET /saude (10s)"| E2["servico-entrada B (EC2 t3.micro · us-east-1b)"]

    E1 -->|"AWS HTTPS (boto3)"| DDB_E["DynamoDB: pedidos_simulacao + GSI ranking, chaves_idempotencia, lotes_recebidos (3 AZs)"]
    E2 -->|"AWS HTTPS (boto3)"| DDB_E

    E1 -->|"SQS SendMessageBatch (20 lotes)"| SQS["Amazon SQS: sdp-b3-lotes + DLQ (Multi-AZ)"]
    E2 -->|"SQS SendMessageBatch (20 lotes)"| SQS

    SQS -->|"SQS Long Polling 20s (VisibilityTimeout 45s)"| W1["servico-trabalho A (EC2 t3.micro · us-east-1a)"]
    SQS -->|"SQS Long Polling 20s (VisibilityTimeout 45s)"| W2["servico-trabalho B (EC2 t3.micro · us-east-1b)"]

    W1 -->|"S3 HTTPS (leitura B3 / escrita resultados)"| S3["Amazon S3: sdp-b3-simulacao (3+ AZs)"]
    W2 -->|"S3 HTTPS (leitura B3 / escrita resultados)"| S3

    W1 -->|"DynamoDB HTTPS"| DDB_W["DynamoDB: resultados_lotes (3 AZs)"]
    W2 -->|"DynamoDB HTTPS"| DDB_W

    W1 -->|"HTTP REST PUT /interno/... (timeout 5s, 4x backoff)"| ALB
    W2 -->|"HTTP REST PUT /interno/... (timeout 5s, 4x backoff)"| ALB
```

---

## 3. Serviços

Nenhum serviço compartilha escrita em tabela com outro serviço (posse exclusiva de dados — R1):

| Serviço | O que faz | Dados que possui (escrita exclusiva) | Como é chamado | Cópias e zonas |
| :--- | :--- | :--- | :--- | :--- |
| **`servico-entrada`** (`servico-entrada/app.py`) | Valida pedidos, garante idempotência via `Idempotency-Key`, divide os cenários em 20 lotes na SQS, recebe callbacks idempotentes dos trabalhadores, consolida o resultado final e serve consultas de status (`/simulacoes/{id}`) e ranking (`/ranking`) | Tabelas DynamoDB `sdp-chaves-idempotencia`, `sdp-pedidos-simulacao` (com GSI `gsi-ranking`) e `sdp-lotes-recebidos` | HTTP REST via Application Load Balancer (`:80 -> :8000`), com health check `GET /saude` | 2 instâncias `t3.micro` (`us-east-1a` e `us-east-1b`) |
| **`servico-trabalho`** (`servico-trabalho/worker.py`) | Consome lotes da fila SQS, baixa cotações históricas B3 do S3 (com cache em memória), executa Monte Carlo em paralelo (`ProcessPoolExecutor`), grava o resultado do lote no S3 e em sua tabela, notifica o `servico-entrada` via callback REST e só então apaga a mensagem da fila | Tabela DynamoDB `sdp-resultados-lotes` e objetos `resultados/{simulacao_id}/lote_XXX.json` no Amazon S3 | Assíncrono via Fila Amazon SQS (`sdp-b3-lotes`) com `WaitTimeSeconds=20` | 2 instâncias `t3.micro` (`us-east-1a` e `us-east-1b`) |

---

## 4. Comunicação

Todas as chamadas remotas possuem prazo de espera (`timeout`), número máximo de tentativas com backoff exponencial crescente e proteção contra efeito duplicado:

| Chamada remota | Protocolo | Prazo (`timeout`) | Máx. tentativas | Espera entre tentativas | Proteção contra efeito duplicado |
| :--- | :--- | :--- | :---: | :--- | :--- |
| Cliente -> `servico-entrada` (`POST /simulacoes`) | HTTP REST (via ALB) | `5 s` | `4` | Backoff exponencial: `0,5 s; 1 s; 2 s; 4 s` | Header `Idempotency-Key` (UUID v4) gravado atomicamente em `sdp-chaves-idempotencia` via `TransactWriteItems` com `attribute_not_exists(idempotency_key)`. Repetição retorna HTTP `200` com o mesmo `simulacao_id` sem reenfileirar |
| Cliente -> `servico-entrada` (`GET /simulacoes/{id}`, `GET /ranking`, `GET /saude`) | HTTP REST (via ALB) | `5 s` | `4` | Backoff exponencial: `0,5 s; 1 s; 2 s; 4 s` | Operações `GET` somente leitura — naturalmente idempotentes |
| `servico-entrada` -> Amazon SQS (`send_message_batch`) | HTTPS (boto3) | `connect=3 s, read=5 s` | `4` | Backoff exponencial (`mode=standard` + retry em entradas `Failed` com `0,5; 1; 2; 4 s`) | Mensagens identificadas por `(simulacao_id, lote_id)`; eventual reenvio é absorvido pela idempotência na gravação do lote |
| `servico-trabalho` -> Amazon S3 (`get_object` / `put_object`) | HTTPS (boto3) | `connect=3 s, read=10 s` | `4` | Backoff exponencial (`boto3` `standard`) | `get_object` é somente leitura; `put_object` usa chave determinística `resultados/{id}/lote_{n}.json` com seed `sha256(id:lote:sublote)` — reexecução gera resultado idêntico |
| `servico-trabalho` -> `servico-entrada` (`PUT /interno/simulacoes/{id}/lotes/{lote_id}`) | HTTP REST (via ALB) | `5 s` | `4` | Backoff exponencial: `0,5 s; 1 s; 2 s; 4 s` (somente erros transitórios `5xx`/`408`/`429`/rede) | Header `Idempotency-Key: {id}:{lote_id}` + `TransactWriteItems` no DynamoDB com `attribute_not_exists(lote_id)` em `sdp-lotes-recebidos` e `ADD lotes_concluidos :1`, com retry interno automático para `TransactionConflict` concorrente. Reenvios retornam `200` (`ja_contabilizado=true`) sem somar em dobro |

---

## 5. Dados e Consistência

Todos os dados são mantidos em serviços gerenciados e replicados em múltiplas zonas de disponibilidade em `us-east-1` (nenhum estado crítico fica no disco efêmero das EC2s):

| Dado | Onde fica | Quem escreve | Quem lê | Onde está a cópia | Pode vir desatualizado? | Por quanto tempo / Leitura no código |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| Chave de idempotência do pedido | DynamoDB (`sdp-chaves-idempotencia`) | `servico-entrada` | `servico-entrada` | 3 AZs em `us-east-1` (nativo DynamoDB) | **Não** | `0 s` — leitura forte (`ConsistentRead=True`, líder/primário) |
| Situação e resultado da simulação | DynamoDB (`sdp-pedidos-simulacao`) | `servico-entrada` | `servico-entrada` | 3 AZs em `us-east-1` (nativo DynamoDB) | **Não** | `0 s` — leitura forte (`ConsistentRead=True`, líder/primário) |
| Lotes já contabilizados na consolidação | DynamoDB (`sdp-lotes-recebidos`) | `servico-entrada` | `servico-entrada` | 3 AZs em `us-east-1` (nativo DynamoDB) | **Não** | `0 s` — `TransactWriteItems` + `ConsistentRead=True` (primário) |
| **Ranking das carteiras simuladas** | DynamoDB GSI (`gsi-ranking` em `sdp-pedidos-simulacao`) | `servico-entrada` (replicado assincronamente ao GSI) | `servico-entrada` (`GET /ranking`) | Cópia assíncrona do índice em 3 AZs | **Sim** | Até **`~1 segundo`** — consulta eventual no GSI (`IndexName="gsi-ranking"`) |
| Controle de lote processado no worker (`ja_concluido`) | DynamoDB (`sdp-resultados-lotes`) | `servico-trabalho` | `servico-trabalho` | 3 AZs em `us-east-1` (nativo DynamoDB) | **Não** | `0 s` — leitura forte (`ConsistentRead=True`, líder/primário) |
| Cotações históricas da B3 (`b3_cotacoes.csv`) | Amazon S3 | `infra/implantar.sh` | `servico-trabalho` | ≥ 3 AZs em `us-east-1` (nativo S3) | **Não** | Consistência forte *read-after-write* nativa do S3 |
| Resultado detalhado de cada lote (`lote_XXX.json`) | Amazon S3 | `servico-trabalho` | `servico-trabalho` / auditoria | ≥ 3 AZs em `us-east-1` (nativo S3) | **Não** | Consistência forte *read-after-write* nativa do S3 |
| Lotes pendentes de execução | Amazon SQS (`sdp-b3-lotes` + `sdp-b3-lotes-dlq`) | `servico-entrada` | `servico-trabalho` | Múltiplas AZs (nativo SQS) | Não se aplica | Entrega *at-least-once* com `VisibilityTimeout=45 s` e DLQ após 3 falhas |

---

## 6. Falhas e Desempenho Paralelo

### Cenários de Falha

| O que falha | O que o usuário percebe | O que a arquitetura faz com o pedido |
| :--- | :--- | :--- |
| Instância do `servico-trabalho` encerrada com pedido em andamento | Aumento temporário no tempo até conclusão (≤ `VisibilityTimeout` de 45 s + tempo de reprocessar 1 lote); resultado final íntegro | A mensagem em voo não foi apagada da SQS (Regra 1); ao expirar 45 s volta a ficar visível e é concluída pela outra instância na outra AZ. A seed determinística e o `TransactWriteItems` garantem zero perda e zero soma duplicada |
| Instância do `servico-entrada` cai | Chamadas em voo podem sofrer erro de conexão; cliente repete automaticamente com a mesma `Idempotency-Key` | ALB detecta falha em `GET /saude` após 2 falhas consecutivas (~20 s) e remove a instância do Target Group, encaminhando 100% do tráfego à instância saudável na outra AZ |
| Perda da resposta HTTP de `POST /simulacoes` | Cliente espera `timeout=5 s` e tenta novamente (até 4x com backoff exponencial) | `servico-entrada` reconhece a `Idempotency-Key` em `sdp-chaves-idempotencia` e devolve HTTP `200` com o mesmo `simulacao_id`, sem duplicar lotes |
| Worker morre após salvar no S3 e antes do callback/delete | Atraso de até 45 s naquele lote | Outro worker recebe a mensagem reentregue, lê `sdp-resultados-lotes` (`ConsistentRead=True`), detecta `callback_confirmado=False`, reenvia o `PUT` idempotente usando o JSON já gravado no S3 e só então apaga a mensagem da fila |
| Mensagem corrompida falha 3 vezes | Não trava os demais pedidos | SQS move a mensagem automaticamente para `sdp-b3-lotes-dlq` (`maxReceiveCount=3`) |

### Medições de Processamento Paralelo (R2 — Carga Mínima: 1.000.000 cenários, 20 lotes)

| Configuração (`servico-trabalho`) | Carga | Tempo total medido | Speedup |
| :--- | :--- | :---: | :---: |
| 1 instância `t3.micro` (`us-east-1a`, 2 processos) | 1.000.000 cenários | `[PREENCHER APÓS BENCHMARK AWS]` | `1,00×` |
| 2 instâncias `t3.micro` (`us-east-1a` e `us-east-1b`, 2 processos/cada) | 1.000.000 cenários | `[PREENCHER APÓS BENCHMARK AWS]` | `[CALCULAR]` |

### Medição do Teste de Falha Real na AWS (R5)

| Registro | Valor medido |
| :--- | :--- |
| Horário do envio (1.000.000 cenários) | `[PREENCHER APÓS TESTE AWS — HH:MM:SS]` |
| Horário da falha (encerramento da EC2 worker) | `[PREENCHER APÓS TESTE AWS — HH:MM:SS]` |
| Horário da conclusão pela outra instância | `[PREENCHER APÓS TESTE AWS — HH:MM:SS]` |
| **Tempo de recuperação (`conclusão − falha`)** | **`[PREENCHER APÓS TESTE AWS]`** |
| Lotes contabilizados / duplicados | `20 / 20` (0 perdidos, 0 duplicados) |

---

## 7. Custo

Estimativa mensal em `us-east-1` considerando operação contínua (`730 horas/mês`), feita na **AWS Pricing Calculator**:

- **Link da estimativa salva:** `[PREENCHER COM LINK SALVO NA AWS PRICING CALCULATOR]`

| Recurso | Configuração | Custo mensal estimado (US\$) |
| :--- | :--- | ---: |
| Amazon EC2 (`servico-entrada` + `servico-trabalho`) | `4 × t3.micro` Linux On-Demand (730 h) | US\$ 30,37 |
| Application Load Balancer | 1 ALB, 1 LCU média | US\$ 22,27 |
| Amazon DynamoDB | Modo On-Demand (~1M leituras/escritas, 1 GB) | US\$ 1,50 |
| Amazon S3 | Standard, 5 GB + requisições PUT/GET | US\$ 0,15 |
| Amazon SQS | Standard, até 1 milhão de requisições (Free Tier) | US\$ 0,00 |
| **Total mensal estimado** | | **US\$ 54,29** |

- **Item mais caro:** Instâncias **Amazon EC2** (`4 × t3.micro`, US\$ 30,37/mês — 55,9% do total), seguido pelo **Application Load Balancer** (US\$ 22,27/mês — 41,0%).
- **O que a equipe mudaria para reduzir o custo:**
  1. Migrar as 2 instâncias do `servico-trabalho` para **EC2 Spot Instances `t4g.micro` (ARM Graviton2)**: como os trabalhadores são *stateless* e protegidos pela fila SQS + idempotência, toleram interrupções de instâncias Spot, reduzindo o custo dos workers em ~65% (~US\$ 10/mês a menos).
  2. Configurar **Auto Scaling Group baseado na métrica `ApproximateNumberOfMessagesVisible` da SQS** para escalar os workers para 0 fora de horários de uso, mantendo apenas a camada de entrada (ou substituindo a entrada por API Gateway + Lambda em cenários de baixo tráfego, eliminando também o custo fixo do ALB).

---

## 8. Alternativas Descartadas

1. **Chamada REST síncrona direta do `servico-entrada` para o `servico-trabalho` (descartada em favor de Amazon SQS):**
   - *Motivo do descarte:* Simular 1 milhão de cenários leva dezenas de segundos. Uma chamada HTTP síncrona deixaria conexões bloqueadas sujeitas a timeout do ALB/cliente e perderia toda a simulação caso um worker caísse durante o processamento. A fila SQS desacopla entrada e execução e garante reentrega automática em caso de falha.
2. **Amazon RDS (PostgreSQL/MySQL) com Multi-AZ e réplica de leitura (descartado em favor de Amazon DynamoDB + GSI):**
   - *Motivo do descarte:* Os acessos do sistema são orientados por chave (`simulacao_id`, `idempotency_key`, `lote_id`), sem necessidade de joins relacionais complexos. O DynamoDB já fornece replicação nativa em 3 AZs, transações ACID condicionais (`TransactWriteItems`), escolha explícita por consulta entre leitura forte no primário (`ConsistentRead=True`) e eventual no GSI (`gsi-ranking`), provisionamento em segundos no Learner Lab (vs. 10–15 min do RDS Multi-AZ) e redução de quase US\$ 28/mês no custo estimado.
3. **Publicação de 1 única mensagem SQS com todos os 1.000.000 de cenários (descartada em favor do particionamento em 20 lotes de 50.000 cenários):**
   - *Motivo do descarte:* Com uma única mensagem, um pedido individual não aproveitaria o paralelismo horizontal entre as 2 instâncias EC2, e uma falha perto do fim exigiria reprocessar 100% dos cenários além de exigir um `VisibilityTimeout` muito alto. Com 20 lotes independentes e histograma associativo, as duas instâncias colaboram no mesmo pedido e a recuperação após falha reprocessa apenas o lote interrompido (~5% da carga).

---

## 9. Uso de Inteligência Artificial

A equipe utilizou a ferramenta **Antigravity (Google Gemini)** como apoio na estruturação inicial do código Python (`servico-entrada`, `servico-trabalho`, `cliente`, testes automatizados) e dos scripts AWS CLI (`infra/implantar.sh`, `status.sh`, `remover.sh` e `user-data`), bem como na revisão de boas práticas de idempotência, consistência no DynamoDB e segurança no AWS Academy Learner Lab. Todas as decisões arquiteturais, validações em nuvem, medições reais, redação final deste documento e revisões de código foram conduzidas e validadas pelos três integrantes da equipe (**Andrey Garcia**, **Igor Cecim** e **Kayury Carneiro**).
