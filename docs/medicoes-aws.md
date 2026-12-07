# Medições na AWS — 07/12/2026

Sessão do AWS Academy Learner Lab, região us-east-1. Instâncias t3.micro (crédito de CPU `unlimited`), 2 processos por worker. Carteira padrão do CLI: PETR4 25%, VALE3 25%, ITUB4 20%, BBAS3 15%, WEGE3 15%, R$ 100 mil, 252 dias úteis. Horários no fuso de Brasília.

Estas são as medições brutas. O texto do documento de arquitetura é da equipe; use daqui só os números.

## Implantação (R6)

| Execução | Início | Término | Duração | Observação |
| :--- | :--- | :--- | :--- | :--- |
| 1ª, criando tudo | 17:24:35 | 17:29:13 | 4 min 38 s | Criou bucket, 4 tabelas, fila + DLQ, 3 SGs, ALB e 4 EC2 |
| 2ª, reexecução | 17:36:11 | 17:37:42 | 1 min 31 s | Reutilizou tudo e religou `trabalho-a`, que estava parado |

Instâncias: `entrada-a` e `trabalho-a` em us-east-1a; `entrada-b` e `trabalho-b` em us-east-1b. Os 2 alvos do ALB ficaram `healthy`. O `saude` alternou as respostas entre as duas zonas.

## Tempo da carga mínima, 1 milhão de cenários em 20 lotes (R2)

| Workers | Medição 1 | Medição 2 | Medição 3 | Medição 4 |
| :--- | :--- | :--- | :--- | :--- |
| 1 (`trabalho-b` parado) | 31,5 s | 30,5 s | | |
| 2 | 17,4 s | 15,5 s | 18,2 s | 15,8 s |

- Com 2 workers, cada um processou 10 lotes em todas as medições.
- Speedup com 2 workers: cerca de 1,9 vez (média de 31,0 s contra 16,7 s).
- Tempo de um lote de 50 mil cenários: cerca de 1,5 s, bem abaixo do `VisibilityTimeout` de 45 s.
- O tempo medido é de ponta a ponta, pelo cliente: inclui o envio, a fila, os avisos de lote e o intervalo de consulta do cliente (1,5 s).
- Ao ser religado, o `trabalho-b` voltou a consumir a fila sozinho, sem intervenção.

## Comunicação e idempotência (R3)

`testar-idempotencia` com 200 mil cenários em 10 lotes:

- 1ª chamada: HTTP 201, `duplicado=False`, atendida por `entrada-a` (1a).
- 2ª chamada, com a mesma chave: HTTP 200, `duplicado=True`, **mesmo `simulacao_id`**, atendida por `entrada-b` (1b).
- Os lotes ficaram divididos 5 e 5 entre os workers. O pedido concluiu em cerca de 5 s.
- Resultado: VaR 95% de R$ 25.150 (25,15%); VaR 99% de R$ 34.550 (34,55%); CVaR 95% de R$ 30.880.
- Modelo de leitura do resultado: forte (`ConsistentRead=True`). Ranking: eventual (GSI).

## Ensaio do teste de falha (R5)

Pedido de 3 milhões de cenários em 60 lotes. A instância `trabalho-a` (1a) foi **parada** pela AWS CLI 14 s depois do envio.

| Registro | Valor |
| :--- | :--- |
| Horário do envio | 17:34:26 |
| Horário da falha | 17:34:40 |
| Horário da conclusão | 17:35:39 |
| Tempo de recuperação | 59 s |
| Tempo total do pedido | 73 s |

- `trabalho-a` processou 12 lotes. Os 2 últimos foram entregues logo depois da falha: o desligamento envia SIGTERM, e o trabalhador termina o lote em andamento antes de sair.
- `trabalho-b` processou os outros 48 lotes, sem pausa. Não houve espera de 45 s, porque nenhum lote ficou abandonado no meio.
- Na tabela `sdp-lotes-recebidos` ficaram exatamente 60 registros, um por lote. Na `sdp-resultados-lotes`, também 60.
- Ao final: fila principal com 0 mensagens e DLQ com 0.

## Observações

- O IP público da equipe mudou entre as duas execuções. A regra antiga da porta 22 continua no grupo de segurança, então hoje há dois `/32` liberados, ambos da equipe. O `implantar.sh` adiciona o IP novo mas não remove o anterior.
- No fim de cada sessão do Learner Lab as instâncias param, mas o ALB continua cobrando. Removam com `./infra/remover.sh` quando não forem usar.
