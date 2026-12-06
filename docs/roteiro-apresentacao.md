# Roteiro da Apresentação (10 minutos) e Guia de Arguição

- **Tema D:** Simulação de investimentos na B3 (Monte Carlo — 1 milhão de cenários)
- **Equipe:** Andrey Garcia, Igor Cecim e Kayury Carneiro
- **Regra de ouro:** Apresentação vale **1,7 de 3,0 pontos** e é multiplicada pela arguição individual (`1,0` = 2 acertos, `0,75` = 1 acerto, `0,5` = 0 acertos). Uma das 2 perguntas individuais é sobre uma parte que **outro integrante** apresentou.

---

## Preparação Antes da Sala (15 min antes)

1. Iniciar sessão no **AWS Academy Learner Lab** (`us-east-1`).
2. Executar `./infra/implantar.sh` (salvar a saída no terminal visível com o horário!).
3. Executar `./infra/status.sh` e confirmar:
   - 2 instâncias `servico-entrada` (`us-east-1a`, `us-east-1b`) com status **`healthy`** no Target Group do ALB.
   - 2 instâncias `servico-trabalho` (`us-east-1a`, `us-east-1b`) em estado **`running`**.
4. Deixar abertas 4 abas no navegador/terminal:
   - Terminal 1: saída do `implantar.sh` + `status.sh` + comandos do `cliente/cli.py`.
   - Terminal 2: pronto para `aws ec2 terminate-instances --instance-ids <ID>` no teste de falha.
   - Console AWS (aba 1): **EC2 -> Instances** (mostrando as 4 instâncias e colunas *Availability Zone* e *Instance state*).
   - Console AWS (aba 2): **DynamoDB -> Tables** (mostrando `sdp-pedidos-simulacao` e a aba *Indexes* com `gsi-ranking`) + **S3** (`resultados/` e `dados/b3_cotacoes.csv`).
   - Aba 3: **Documento de arquitetura (PDF)** aberto no diagrama + **Link salvo da AWS Pricing Calculator**.

---

## Cronograma Exato (10 minutos — nesta ordem obrigatória)

### 1. Implantação — `1 min` (**Andrey Garcia**)
- **Tela:** Terminal com saída do `./infra/implantar.sh` (mostrando horário da execução) e `./infra/status.sh`.
- **O que falar:**
  - Todos os recursos (S3, 4 tabelas DynamoDB, SQS + DLQ, Security Groups, ALB e 4 EC2s em `us-east-1a` e `us-east-1b`) são criados/religados por script idempotente (`infra/implantar.sh`), sem passos manuais no console.
  - Segurança (R8): zero credenciais no repositório, acesso AWS via `LabInstanceProfile` (`LabRole`), SSH restrito ao IP `/32` da equipe e porta `8000` restrita ao Security Group do ALB.

### 2. Arquitetura — `2 min` (**Andrey Garcia**)
- **Tela:** Diagrama de arquitetura (Seção 2 do PDF).
- **O que falar:**
  - **Requisito do Tema D:** Simular 1 milhão de cenários (252 pregões B3) leva dezenas de segundos; o usuário não pode esperar com conexão HTTP aberta nem perder o cálculo se uma instância cair.
  - **Padrão escolhido:** Serviço de Entrada (2 EC2s atrás de ALB) + Fila SQS + Serviço de Trabalho (2 EC2s consumindo 20 lotes em paralelo, usando `ProcessPoolExecutor` nos vCPUs).
  - **Posse de dados (R1):** Nenhum banco/tabela é gravado pelos dois serviços: `servico-entrada` é dono exclusivo de `sdp-pedidos-simulacao`, `sdp-chaves-idempotencia` e `sdp-lotes-recebidos`; `servico-trabalho` é dono exclusivo de `sdp-resultados-lotes` e `s3://.../resultados/`.
  - **Alternativas descartadas:** (a) REST síncrono Entrada -> Trabalho (timeout e perda do pedido na falha); (b) RDS Multi-AZ (custo maior e 10–15 min de provisionamento vs DynamoDB 3-AZ nativo para acesso por chave).

### 3. Comunicação — `2 min` (**Igor Cecim**)
- **Tela:** Terminal executando ao vivo:
  ```bash
  py cliente/cli.py testar-idempotencia --url http://<URL_ALB> --aguardar
  ```
- **O que mostrar e falar:**
  - Mostrar a 1ª chamada retornando `HTTP 201 Created` (`duplicado=false`) em `< 1 s` e a 2ª chamada com a **mesma `Idempotency-Key`** retornando `HTTP 200 OK` (`duplicado=true`) com o **mesmo `simulacao_id`**, sem criar novo pedido nem duplicar lotes na SQS.
  - Explicar o contrato R3 em todas as chamadas remotas: `timeout=5 s`, `4` tentativas com backoff exponencial (`0,5 s; 1 s; 2 s; 4 s`) tanto no cliente quanto no callback `PUT /interno/simulacoes/{id}/lotes/{lote_id}` do trabalhador.
  - Mostrar o pedido atravessando os serviços e sendo concluído com `10/10` lotes sem soma em dobro (`TransactWriteItems` com `attribute_not_exists(lote_id)`).

### 4. Dados — `1,5 min` (**Igor Cecim**)
- **Tela:** Console AWS (DynamoDB + S3 + SQS) e comando `py cliente/cli.py ranking --url http://<URL_ALB>`.
- **O que mostrar e falar:**
  - Replicação nativa em múltiplas zonas (`us-east-1`): DynamoDB em **3 AZs**, S3 em **≥ 3 AZs**, SQS em **múltiplas AZs**.
  - Mostrar a tabela `sdp-pedidos-simulacao` e a aba **Indexes (`gsi-ranking`)** no Console DynamoDB.
  - **Consistência (R4):**
    - *Precisa da versão mais recente (vai ao primário):* status da simulação, idempotência e contagem de lotes usam **`ConsistentRead=True`** (líder da partição).
    - *Pode vir desatualizado (até ~1 s):* ranking de carteiras (`GET /ranking`) lê do **GSI `gsi-ranking`**, replicado assincronamente (consistência eventual).
    - Cotações B3 e resultados detalhados ficam no S3 (consistência forte *read-after-write*).

### 5. Falha — `2,5 min` (**Kayury Carneiro**)
- **Tela:** Console EC2 (mostrando `trabalho-a` em `1a` e `trabalho-b` em `1b`) + Terminal 1 (`teste-falha`) + Terminal 2 (`aws ec2 terminate-instances`).
- **Passo a passo ao vivo:**
  1. Mostrar as 2 instâncias `servico-trabalho` em `running` (`us-east-1a` e `us-east-1b`).
  2. Rodar `py cliente/cli.py teste-falha --url http://<URL_ALB> --cenarios 1000000 --lotes 20`.
  3. Mostrar os primeiros lotes chegando com os IDs das duas instâncias (`i-xxxx (us-east-1a)` e `i-yyyy (us-east-1b)`).
  4. **Com o pedido em andamento**, rodar no Terminal 2 `aws ec2 terminate-instances --instance-ids <ID_TRABALHO_A>` e apertar **ENTER** no Terminal 1 para marcar o **Horário da falha**.
  5. Explicar enquanto aguarda (`VisibilityTimeout=45 s`): a mensagem em voo não foi apagada (Regra 1: `delete_message` só ocorre após salvar no S3 e confirmar o callback); após expirar os 45 s, volta automaticamente à fila e o worker em `us-east-1b` conclui todos os **20/20 lotes** (1.000.000 cenários exatos, sem perda e sem duplicação).
  6. Ler em voz alta a tabela impressa no final: **Horário do envio, Horário da falha, Horário da conclusão e Tempo de recuperação**.

### 6. Custo — `1 min` (**Kayury Carneiro**)
- **Tela:** Estimativa salva na AWS Pricing Calculator / Seção 7 do PDF.
- **O que falar:**
  - Custo mensal estimado (`us-east-1`, 730 h): ~**US\$ 54,29/mês** (EC2 `4 × t3.micro` ~US\$ 30,37; ALB ~US\$ 22,27; DynamoDB ~US\$ 1,50; S3 ~US\$ 0,15; SQS US\$ 0,00).
  - **Item mais caro:** Instâncias EC2 (seguido do ALB).
  - **Proposta de redução:** Workers em **Spot Instances `t4g.micro` (ARM)** + **Auto Scaling pela profundidade da fila SQS**, aproveitando que os trabalhadores são *stateless* e tolerantes a interrupção via SQS.

---

## Checklist Anti-Penalidade (Seção 7)

- [ ] Demonstração 100% **ao vivo** (sem gravação nem prints).
- [ ] Serviços em **instâncias EC2 separadas** comunicando pela rede (REST e SQS).
- [ ] Instância encerrada **durante o processamento** de um pedido > 30 s (nunca antes).
- [ ] Recursos criados 100% por **`infra/implantar.sh`** (nada criado à mão no console).
- [ ] **Zero credenciais** no código, scripts ou histórico Git.
- [ ] Tempo total **≤ 10 minutos** (estouro > 2 min zera o item de tempo).
- [ ] Após a apresentação, executar **`./infra/remover.sh`** para limpar a AWS.

---

## Perguntas Prováveis na Arguição Individual (Estudar os 3!)

1. **Por que vocês usaram `TransactWriteItems` ao registrar um lote concluído no `servico-entrada`?**
   - Para garantir atomicidade entre inserir `(simulacao_id, lote_id)` em `sdp-lotes-recebidos` (com `attribute_not_exists(lote_id)`) e incrementar `lotes_concluidos` em `sdp-pedidos-simulacao`. Se o SQS entregar o mesmo lote duas vezes ou o worker repetir o callback, a transação falha na condição e o lote **não é somado em dobro**.
2. **O que acontece se o worker gravar no S3 e morrer antes de chamar o callback `PUT` ou `delete_message`?**
   - A mensagem volta à fila após `VisibilityTimeout=45 s`. Outro worker pega o lote, consulta `sdp-resultados-lotes` com `ConsistentRead=True`, vê `callback_confirmado=False`, baixa o JSON já salvo no S3, reenvia o callback idempotente, marca confirmado e apaga a mensagem SQS.
3. **Por que `GET /simulacoes/{id}` usa `ConsistentRead=True` e `GET /ranking` não?**
   - Logo após enviar um pedido ou concluir lotes, ler de uma réplica defasada poderia retornar "simulação inexistente" ou progresso antigo; por isso vai ao líder/primário da partição (`ConsistentRead=True`). Já o ranking é um painel analítico onde ~1 segundo de atraso é aceitável, usando o GSI `gsi-ranking` (consistência eventual).
4. **Por que dividir 1 milhão de cenários em 20 lotes em vez de 1 única mensagem SQS?**
   - Com 1 mensagem, apenas 1 instância trabalharia por pedido (sem ganho de 2 instâncias para um único usuário) e uma falha exigiria `VisibilityTimeout` enorme e reprocessamento de 100% do trabalho. Com 20 lotes, as 2 instâncias trabalham juntas no mesmo pedido e uma falha reprocessa apenas 1 lote (5%).
5. **Por que a seed do Monte Carlo é derivada de `sha256(simulacao_id:lote_id:sublote_id)`?**
   - Garante idempotência numérica: se um lote for reprocessado por outra instância após falha, gera exatamente os mesmos cenários e o mesmo histograma.
6. **Como o `implantar.sh` evita colocar credenciais no código e funciona no Learner Lab?**
   - Usa `--iam-instance-profile Name=LabInstanceProfile` (que já existe no Learner Lab e usa o papel `LabRole`) para as EC2s acessarem S3, SQS e DynamoDB sem chaves estáticas; além disso, empacota o código no S3 para não precisar de credenciais Git nas instâncias.
