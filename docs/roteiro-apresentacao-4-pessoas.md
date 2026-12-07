# Roteiro da Apresentação — 4 integrantes (10 minutos)

**Tema D:** Simulação de investimentos na B3 (Monte Carlo, 1 milhão de cenários)

Este roteiro divide os 10 minutos entre 4 pessoas, com cerca de 2,5 minutos para cada uma. A ordem das partes é a obrigatória do enunciado: implantação, arquitetura, comunicação, dados, falha e custo.

- Troquem `Pessoa 1` a `Pessoa 4` pelos nomes.
- As falas são **sugestões**: adaptem para o jeito de cada um falar, sem decorar palavra por palavra.
- Os campos entre colchetes (`[...]`) só podem ser preenchidos depois das medições na AWS e da estimativa na Pricing Calculator.

---

## Divisão do tempo

| Pessoa | Início → fim | Partes | Quem opera o teclado |
| :--- | :--- | :--- | :--- |
| **Pessoa 1** | 0:00 → 2:20 | Implantação (1 min) + Arquitetura, 1ª metade (1 min 20 s) | Pessoa 1 |
| **Pessoa 2** | 2:20 → 5:00 | Arquitetura, 2ª metade (40 s) + Comunicação (2 min) | Pessoa 2 |
| **Pessoa 3** | 5:00 → 7:30 | Dados (1 min 30 s) + Falha, início (1 min) | Pessoa 3 no Terminal 1 |
| **Pessoa 4** | 7:30 → 10:00 | Falha, conclusão (1 min 30 s) + Custo (1 min) | Pessoa 4 no Terminal 2 (encerra a instância) |

O teste de falha é dividido entre a Pessoa 3 e a Pessoa 4 de propósito. Enquanto a Pessoa 3 dispara o pedido e narra, a Pessoa 4 já está com a mão no Terminal 2 para encerrar a instância. Assim ninguém perde tempo trocando de teclado no momento crítico.

---

## Preparação (15 minutos antes)

1. Iniciar uma sessão nova no AWS Academy Learner Lab e colar as credenciais em `~/.aws/credentials`.
2. Rodar `./infra/implantar.sh` e deixar a saída visível, com o horário de término.
3. Rodar `./infra/status.sh` e confirmar: 2 entradas `healthy` no ALB, 2 workers `running` e `Mensagens na DLQ: 0`.
4. Fazer um aquecimento: enviar um pedido pequeno com `py cliente/cli.py enviar --url http://<URL_ALB> --cenarios 100000 --lotes 5 --aguardar`. Isso confirma que tudo responde e deixa uma carteira no ranking.
5. Abrir as janelas na ordem em que serão usadas:
   - **Terminal 1:** saída do `implantar.sh` e do `status.sh`, depois os comandos do `cliente/cli.py`.
   - **Terminal 2:** o comando de encerramento já digitado, **sem apertar ENTER**:
     ```bash
     source infra/.deploy_state.env
     aws ec2 terminate-instances --instance-ids "$TRABALHO_A"
     ```
   - **Console AWS, aba 1:** EC2 → Instances, com as colunas *Availability Zone* e *Instance state*.
   - **Console AWS, aba 2:** DynamoDB → `sdp-pedidos-simulacao`, aba *Indexes* (`gsi-ranking`).
   - **Console AWS, aba 3:** S3 → bucket `sdp-b3-simulacao-<conta>`, pastas `dados/` e `resultados/`.
   - **PDF:** documento aberto no diagrama da seção 2.
   - **Navegador:** link salvo da AWS Pricing Calculator.
6. Definir a carga do teste de falha **a partir da medição feita antes na AWS**. Se 1 milhão de cenários terminar em menos de 30 s com 2 workers, usar uma carga maior, por exemplo `--cenarios 3000000 --lotes 60`.

---

## Pessoa 1 — Implantação e Arquitetura, 1ª metade (0:00 → 2:20)

### Implantação (1 min)

**Tela:** Terminal 1 com a saída do `implantar.sh` (horário visível), seguida do `status.sh`.

**Fala sugerida:**

> Boa tarde. Nosso tema é o D, simulação de investimentos: o sistema recebe uma carteira de ações da B3 e devolve a perda máxima esperada em um ano, simulando 1 milhão de cenários pelo método de Monte Carlo.
>
> Tudo o que vocês vão ver foi criado por este script, o `implantar.sh`, que rodamos às [horário]. Ele usa a AWS CLI para criar o bucket S3, as quatro tabelas do DynamoDB, a fila SQS com a fila de mensagens mortas, os grupos de segurança, o balanceador de carga e as quatro instâncias EC2, duas na zona 1a e duas na zona 1b. Nada foi criado à mão no console.
>
> O script é idempotente: se rodarmos de novo, ele reaproveita o que já existe ou religa as instâncias paradas no início de uma nova sessão do Learner Lab.
>
> Sobre segurança: não há nenhuma credencial no repositório. As instâncias acessam a AWS pelo papel LabRole, a porta 22 só aceita o IP da equipe e a porta da API só aceita conexões vindas do balanceador.

**Mostrar no `status.sh`:** as 4 instâncias com a zona de cada uma e os 2 alvos `healthy` no ALB.

### Arquitetura, 1ª metade (1 min 20 s)

**Tela:** diagrama da seção 2 do PDF.

**Fala sugerida:**

> O requisito que define a arquitetura é este: simular 1 milhão de cenários leva dezenas de segundos. O usuário não pode ficar com uma conexão HTTP aberta esperando, e o cálculo não pode se perder se uma instância cair no meio.
>
> Por isso escolhemos o padrão serviço de entrada, fila e trabalhadores. O usuário chama o balanceador, que distribui entre as duas instâncias do serviço de entrada. A entrada registra o pedido, divide o milhão de cenários em 20 lotes, coloca os lotes na fila SQS e devolve um número de acompanhamento em menos de um segundo.
>
> Do outro lado, as duas instâncias do serviço de trabalho, uma em cada zona, consomem a mesma fila. Cada lote é processado em paralelo dentro da instância, com vários processos. Quando termina um lote, o trabalhador grava o resultado no S3 e avisa a entrada por uma chamada REST, que soma os lotes e calcula o resultado final.
>
> [Pessoa 2] vai explicar como os serviços dividem os dados e o que descartamos.

---

## Pessoa 2 — Arquitetura, 2ª metade, e Comunicação (2:20 → 5:00)

### Arquitetura, 2ª metade (40 s)

**Tela:** diagrama (continua) ou a tabela de serviços da seção 3 do PDF.

**Fala sugerida:**

> Cada serviço é dono dos seus dados. A entrada é a única que escreve nas tabelas de pedidos, de chaves de idempotência e de lotes recebidos. O trabalhador é o único que escreve na tabela de resultados dos lotes e na pasta de resultados do S3. Nenhuma tabela é escrita pelos dois.
>
> Descartamos duas alternativas. A primeira foi a entrada chamar o trabalhador direto por REST: a conexão ficaria presa durante todo o cálculo, e se o trabalhador caísse o pedido se perderia. A segunda foi usar RDS: nossos acessos são sempre por chave, o DynamoDB já replica em três zonas, e o RDS com Multi-AZ é mais caro e leva de 10 a 15 minutos para subir.

### Comunicação (2 min)

**Tela:** Terminal 1.

**Comando:**

```bash
py cliente/cli.py testar-idempotencia --url http://<URL_ALB> --aguardar
```

**Fala sugerida (enquanto o comando roda):**

> Agora uma requisição atravessando os serviços ao vivo. O cliente gera uma chave de idempotência uma única vez e envia o pedido.
>
> *(Apontar a 1ª resposta.)* A primeira chamada voltou HTTP 201, `duplicado=false`, com este número de simulação, atendida pela instância [ID] na zona [zona].
>
> *(Apontar a 2ª resposta.)* Agora repetimos exatamente a mesma requisição, com a mesma chave, como se a resposta tivesse se perdido na rede. Voltou HTTP 200, `duplicado=true`, com o **mesmo** número de simulação. Nenhum pedido novo foi criado e nenhum lote foi colocado de novo na fila. Isso funciona porque a chave é gravada numa tabela com condição de "não existir ainda", na mesma transação que cria o pedido.
>
> *(Apontar a barra de progresso.)* Aqui os lotes estão chegando dos dois trabalhadores, em zonas diferentes, até fechar 10 de 10.
>
> Toda chamada remota do sistema segue a mesma regra: prazo de espera de 5 segundos e até 4 tentativas, com espera dobrando entre elas: meio segundo, 1, 2 e 4 segundos. Isso vale para o cliente chamando a entrada e para o trabalhador avisando a entrada que terminou um lote.
>
> E o aviso do trabalhador também é idempotente: se ele avisar duas vezes o mesmo lote, a entrada grava o lote com uma condição de "não existir ainda", na mesma transação que soma o contador. A segunda tentativa é recusada, e o lote nunca é somado em dobro.
>
> [Pessoa 3] vai mostrar onde esses dados ficam.

---

## Pessoa 3 — Dados e Falha, início (5:00 → 7:30)

### Dados (1 min 30 s)

**Tela:** Console AWS, abas do DynamoDB e do S3. Depois o Terminal 1.

**Fala sugerida:**

> Todos os dados ficam em serviços gerenciados que já guardam cópias em mais de uma zona. O DynamoDB replica cada tabela em três zonas da região, o S3 em pelo menos três, e a fila SQS também.
>
> *(Mostrar a tabela `sdp-pedidos-simulacao`.)* Esta é a tabela de pedidos. O que precisa da versão mais recente, que é a situação da simulação e o resultado com todos os lotes somados uma única vez, é lido com leitura forte, que vai à cópia primária.
>
> *(Abrir a aba Indexes.)* Este é o índice `gsi-ranking`. Ele é uma cópia que o DynamoDB atualiza de forma assíncrona, e é dele que lemos o ranking das carteiras. O ranking pode vir atrasado em cerca de um segundo, e isso é aceitável para um painel.
>
> *(Mostrar o bucket S3.)* No S3 ficam as cotações históricas da B3, em `dados/`, e o resultado detalhado de cada lote, em `resultados/`.

**Comando (opcional, se sobrar tempo):**

```bash
py cliente/cli.py ranking --url http://<URL_ALB>
```

> Aqui o ranking, lido do índice, com a mensagem dizendo que a consistência é eventual.

### Falha, início (1 min)

**Tela:** Console EC2 (aba 1), depois o Terminal 1.

**Fala sugerida:**

> Agora o teste de falha. *(Mostrar o console EC2.)* Estes são os dois trabalhadores: `trabalho-a`, na zona 1a, e `trabalho-b`, na zona 1b, os dois em execução.

**Comando** (ajustar a carga conforme a medição feita antes):

```bash
py cliente/cli.py teste-falha --url http://<URL_ALB> --cenarios [CARGA] --lotes [LOTES]
```

> Enviamos um pedido de [carga] cenários, que normalmente leva [X] segundos. *(Apontar os primeiros lotes.)* Os lotes estão sendo processados pelas duas instâncias, como mostra o log com o ID e a zona de cada uma. Com o pedido em andamento, [Pessoa 4] vai encerrar a instância da zona 1a.

**Sinal combinado:** a Pessoa 4 aperta ENTER no Terminal 2 e diz "encerrei". Nesse instante, a **Pessoa 3 aperta ENTER no Terminal 1** para registrar o horário da falha.

---

## Pessoa 4 — Falha, conclusão, e Custo (7:30 → 10:00)

### Falha, conclusão (1 min 30 s)

**Tela:** Terminal 2 (resposta do terminate), depois o Terminal 1 com a barra de progresso. Opcional: console EC2 mostrando `shutting-down`.

**Fala sugerida (enquanto o pedido termina):**

> Encerramos a instância com um lote em andamento. O que garante que ele não se perde é a ordem das operações no trabalhador: ele só apaga a mensagem da fila **depois** de gravar o resultado no S3 e de a entrada confirmar o recebimento. Como a instância morreu antes disso, a mensagem continua na fila, só que invisível.
>
> A fila esconde uma mensagem por 45 segundos depois que um trabalhador a pega. Esse tempo é maior que o de processar um lote. Quando os 45 segundos acabam, a mensagem volta a ficar visível, e o trabalhador da zona 1b pega o lote e o refaz.
>
> E não há duplicação: o lote refeito usa a mesma semente aleatória, então gera exatamente os mesmos cenários. Se algum lote chegasse duas vezes na entrada, a transação recusaria a segunda soma.
>
> *(Apontar a conclusão.)* Pronto: [N] de [N] lotes, [carga] cenários, todos concluídos pela instância da zona 1b depois da falha.
>
> *(Ler a tabela impressa.)* O pedido foi enviado às [hora], a falha foi às [hora] e a conclusão às [hora]. O tempo de recuperação foi de [X] segundos.

**Atenção:** a reentrega depois de 45 s só aparece se a instância morrer no meio de um lote. Se ela estava esperando mensagem na fila, nada fica pendente e a outra instância simplesmente termina o resto. Nos dois casos o pedido conclui sem perda nem duplicação. Não prometam na fala um comportamento que pode não aparecer na tela.

### Custo (1 min)

**Tela:** estimativa salva na AWS Pricing Calculator.

**Fala sugerida:**

> Por último, o custo. Estimamos na Calculadora de Preços da AWS, região us-east-1, ligado 730 horas por mês, recurso por recurso: quatro t3.micro custam [valor], o balanceador [valor], o DynamoDB [valor], o S3 [valor] e a SQS [valor, provavelmente zero, dentro do nível gratuito]. O total é de [valor] por mês.
>
> O recurso individual mais caro é o [ALB / outro, conforme a calculadora]. Somadas, as quatro EC2 são o maior grupo de custo.
>
> Para reduzir, trocaríamos os trabalhadores por instâncias Spot, que custam bem menos e podem ser interrompidas. Como os trabalhadores não guardam estado e a fila devolve o lote quando uma instância some, a interrupção não perde nenhum pedido, que é o mesmo mecanismo que acabamos de demonstrar.
>
> Obrigado. Estamos à disposição para as perguntas.

Depois da arguição: rodar `./infra/remover.sh`.

---

## Plano B

| Problema | O que fazer |
| :--- | :--- |
| O pedido do teste de falha termina antes de a instância ser encerrada | A Pessoa 3 dispara de novo com carga maior (por exemplo, o dobro) e a Pessoa 4 encerra a instância **logo no primeiro lote**. Isso custa cerca de 1 minuto: compensem encurtando a fala de custo. |
| O `implantar.sh` falhou antes da apresentação | Mostrar a última execução bem-sucedida com o horário (o enunciado aceita) e rodar o `status.sh`. |
| O ALB não responde | Rodar o `status.sh` e ver se os alvos estão `healthy`. Se estiverem iniciando, esperar 20 s enquanto a Pessoa 1 segue no diagrama. |
| As credenciais expiraram | Abrir uma sessão nova no Learner Lab e colar as credenciais novas no `~/.aws/credentials`. Por isso, iniciem a sessão no máximo 1 hora antes. |
| Passou do tempo | Cortar primeiro o comando `ranking` (Pessoa 3) e depois a 2ª alternativa descartada (Pessoa 2). |

## Checklist do ensaio

- [ ] Ensaiar cronometrando cada pessoa separadamente. O total precisa ficar em até 10 minutos; passar de 12 zera o item de tempo.
- [ ] Ensaiar o sinal "encerrei" + ENTER entre a Pessoa 3 e a Pessoa 4 pelo menos duas vezes na AWS.
- [ ] Todo mundo sabe abrir o PDF, o console e a calculadora, para cobrir um colega se precisar.
- [ ] A demonstração é 100% ao vivo; gravação só como último recurso, porque vale metade dos pontos.
