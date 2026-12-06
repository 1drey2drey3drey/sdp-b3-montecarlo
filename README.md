# Sistema Distribuído na Nuvem — Simulação de Investimentos na B3 (Monte Carlo)

Projeto da disciplina **Sistemas Distribuídos e Paralelos (CESUPA · 2026.2 · Prof. Fábio Araújo)**.

- **Tema:** D — Simulação de investimentos (1 milhão de cenários via Método de Monte Carlo com cotações históricas públicas da B3)
- **Equipe:** Andrey Garcia, Igor Cecim e Kayury Carneiro
- **Ambiente alvo:** AWS Academy Learner Lab (`us-east-1`, `LabInstanceProfile`)
- **Estado atual e próximos passos para a equipe:** veja [STATUS_E_PROXIMOS_PASSOS.md](STATUS_E_PROXIMOS_PASSOS.md)

---

## Arquitetura da Solução

Padrão **Serviço de Entrada + Fila de Mensagens (Amazon SQS) + Trabalhadores em Paralelo**, com **Application Load Balancer (ALB)** na entrada e persistência 100% em serviços gerenciados e replicados em múltiplas zonas de disponibilidade (`Amazon DynamoDB`, `Amazon S3` e `Amazon SQS`).

- **`servico-entrada/`**: API REST (FastAPI) em 2 instâncias EC2 (`us-east-1a` e `us-east-1b`) atrás de um ALB com health check `GET /saude`. Recebe pedidos com `Idempotency-Key`, divide os 1.000.000 de cenários em 20 lotes na SQS, recebe callbacks idempotentes dos lotes concluídos e consolida o resultado (VaR 95%, VaR 99% e CVaR 95%). Dono exclusivo das tabelas `sdp-chaves-idempotencia`, `sdp-pedidos-simulacao` (com GSI `gsi-ranking`) e `sdp-lotes-recebidos`.
- **`servico-trabalho/`**: Workers Python em 2 instâncias EC2 (`us-east-1a` e `us-east-1b`) consumindo a mesma fila SQS (`VisibilityTimeout=45 s`, DLQ com `maxReceiveCount=3`). Carregam `dados/b3_cotacoes.csv` do S3, executam Monte Carlo correlacionado (Cholesky) em paralelo via `ProcessPoolExecutor`, gravam resultados no S3 e em `sdp-resultados-lotes` (posse exclusiva), notificam o `servico-entrada` via `PUT` REST idempotente com backoff exponencial e só então apagam a mensagem da fila.
- **`cliente/`**: CLI resiliente (`timeout=5 s`, 4 tentativas com backoff exponencial `0,5; 1; 2; 4 s` e `Idempotency-Key`) para envio de pedidos, teste de idempotência, monitoramento ao vivo, teste de falha (Slide 19) e benchmark R2 (1 vs 2 instâncias).
- **`dados/`**: Série histórica pública de 248 pregões reais da B3 (`b3_cotacoes.csv`) e script reprodutível de coleta (`coletar_b3.py`).
- **`infra/`**: Scripts AWS CLI idempotentes (`implantar.sh`, `status.sh`, `remover.sh`, `userdata-entrada.sh`, `userdata-trabalho.sh`) que criam e removem toda a infraestrutura sem passos manuais no console.
- **`tests/`**: Testes automatizados ponta a ponta validando determinismo, idempotência, tolerância a falhas, backoff exponencial e consistência forte (`ConsistentRead=True`) vs eventual (`gsi-ranking`).
- **`docs/`**: Documento de arquitetura (base das 9 seções para PDF) e roteiro cronometrado da apresentação (10 min + arguição).

---

## Pré-requisitos

1. Sessão ativa no **AWS Academy Learner Lab** (`us-east-1`) com as credenciais configuradas no terminal (`~/.aws/credentials`, nunca versionadas no repositório — R8).
2. **AWS CLI v2** instalada (`aws sts get-caller-identity` deve funcionar).
3. **Bash** (no Windows, usar **Git Bash** ou **WSL Ubuntu**).
4. **Python 3.10+** para executar o cliente CLI e os testes locais.

Instale as dependências do cliente localmente:

```bash
python -m pip install -r cliente/requirements.txt
```

*(No Windows com Python Launcher, substitua `python` por `py`.)*

---

## 1. Como Implantar na AWS (R6)

No **Git Bash** ou **WSL**, a partir da raiz do repositório:

```bash
chmod +x infra/*.sh
./infra/implantar.sh
```

O script é **idempotente**: cria todos os recursos do zero ou religa instâncias paradas no início de uma nova sessão do Learner Lab, restringindo o SSH (porta 22) ao seu IP público atual (`/32`) e associando `LabInstanceProfile` a todas as instâncias (zero credenciais no código — R8).

Aguarde ~60–90 segundos na primeira inicialização (bootstrap do `user-data`) e acompanhe o status com:

```bash
./infra/status.sh
```

Anote a `URL do ALB` exibida (ex.: `http://sdp-b3-alb-xxxx.us-east-1.elb.amazonaws.com`).

---

## 2. Como Enviar Pedidos de Teste

Substitua `<URL_ALB>` pela URL impressa pelo `implantar.sh`:

### Verificar balanceamento e saúde do serviço de entrada
```bash
py cliente/cli.py saude --url http://<URL_ALB> --vezes 4
```

### Enviar carga mínima oficial (1 milhão de cenários em 20 lotes) e acompanhar ao vivo
```bash
py cliente/cli.py enviar --url http://<URL_ALB> --cenarios 1000000 --lotes 20 --aguardar
```

### Demonstrar idempotência (mesma requisição repetida sem efeito duplicado — R3)
```bash
py cliente/cli.py testar-idempotencia --url http://<URL_ALB>
```

### Consultar situação com leitura forte (primário DynamoDB) e ranking eventual (GSI — R4)
```bash
py cliente/cli.py consultar --url http://<URL_ALB> <SIMULACAO_ID>
py cliente/cli.py ranking --url http://<URL_ALB>
```

### Executar o Teste de Falha ao Vivo (R5 · Slide 19)
```bash
py cliente/cli.py teste-falha --url http://<URL_ALB> --cenarios 1000000 --lotes 20
```
1. Assim que os primeiros lotes aparecerem em andamento, copie o comando `aws ec2 terminate-instances --instance-ids <ID>` sugerido na tela e execute-o em outro terminal.
2. No momento exato em que encerrar a instância, pressione **ENTER** no terminal do `teste-falha` para registrar o **Horário da falha**.
3. O CLI exibirá a outra instância assumindo os lotes faltantes após o `VisibilityTimeout` (45 s), concluindo `20/20` sem duplicação e calculando o **Tempo de recuperação**.

### Rodar Benchmark R2 (1 instância vs 2 instâncias)
```bash
# Com 1 worker ativo (pare temporariamente o segundo worker)
py cliente/benchmark.py --url http://<URL_ALB> --rotulo "1 instancia"

# Com os 2 workers ativos (zonas us-east-1a e us-east-1b)
py cliente/benchmark.py --url http://<URL_ALB> --rotulo "2 instancias"
```

---

## 3. Como Executar os Testes Automatizados Locais

```bash
py -m venv .venv
.\.venv\Scripts\pip install -r servico-entrada\requirements.txt -r servico-trabalho\requirements.txt -r cliente\requirements.txt pytest httpx
.\.venv\Scripts\pytest -v
```

---

## 4. Como Remover Todos os Recursos (Economia de Créditos — Seção 8)

Sempre execute ao encerrar os testes e logo após a apresentação para preservar o saldo do Learner Lab:

```bash
./infra/remover.sh
```
