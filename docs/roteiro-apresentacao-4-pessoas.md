# Roteiro do Vídeo — 4 integrantes, gravação independente (10 minutos)

**Tema D:** Simulação de investimentos na B3 (Monte Carlo, 1 milhão de cenários)

Cada integrante grava o seu trecho em casa, no próprio computador e na própria conta do AWS Academy Learner Lab, na hora que puder. Ninguém espera ninguém: não há sinal combinado nem terminal compartilhado. No fim, uma pessoa junta os trechos na ordem obrigatória da lauda: implantação, arquitetura, comunicação, dados, falha e custo.

- Troquem `Pessoa 1` a `Pessoa 4` pelos nomes.
- As falas são **sugestões**: adaptem para o jeito de cada um falar, sem decorar palavra por palavra.
- Os campos entre colchetes (`[...]`) são lidos na tela de quem está gravando: horários, IDs e valores mudam a cada execução.
- Os números fixos citados nas falas (tempos com 1 e 2 workers, por exemplo) são os medidos na AWS em 07/12, registrados em [medicoes-aws.md](medicoes-aws.md).

---

## Divisão em trechos

| Trecho | Quem | Posição no vídeo | Partes | Precisa da AWS? |
| :--- | :--- | :--- | :--- | :--- |
| **1** | Pessoa 1 | 0:00 → 2:20 | Implantação (1 min) + Arquitetura, 1ª metade (1 min 20 s) | Sim |
| **2** | Pessoa 2 | 2:20 → 5:00 | Arquitetura, 2ª metade (40 s) + Comunicação (2 min) | Sim |
| **3** | Pessoa 3 | 5:00 → 6:30 | Dados (1 min 30 s) | Sim |
| **4** | Pessoa 4 | 6:30 → 9:00 | Falha, completa (2 min 30 s) | Sim |
| **5** | Pessoa 3 | 9:00 → 10:00 | Custo (1 min) | Não: a calculadora é um site público |

A Pessoa 3 grava dois trechos separados (3 e 5), porque a lauda põe o Custo depois da Falha. Assim cada pessoa fica com cerca de 2,5 minutos de fala.

O teste de falha inteiro fica com a Pessoa 4. Ele é um único pedido, que precisa ser disparado, interrompido e concluído na mesma conta e na mesma tomada.

---

## Kit de preparação (cada integrante com AWS, uma vez, cerca de 30 minutos)

As Pessoas 1, 2, 3 e 4 precisam do sistema rodando na própria conta. O trecho 5 só precisa de um navegador.

**1. Programas** (PowerShell, depois fechar e abrir o terminal):

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.12
winget install -e --id Amazon.AWSCLI
```

**2. Código** (Git Bash, a partir daqui):

```bash
cd ~/Downloads
git clone https://github.com/1drey2drey3drey/sdp-b3-montecarlo.git
cd sdp-b3-montecarlo
py -m pip install -r cliente/requirements.txt
```

Se já tiver o repositório, rode `git pull` para pegar a versão mais recente.

**3. Credenciais do Learner Lab:**
- No AWS Academy, abra o curso **AWS Academy Learner Lab**, depois **Módulos**, depois o item que inicia o laboratório.
- Clique em **Start Lab** e espere a bolinha ao lado de "AWS" ficar verde.
- Clique em **AWS Details**, depois em **Show** ao lado de "AWS CLI", e copie o bloco inteiro, que começa com `[default]`.
- No PowerShell, rode `mkdir $HOME\.aws -Force; notepad $HOME\.aws\credentials`, cole o bloco e salve.
- O arquivo tem que se chamar `credentials`, **sem `.txt`**. O Notepad costuma acrescentar a extensão; se acrescentar, renomeie.
- Nunca mandem esse bloco para ninguém nem o coloquem no repositório.

**4. Conferir o acesso:**

```bash
aws sts get-caller-identity
```

**5. Implantar:**

```bash
./infra/implantar.sh
```

A primeira execução leva cerca de 5 minutos. Depois, esperem 90 segundos e rodem `./infra/status.sh`. Precisa aparecer: 4 instâncias `running`, 2 alvos `healthy` no ALB e `Mensagens na DLQ: 0`. Anotem a **URL do ALB** que o script imprime; ela entra no lugar de `<URL_ALB>` nos comandos abaixo.

**6. Aquecimento** (deixa dados nas tabelas, no S3 e no ranking):

```bash
py cliente/cli.py enviar --url http://<URL_ALB> --cenarios 100000 --lotes 5 --aguardar
```

**7. Depois de gravar**, cada um remove o que criou:

```bash
./infra/remover.sh
```

O crédito é de cada um. Com tudo ligado, o gasto é de cerca de US$ 0,07 por hora. Quando a sessão do Learner Lab termina, as instâncias param, mas o balanceador continua cobrando até ser removido.

---

## Trecho 1 — Pessoa 1: Implantação e Arquitetura, 1ª metade (0:00 → 2:20)

**Antes de gravar:** credenciais configuradas (passos 1 a 4 do kit). A implantação acontece durante a gravação.

### Implantação (1 min)

**Tela:** Git Bash rodando o `implantar.sh` do início ao fim, seguido do `status.sh`.

**Comandos:**

```bash
./infra/implantar.sh
./infra/status.sh
```

Numa conta nova, o script leva cerca de 5 minutos. Gravem tudo e, na edição, cortem a espera do meio, mantendo **o horário de início, a criação dos primeiros recursos e o horário de término**. A lauda aceita mostrar o script executando ou os recursos que ele criou, com o horário.

**Fala sugerida:**

> Boa tarde. Nosso tema é o D, simulação de investimentos: o sistema recebe uma carteira de ações da B3 e devolve a perda máxima esperada em um ano, simulando 1 milhão de cenários pelo método de Monte Carlo.
>
> Tudo o que vocês vão ver foi criado por este script, o `implantar.sh`, que rodamos às [horário]. Ele usa a AWS CLI para criar o bucket S3, as quatro tabelas do DynamoDB, a fila SQS com a fila de mensagens mortas, os grupos de segurança, o balanceador de carga e as quatro instâncias EC2, duas na zona 1a e duas na zona 1b. Nada foi criado à mão no console.
>
> O script é idempotente: se rodarmos de novo, ele reaproveita o que já existe ou religa as instâncias paradas no início de uma nova sessão do Learner Lab.
>
> Sobre segurança: não há nenhuma credencial no repositório. As instâncias acessam a AWS pelo papel LabRole, a porta 22 só aceita o IP da equipe e a porta da API só aceita conexões vindas do balanceador.
>
> O balanceador faz verificação de saúde a cada 10 segundos na rota `/saude` de cada instância de entrada, e só manda pedido para quem responde. Aqui as duas estão `healthy`.

**Mostrar no `status.sh`:** as 4 instâncias com a zona de cada uma e os 2 alvos `healthy` no ALB.

### Arquitetura, 1ª metade (1 min 20 s)

**Tela:** a imagem [diagrama-arquitetura.png](diagrama-arquitetura.png), ou o diagrama da seção 2 do PDF do documento.

**Fala sugerida:**

> O requisito que define a arquitetura é este: simular 1 milhão de cenários leva dezenas de segundos. O usuário não pode ficar com uma conexão HTTP aberta esperando, e o cálculo não pode se perder se uma instância cair no meio.
>
> Por isso escolhemos o padrão serviço de entrada, fila e trabalhadores. O usuário chama o balanceador, que distribui entre as duas instâncias do serviço de entrada. A entrada registra o pedido, divide o milhão de cenários em 20 lotes, coloca os lotes na fila SQS e devolve um número de acompanhamento em menos de um segundo.
>
> Do outro lado, as duas instâncias do serviço de trabalho, uma em cada zona, consomem a mesma fila. Cada lote é processado em paralelo dentro da instância, com vários processos. Quando termina um lote, o trabalhador grava o resultado no S3 e avisa a entrada por uma chamada REST, que soma os lotes e calcula o resultado final.
>
> O cálculo em si: usamos um ano de cotações diárias públicas das ações da B3 e simulamos o preço de cada ação por movimento browniano geométrico, mantendo a correlação entre as ações. Cada lote tem uma semente aleatória fixa, então refazer um lote gera exatamente os mesmos cenários. O resultado é a perda máxima esperada em um ano, o VaR de 95% e de 99%. Com uma instância de trabalho, 1 milhão de cenários levou cerca de 31 segundos; com duas, cerca de 17 segundos, quase o dobro de velocidade.

---

## Trecho 2 — Pessoa 2: Arquitetura, 2ª metade, e Comunicação (2:20 → 5:00)

**Antes de gravar:** kit completo até o passo 5, com o `status.sh` mostrando os 2 alvos `healthy`.

### Arquitetura, 2ª metade (40 s)

**Tela:** a imagem [diagrama-arquitetura.png](diagrama-arquitetura.png) ou a tabela de serviços da seção 3 do documento.

**Fala sugerida:**

> Cada serviço é dono dos seus dados. A entrada é a única que escreve nas tabelas de pedidos, de chaves de idempotência e de lotes recebidos. O trabalhador é o único que escreve na tabela de resultados dos lotes e na pasta de resultados do S3. Nenhuma tabela é escrita pelos dois.
>
> Descartamos duas alternativas. A primeira foi a entrada chamar o trabalhador direto por REST: a conexão ficaria presa durante todo o cálculo, e se o trabalhador caísse o pedido se perderia. A segunda foi usar RDS: nossos acessos são sempre por chave, o DynamoDB já replica em três zonas, e o RDS com Multi-AZ é mais caro e leva de 10 a 15 minutos para subir.

### Comunicação (2 min)

**Tela:** Git Bash.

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
> *(Apontar o resultado consolidado.)* E aqui a resposta que o usuário recebe: para esta carteira de R$ 100 mil, a perda máxima esperada em um ano é de [R$ valor; no ensaio deu cerca de R$ 25 mil, 25%] com 95% de confiança. A lista "lotes processados por instância" mostra que os dois trabalhadores dividiram o trabalho.
>
> Toda chamada remota do sistema segue a mesma regra: prazo de espera de 5 segundos e até 4 tentativas, com espera dobrando entre elas: meio segundo, 1, 2 e 4 segundos. Isso vale para o cliente chamando a entrada e para o trabalhador avisando a entrada que terminou um lote.
>
> E o aviso do trabalhador também é idempotente: se ele avisar duas vezes o mesmo lote, a entrada grava o lote com uma condição de "não existir ainda", na mesma transação que soma o contador. A segunda tentativa é recusada, e o lote nunca é somado em dobro. Um aviso com número de lote fora da simulação também é recusado, sem somar nada.

Se a 2ª resposta for atendida pela outra instância de entrada, apontem: isso mostra que a proteção vale mesmo quando a repetição cai em outra máquina, em outra zona. No ensaio de 07/12 foi o que aconteceu.

---

## Trecho 3 — Pessoa 3: Dados (5:00 → 6:30)

**Antes de gravar:** kit completo até o passo 6. O aquecimento é obrigatório aqui: sem ele, as tabelas e a pasta `resultados/` do S3 aparecem vazias.

**Abas abertas no console AWS** (no Learner Lab, clique em "AWS", ao lado da bolinha verde):
- DynamoDB → Tables → `sdp-pedidos-simulacao`, aba *Indexes*;
- S3 → bucket `sdp-b3-simulacao-<número da conta>`.

**Tela:** console AWS, abas do DynamoDB e do S3. Depois o Git Bash.

**Fala sugerida:**

> Todos os dados ficam em serviços gerenciados que já guardam cópias em mais de uma zona. O DynamoDB replica cada tabela em três zonas da região, o S3 em pelo menos três, e a fila SQS também.
>
> *(Mostrar a tabela `sdp-pedidos-simulacao`.)* Esta é a tabela de pedidos. O que precisa da versão mais recente, que é a situação da simulação e o resultado com todos os lotes somados uma única vez, é lido com leitura forte, que vai à cópia primária.
>
> *(Abrir a aba Indexes.)* Este é o índice `gsi-ranking`. Ele é uma cópia que o DynamoDB atualiza de forma assíncrona, e é dele que lemos o ranking das carteiras. O ranking pode vir atrasado em cerca de um segundo, e isso é aceitável para um painel.
>
> *(Mostrar o bucket S3.)* No S3 ficam as cotações históricas da B3, em `dados/`, e o resultado detalhado de cada lote, em `resultados/`.
>
> *(Abrir um objeto → Properties → Storage class.)* Esta é a cópia: o objeto está na classe Standard, que guarda o dado em pelo menos três zonas de disponibilidade. No DynamoDB e na SQS a AWS faz a mesma replicação entre zonas automaticamente; não existe uma opção para ligar, ela vem do próprio serviço.
>
> *(Mostrar a tabela da seção 5 do documento.)* Para os outros dados: a chave de idempotência e o registro de cada lote recebido são escritos com condição, na mesma transação, e lidos sempre da versão mais recente, porque é isso que impede o efeito duplicado. O resultado de cada lote, gravado pelo trabalhador, também é lido com leitura forte. Só o ranking aceita vir desatualizado.

**Comandos** (no Git Bash, leva cerca de 10 segundos):

```bash
py cliente/cli.py enviar --url http://<URL_ALB> --cenarios 200000 --lotes 10 --aguardar
py cliente/cli.py ranking --url http://<URL_ALB>
```

> *(Apontar a linha "Modelo de leitura usado".)* E a prova de que a consulta do resultado vai ao primário está aqui: "Modelo de leitura usado: forte, ConsistentRead no primário do DynamoDB".
>
> *(Apontar a 1ª linha do `ranking`.)* E o ranking, lido do índice, avisa que a consistência é eventual.

---

## Trecho 4 — Pessoa 4: Falha, completa (6:30 → 9:00)

Este trecho vai **em uma tomada só, sem cortes**, do console com as duas instâncias até a tabela final com os horários.

**Antes de gravar:** kit completo até o passo 6, e dois terminais Git Bash abertos na pasta do projeto:
- **Terminal 1:** vazio, para o `teste-falha`.
- **Terminal 2:** com o comando de encerramento já digitado, **sem apertar ENTER**:

```bash
source infra/.deploy_state.env && aws ec2 terminate-instances --instance-ids "$TRABALHO_A"
```

E o console AWS aberto em EC2 → Instances, com as colunas *Availability Zone* e *Instance state*.

**Sequência:**
1. Mostrar o console EC2 com `trabalho-a` (1a) e `trabalho-b` (1b) em execução.
2. No Terminal 1, rodar o comando abaixo.
3. Quando a barra passar de uns 10 lotes, ir ao Terminal 2 e apertar ENTER.
4. **Logo em seguida, voltar ao Terminal 1 e apertar ENTER.** É isso que registra o horário da falha. Os 2 ou 3 segundos entre um ENTER e outro não fazem diferença.
5. Opcional: mostrar o console EC2 com `trabalho-a` em `shutting-down`.
6. Esperar a conclusão e ler a tabela final.

**Comando (Terminal 1):**

```bash
py cliente/cli.py teste-falha --url http://<URL_ALB> --cenarios 3000000 --lotes 60
```

**Fala sugerida:**

> Agora o teste de falha. *(Mostrar o console EC2.)* Estes são os dois trabalhadores: `trabalho-a`, na zona 1a, e `trabalho-b`, na zona 1b, os dois em execução.
>
> Enviamos um pedido de 3 milhões de cenários, em 60 lotes, que com as duas instâncias leva cerca de 50 segundos. *(Apontar os primeiros lotes.)* Os lotes estão sendo processados pelas duas instâncias, como mostra o log com o ID e a zona de cada uma. Com o pedido em andamento, vou encerrar a instância da zona 1a pela AWS CLI.
>
> *(ENTER no Terminal 2, ENTER no Terminal 1.)* Encerrei. *(Apontar a barra.)* Reparem que o contador da 1a para de subir, e a partir daqui todos os lotes que ainda estavam na fila são pegos pela instância da zona 1b, que consome a mesma fila. Nenhum lote depende de uma instância específica.
>
> O que garante que nenhum lote se perde é a ordem das operações no trabalhador: ele só apaga a mensagem da fila **depois** de gravar o resultado no S3 e de a entrada confirmar o recebimento. Se a máquina cair no meio de um lote, a mensagem não foi apagada: ela fica invisível por 45 segundos, bem mais que o segundo e meio que um lote leva, e depois volta para a fila, e a outra instância refaz o lote.
>
> E não há duplicação: o lote refeito usa a mesma semente aleatória, então gera exatamente os mesmos cenários. Se algum lote chegasse duas vezes na entrada, a transação recusaria a segunda soma.
>
> *(Apontar a conclusão.)* Pronto: 60 de 60 lotes, 3 milhões de cenários, e todos os que faltavam foram concluídos pela instância da zona 1b depois da falha.
>
> *(Apontar "lotes processados por instância".)* E sem duplicação: a soma dos lotes de cada instância dá exatamente 60, nenhum número de lote aparece duas vezes, e o total de cenários é exatamente 3 milhões.
>
> *(Ler a tabela impressa.)* O pedido foi enviado às [hora], a falha foi às [hora] e a conclusão às [hora]. O tempo de recuperação, da falha até a conclusão, foi de [X] segundos.

**O que aconteceu no ensaio na AWS (07/12):** a instância parada foi a 1a, aos 14 s do pedido. Ela ainda entregou 2 lotes que estavam em andamento: o desligamento manda um aviso antes de cortar a máquina, e o trabalhador termina o lote atual. Depois disso, a 1b fez os 48 lotes restantes sem nenhuma pausa. Tempo de recuperação: **59 s**. Tempo total do pedido: 73 s. No DynamoDB ficaram exatamente 60 registros de lotes, e a fila de mensagens mortas terminou vazia. Por isso a fala não promete a espera de 45 s na tela: ela explica o mecanismo, que só aparece se a máquina cair de forma abrupta no meio de um lote.

**Para refazer a tomada:** rode `./infra/implantar.sh`, que recria o `trabalho-a` encerrado (cerca de 2 minutos), espere 90 segundos e comece de novo.

---

## Trecho 5 — Pessoa 3: Custo (9:00 → 10:00)

**Antes de gravar:** montar a estimativa em [calculator.aws](https://calculator.aws), região **US East (N. Virginia)**, um item por linha, e clicar em **Save and share**. O link salvo vai também na seção 7 do documento (R7).

| Serviço na calculadora | Configuração | Esperado (US$/mês) |
| :--- | :--- | :--- |
| Amazon EC2 | 4 instâncias t3.micro, Linux, On-Demand, 730 h/mês, EBS gp3 de 8 GB cada | ~30,37 + ~2,56 de disco |
| Elastic Load Balancing | Application Load Balancer, 1 unidade, tráfego baixo (cerca de 1 LCU) | ~22,27 |
| Amazon DynamoDB | On-Demand, 1 GB de armazenamento, poucas leituras e escritas | ~0,30 |
| Amazon S3 | Standard, 1 GB | ~0,02 |
| Amazon SQS | Fila padrão, 1 milhão de requisições/mês | 0,00 (nível gratuito) |
| **Total aproximado** | | **~55** |

**Tela:** a estimativa salva na calculadora.

**Fala sugerida:**

> Por último, o custo. Estimamos na Calculadora de Preços da AWS, região us-east-1, ligado 730 horas por mês, recurso por recurso: quatro t3.micro custam [valor], o balanceador [valor], o DynamoDB [valor], o S3 [valor] e a SQS [valor, provavelmente zero, dentro do nível gratuito]. O total é de [valor] por mês.
>
> O recurso individual mais caro é o [ALB / outro, conforme a calculadora]. Somadas, as quatro EC2 são o maior grupo de custo.
>
> Para reduzir, trocaríamos os trabalhadores por instâncias Spot, que custam bem menos e podem ser interrompidas. Como os trabalhadores não guardam estado e a fila devolve o lote quando uma instância some, a interrupção não perde nenhum pedido, que é o mesmo mecanismo que acabamos de demonstrar.
>
> Obrigado. Estamos à disposição para as perguntas.

---

## Montagem do vídeo

1. Cada integrante manda o seu trecho para quem vai montar, por exemplo numa pasta compartilhada do Drive.
2. Juntar na ordem **1 → 2 → 3 → 4 → 5**. Serve qualquer editor; o Clipchamp já vem no Windows.
3. Cortes são permitidos para tirar esperas, **exceto dentro do trecho 4**, que precisa ser uma tomada contínua.
4. Conferir a duração total: o alvo é 10 minutos. Passar de 12 zera o item de tempo e divisão da fala.

---

## Plano B (cada um resolve o seu)

| Problema | O que fazer |
| :--- | :--- |
| O pedido do teste de falha termina antes de a instância ser encerrada | Rodar `./infra/implantar.sh` se a instância já tiver sido encerrada, e refazer a tomada encerrando **logo nos primeiros lotes**. |
| O `implantar.sh` falhou | Ler a mensagem de erro. O mais comum é credencial vencida: sessão nova no Learner Lab e bloco novo no `credentials`. Depois, rodar o script de novo; ele continua de onde parou. |
| O ALB não responde | Rodar o `./infra/status.sh`. Se os alvos ainda estiverem iniciando, esperar 1 a 2 minutos. |
| `aws: command not found` no Git Bash | Fechar e abrir o Git Bash depois de instalar a AWS CLI. |
| `py` não reconhece o `requests` | Rodar `py -m pip install -r cliente/requirements.txt` de novo. |
| O trecho passou do tempo | Pessoa 3: cortar o comando `ranking`. Pessoa 2: cortar a 2ª alternativa descartada. |

## Checklist antes de mandar o trecho

- [ ] Cronometrar o próprio trecho; ele precisa caber no tempo da tabela de divisão.
- [ ] Fonte do terminal grande o bastante para ler no vídeo (Ctrl + roda do mouse) e horário visível.
- [ ] Nenhuma credencial aparece na tela: não abram o arquivo `credentials` durante a gravação.
- [ ] Depois de gravar, rodar `./infra/remover.sh`.
- [ ] Pela lauda, demonstração gravada vale metade da parte da apresentação em comunicação, dados e falhas: confirmem com o professor que o vídeo foi o formato combinado.
