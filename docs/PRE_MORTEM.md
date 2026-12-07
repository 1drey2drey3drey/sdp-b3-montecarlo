# Pre-mortem — Tema D (Monte Carlo B3)

**Data:** 07/12/2026
**Base:** código, scripts de `infra/`, `STATUS_E_PROXIMOS_PASSOS.md`, enunciado do projeto e material de apoio. Uma medição local de tempo por lote. **Nada foi executado na AWS.**

**Premissa:** a apresentação já passou e a nota ficou bem abaixo do esperado. As causas abaixo estão em ordem da mais grave para a menos grave.

---

## 🔴 1. O teste de falha não aconteceu como o enunciado pede

**Peso:** 0,4 ponto na apresentação, multiplicado pelo resultado da arguição.

- **Evidência:** um lote de 50 mil cenários com 3 ativos levou **0,65 s** num core de desktop (com 8 ativos, 1,56 s). Na `t3.micro` a estimativa é de 1 a 1,5 s por lote. É uma extrapolação, não uma medição. Com 2 workers, o pedido de 1M de cenários deve terminar em **~15 a 25 s**, abaixo dos 30 s exigidos pelo enunciado.
- **Janela humana curta:** o CLI consulta a situação a cada 2 s. Até alguém ver a dica, copiar o ID e rodar `aws ec2 terminate-instances` no Git Bash, metade dos lotes já terminou. O risco real é o pedido acabar antes de a instância morrer.
- **Comportamento incerto no encerramento:** o systemd manda SIGTERM para todo o grupo de processos, o que mata os filhos do `ProcessPoolExecutor`. O lote volta para a fila só depois dos 45 s do `VisibilityTimeout`. Se o worker estiver ocioso no long polling, não há lote em voo para recuperar. A narrativa da apresentação não pode depender de ver a reentrega.
- **Mitigação:**
  - Usar uma carga maior no teste de falha, por exemplo `--cenarios 3000000 --lotes 60`. O enunciado diz "pelo menos" 1M, e esses valores cabem nos limites da API (máximo de 150 mil cenários por lote).
  - Deixar o comando de terminate pronto no terminal 2, com o ID lido de `infra/.deploy_state.env`.
  - Medir isso na **primeira** sessão AWS, não no ensaio final.

## 🔴 2. A arguição derrubou a nota da apresentação

**Peso:** multiplicador de 0,5 a 1,0 sobre 1,7 ponto.

O enunciado diz que "trecho que a equipe não consiga explicar não pontua". Trechos de maior risco:

- `TransactWriteItems` e leitura de `CancellationReasons` em `servico-entrada/db.py`
- VaR 95%, VaR 99% e CVaR calculados a partir do histograma esparso em `servico-entrada/agregador.py`
- Decomposição de Cholesky e drift `μ − σ²/2` em `servico-trabalho/monte_carlo.py`
- Reenfileiramento quando o pedido fica em `ENFILEIRANDO` por mais de 5 s (`servico-entrada/app.py`)
- Recuperação de crash entre a gravação no S3 e o callback (`servico-trabalho/worker.py`)
- Seed determinística via sha256
- Leitura de metadados da EC2 via IMDSv2

**Mitigação:** cada integrante percorre o código inteiro, não só a própria parte, porque uma das duas perguntas é sobre a parte de outro colega.

## 🟠 3. A seção 9 do documento é inconsistente com a realidade

`docs/documento-arquitetura.md` (seção 9) cita só "Antigravity (Google Gemini)". O mesmo trecho afirma que as "medições reais" já "foram conduzidas e validadas", mas elas ainda não existem. Se outras ferramentas de IA forem usadas (por exemplo, Claude), elas precisam constar. Uma inconsistência descoberta na arguição vira um problema de honestidade.

## 🟠 4. O primeiro deploy real virou a véspera

Tudo foi validado localmente. Ainda não foram testados na AWS:

- o user-data em Amazon Linux 2023 (`python3.11`, `pip install numpy` numa máquina com 1 GB de RAM)
- as permissões da `LabRole` para transações do DynamoDB
- a criação do ALB no Learner Lab
- o cooldown de 60 s para recriar a fila SQS depois do `remover.sh`

**Mitigação:** reservar pelo menos duas sessões do Learner Lab antes do dia da apresentação.

## 🟠 5. Lote preso em 19/20 para sempre

O `VisibilityTimeout` é de 45 s, sem heartbeat (`change_message_visibility`), com DLQ depois de 3 recebimentos. Se a `t3.micro` ficar sem crédito de CPU, ou se o lote for pesado (150 mil cenários × 8 ativos × 504 dias), o lote passa de 45 s. Ele é reprocessado em dobro e depois cai na DLQ. **Nenhum código marca a simulação como falha**: ela fica `EM_ANDAMENTO` indefinidamente.

A probabilidade é baixa a média, mas o efeito na demonstração seria fatal.

## 🟡 6. Perguntas de segurança na arguição (R8)

- `PUT /interno/simulacoes/{id}/lotes/{lote}` é público via ALB (porta 80 aberta para `0.0.0.0/0`). Qualquer pessoa pode injetar o resultado falso de um lote ainda não processado.
- O R8 diz que "o banco aceita conexões só do grupo de segurança dos serviços", mas o DynamoDB não tem security group. É preciso explicar que o controle é feito via IAM/`LabRole`, e que a `LabRole` é ampla. Por isso, ser "dono dos dados" é uma convenção entre os serviços, não algo imposto pela AWS.

## 🟡 7. Speedup R2 decepcionante e difícil de defender

- Lotes de cerca de 1 s são dominados por custo fixo: criação do pool de processos a cada lote, gravação no S3, 3 a 4 chamadas ao DynamoDB e o callback via ALB.
- A `t3.micro` tem 2 vCPUs, que são 1 core físico com hyperthreading.
- Na medição local com 3 ativos, 2 processos foram **mais lentos** que 1 (0,75 s contra 0,65 s).

**Mitigação:** preparar a explicação antes que o professor pergunte.

## 🟡 8. PDF passou de 8 páginas ou saiu com código cru

O documento tem cerca de 2.500 palavras, 9 seções com tabelas e 2 diagramas em 300 DPI. Há também um bloco `mermaid` na seção 2 que vira texto cru no PDF.

**Mitigação:** remover o bloco `mermaid` (o PNG já cobre o diagrama), exportar cedo e contar as páginas.

## 🟡 9. Logística do dia

- **Credenciais:** as do Learner Lab expiram em cerca de 4 h.
- **Deploy do zero:** se o `remover.sh` rodou antes, o deploy completo leva de 3 a 5 min, mais 60 a 90 s de user-data e o cooldown da SQS.
- **Tempo da falha:** a parte de falha tem 2,5 min e a recuperação sozinha leva cerca de 45 a 60 s. Um tropeço estoura o tempo (−0,1).
- **Gravação de backup:** é aceitável como último recurso, mas vale metade dos pontos em comunicação, dados e falhas.
- **Dados:** vêm do Yahoo Finance (tickers `.SA`), não diretamente da B3. Dá para defender, mas tenham a resposta pronta.

---

## O que provavelmente não vai falhar

- A idempotência do `POST /simulacoes` e dos callbacks
- A leitura forte no primário (`ConsistentRead=True`) contra a leitura eventual no GSI `gsi-ranking`
- Os scripts de implantação e remoção
- A ausência de credenciais no repositório

O desenho está sólido. O risco está na execução real e na defesa oral.

## As 3 ações desta semana

1. Primeiro deploy real e medição do tempo de 1M de cenários. Se ficar abaixo de 30 s, definir a carga do teste de falha.
2. Simulado de arguição cruzada usando a lista do item 2.
3. Corrigir a seção 9 e exportar o PDF para checar as páginas.

## Itens que podem ser corrigidos no código

- **Item 1:** carga padrão maior no `teste-falha` e comando de terminate pré-montado a partir de `infra/.deploy_state.env`.
- **Item 5:** heartbeat de visibilidade no worker e status de falha quando um lote vai para a DLQ.
- **Item 6:** segredo compartilhado no cabeçalho do `PUT /interno/...`, ou regra no ALB bloqueando esse caminho para tráfego externo.
